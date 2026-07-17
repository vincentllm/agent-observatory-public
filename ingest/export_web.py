"""Web 数据契约导出：把 observatory.sqlite3 的归一数据导出为前端静态快照
`public/observatory-data.json`（schemaVersion 1，与 scripts/collect-local.mjs 的
输出契约兼容，并附加 intent/grade/evalState 等扩展字段）。

token 口径与 collect-local.mjs 对齐：
  usage.input  = Σ(input_tokens) − Σ(cache_read) − Σ(cache_creation)
  usage.output = Σ(output_tokens)
  usage.cacheRead / cacheWrite = Σ(cache_read) / Σ(cache_creation)
  usage.total  = input + output + cacheRead + cacheWrite
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
# 默认写到 data/web/（本层私有路径，gitignore），由 vite.obs.config.ts 的中间件在
# /observatory-data.json 提供；避免与 collect-local.mjs 争用 public/observatory-data.json。
DEFAULT_OUT = REPO_ROOT / "data" / "web" / "observatory-data.json"

SOURCE_LABEL = {"kimi-code": "Kimi Code", "codex": "Codex", "eval-proxy": "eval-proxy"}
# 本层状态 → 契约状态（原始状态保留在 obsState 扩展字段）
STATE_MAP = {"done": "completed", "active": "observed", "abandoned": "cancelled", "error": "observed"}


def _iso(ms: int | None) -> str | None:
    if not ms:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _contract_id(task_id: str) -> str:
    if task_id.startswith("kimi-"):
        return "kimi:" + task_id[5:]
    if task_id.startswith("codex-"):
        return "codex:" + task_id[6:]
    return task_id if ":" in task_id else "ep:" + task_id.removeprefix("ep-")


def _usage(row) -> dict:
    in_tok = row["in_tok"] or 0
    out_tok = row["out_tok"] or 0
    cr = row["cache_read"] or 0
    cw = row["cache_create"] or 0
    return {
        "input": max(0, in_tok - cr - cw),
        "output": out_tok,
        "cacheRead": cr,
        "cacheWrite": cw,
        "reasoning": 0,
        "total": max(0, in_tok - cr - cw) + out_tok + cr + cw,
    }


def build_payload(con) -> dict:
    rows = con.execute(
        """
        SELECT t.*, s.session_id AS sid, s.source AS src, s.cwd AS s_cwd,
               s.model AS s_model, s.raw_path AS s_raw
        FROM tasks t
        JOIN task_sessions ts ON ts.task_id = t.task_id
        JOIN sessions s ON s.session_id = ts.session_id
        ORDER BY t.last_active_ms DESC
        """
    ).fetchall()

    by_task: dict[str, dict] = {}
    for r in rows:
        agg = by_task.setdefault(r["task_id"], {"task": r, "sessions": []})
        agg["sessions"].append(r)

    tasks = []
    for task_id, agg in by_task.items():
        t = agg["task"]
        sids = [s["sid"] for s in agg["sessions"]]
        ph = ",".join("?" for _ in sids)
        u = con.execute(
            f"SELECT SUM(input_tokens) in_tok, SUM(output_tokens) out_tok,"
            f" SUM(cache_read_tokens) cache_read, SUM(cache_creation_tokens) cache_create"
            f" FROM requests WHERE session_id IN ({ph})", sids).fetchone()
        n_turns = con.execute(
            f"SELECT COUNT(*) c FROM turns WHERE session_id IN ({ph})", sids).fetchone()["c"]
        n_tools = con.execute(
            f"SELECT COUNT(*) c FROM tool_calls WHERE session_id IN ({ph})", sids).fetchone()["c"]
        n_reqs = con.execute(
            f"SELECT COUNT(*) c FROM requests WHERE session_id IN ({ph})", sids).fetchone()["c"]
        models = [s["s_model"] for s in agg["sessions"] if s["s_model"]]
        model = max(set(models), key=models.count) if models else "unknown"
        cwd = t["cwd"] or next((s["s_cwd"] for s in agg["sessions"] if s["s_cwd"]), "unknown")
        first = agg["sessions"][0]
        tasks.append({
            "id": _contract_id(task_id),
            "nativeSessionId": first["sid"].removeprefix("session_"),
            "title": t["title"],
            "source": first["src"],
            "sourceLabel": SOURCE_LABEL.get(first["src"], first["src"]),
            "model": model,
            "cwd": cwd,
            "project": os.path.basename(cwd.rstrip("/")) if cwd and cwd != "unknown" else "unknown",
            "startedAt": _iso(t["created_ms"]),
            "endedAt": _iso(t["last_active_ms"]),
            "state": STATE_MAP.get(t["state"], "observed"),
            "outcome": "unknown",
            "confidence": 0.6,
            "turns": n_turns,
            "tools": n_tools,
            "events": n_turns + n_tools + n_reqs,
            "usage": _usage(u),
            "rawRef": first["s_raw"],
            "parserVersion": "observatory-sqlite-v1",
            # ---- 契约扩展字段（UI 可忽略，后续筛选/卡片可用）----
            "obsTaskId": task_id,
            "obsState": t["state"],
            "intent": t["intent"],
            "grade": t["grade"],
            "evalState": t["eval_state"],
            "sessionCount": len(sids),
        })
    tasks.sort(key=lambda x: str(x["startedAt"] or ""), reverse=True)

    summary = _summarize(tasks)
    inventory = _inventory(con)
    return {
        "schemaVersion": 1,
        "generatedAt": _iso(int(datetime.now(tz=timezone.utc).timestamp() * 1000)),
        "mode": "local-snapshot",
        "inventory": inventory,
        "summary": summary,
        "tasks": tasks,
    }


def _summarize(tasks: list) -> dict:
    usage = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "reasoning": 0, "total": 0}
    by_source: dict[str, dict] = {}
    by_day: dict[str, dict] = {}
    n_turns = n_tools = 0
    for t in tasks:
        n_turns += t["turns"]
        n_tools += t["tools"]
        for k in usage:
            usage[k] += t["usage"].get(k, 0)
        src = by_source.setdefault(t["source"], {
            "source": t["source"], "label": t["sourceLabel"], "tasks": 0, "tokens": 0})
        src["tasks"] += 1
        src["tokens"] += t["usage"]["total"]
        day = (t["startedAt"] or "")[:10]
        if day:
            d = by_day.setdefault(day, {"day": day, "input": 0, "output": 0, "cache": 0, "total": 0})
            d["input"] += t["usage"]["input"]
            d["output"] += t["usage"]["output"]
            d["cache"] += t["usage"]["cacheRead"] + t["usage"]["cacheWrite"]
            d["total"] += t["usage"]["total"]
    return {
        "tasks": len(tasks),
        "turns": n_turns,
        "tools": n_tools,
        "usage": usage,
        "bySource": sorted(by_source.values(), key=lambda x: -x["tokens"]),
        "byDay": [by_day[k] for k in sorted(by_day)],
    }


def _inventory(con) -> dict:
    home = os.path.expanduser("~")
    codex_root = f"{home}/.codex/sessions"
    kimi_root = f"{home}/.kimi-code/sessions"
    codex_files = len(list(Path(codex_root).rglob("rollout-*.jsonl"))) if Path(codex_root).exists() else 0
    kimi_files = len(list(Path(kimi_root).rglob("wire.jsonl"))) if Path(kimi_root).exists() else 0
    proxy_root = Path(os.environ.get(
        "EVAL_PROXY_DIR", Path.home() / ".local" / "share" / "eval-proxy"))
    proxy_jsonl = str(proxy_root / "data" / "kimicode.jsonl")
    try:
        proxy = {"available": True, "bytes": os.path.getsize(proxy_jsonl), "path": proxy_jsonl}
    except OSError:
        proxy = {"available": False, "bytes": 0, "path": proxy_jsonl}
    return {
        "codex": {"files": codex_files, "path": codex_root},
        "kimi": {"files": kimi_files, "path": kimi_root},
        "evalProxy": proxy,
    }


def export_web(con, out_path: str | None = None) -> dict:
    out = Path(out_path) if out_path else DEFAULT_OUT
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = build_payload(con)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, out)  # 原子替换，避免前端读到半截文件
    return {"tasks": len(payload["tasks"]), "out": str(out),
            "total_tokens": payload["summary"]["usage"]["total"]}
