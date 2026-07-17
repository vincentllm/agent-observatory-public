"""eval-proxy 流量适配器：<eval-proxy-dir>/data/*.sqlite3（records 表）

records 行 → Request；task_id（X-Task-Id header 或 IP+沉默窗口聚类）→ 合成 Session
`ep-session-<task_id>`。只读 sqlite 文件，跳过 JSONL（与 sqlite 内容重复）。
"""
from __future__ import annotations

import glob
import json
import os
import sqlite3
from collections import Counter, defaultdict

from .common import extract_text, iso_to_ms, ms_now, truncate
from .db import upsert, upsert_client

SOURCE = "eval-proxy"


def _user_prompt_from_body(body: str) -> str:
    """从 request_body（OpenAI/Anthropic 消息 JSON）提取首条用户消息，截断 500 字。"""
    try:
        d = json.loads(body)
    except Exception:
        return ""
    messages = d.get("messages") or []
    if isinstance(d.get("input"), str):  # responses API
        messages = [{"role": "user", "content": d["input"]}] + list(messages)
    for m in messages:
        if isinstance(m, dict) and m.get("role") == "user":
            text = extract_text(m.get("content"))
            if text:
                return truncate(text, 500)
    return ""


def iter_dbs(eval_proxy_dir: str):
    data = os.path.join(eval_proxy_dir, "data")
    for path in sorted(glob.glob(os.path.join(data, "*.sqlite3"))):
        try:
            con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            con.execute("SELECT 1 FROM records LIMIT 1")
            yield path, con
        except sqlite3.Error:
            try:
                con.close()
            except Exception:
                pass
            continue


def ingest(con, eval_proxy_dir: str) -> dict:
    total = {"sessions": 0, "requests": 0, "dbs": 0}
    # task_id -> 聚合信息
    sess_agg = defaultdict(lambda: {"times": [], "models": Counter(), "first_prompt": None,
                                    "client_ip": None, "wire_api": None})

    for path, src in iter_dbs(eval_proxy_dir):
        total["dbs"] += 1
        src.row_factory = sqlite3.Row
        rows = src.execute(
            "SELECT record_id, task_id, turn_index, timestamp, client_ip, wire_api,"
            " public_model, status_code, latency_ms, input_tokens, output_tokens,"
            " tokens_per_second, request_body FROM records"
        ).fetchall()
        for r in rows:
            ts = iso_to_ms(r["timestamp"]) or 0
            task_id = r["task_id"]
            agg = sess_agg[task_id]
            agg["times"].append(ts)
            if r["public_model"]:
                agg["models"][r["public_model"]] += 1
            agg["client_ip"] = r["client_ip"]
            agg["wire_api"] = r["wire_api"]
            if agg["first_prompt"] is None:
                agg["first_prompt"] = _user_prompt_from_body(r["request_body"]) or None

            session_id = f"ep-session-{task_id}"
            if not agg.get("placeholder_done"):
                # 占位 session 行（turns/requests 有外键依赖），循环结束后覆盖完整数据
                upsert(con, "sessions", {
                    "session_id": session_id, "source": SOURCE, "source_id": session_id,
                    "client_id": SOURCE, "cwd": None, "title": task_id, "model": None,
                    "started_ms": ts, "ended_ms": None, "state": "done", "raw_path": None,
                })
                agg["placeholder_done"] = True
            turn_id = f"{session_id}:t{r['turn_index']}"
            upsert(con, "turns", {
                "turn_id": turn_id, "session_id": session_id,
                "turn_index": r["turn_index"], "prompt_text": None,
                "started_ms": ts, "ended_ms": None, "status": "ok",
                "source": SOURCE, "source_id": f"{task_id}:{r['turn_index']}:{r['record_id']}",
            })
            status = "ok" if (r["status_code"] or 200) < 400 else "error"
            upsert(con, "requests", {
                "request_id": f"ep-{r['record_id']}", "session_id": session_id,
                "turn_id": turn_id, "ts_ms": ts, "provider": r["wire_api"],
                "model": r["public_model"], "status": status,
                "http_status": r["status_code"], "latency_ms": r["latency_ms"],
                "ttft_ms": None,
                "input_tokens": r["input_tokens"] or 0,
                "output_tokens": r["output_tokens"] or 0,
                "cache_read_tokens": 0, "cache_creation_tokens": 0, "cost_usd": 0,
                "source": SOURCE, "source_id": r["record_id"],
            })
            total["requests"] += 1
        src.close()

    now = ms_now()
    for task_id, agg in sess_agg.items():
        if not agg["times"]:
            continue
        started, ended = min(agg["times"]), max(agg["times"])
        session_id = f"ep-session-{task_id}"
        # turn_index=0 的 turn 承载 prompt（用于任务标题）
        con.execute("UPDATE turns SET prompt_text = ? WHERE turn_id = ?",
                    (agg["first_prompt"], f"{session_id}:t0"))
        upsert(con, "sessions", {
            "session_id": session_id, "source": SOURCE, "source_id": session_id,
            "client_id": SOURCE, "cwd": None,
            "title": truncate(agg["first_prompt"], 200) if agg["first_prompt"] else task_id,
            "model": agg["models"].most_common(1)[0][0] if agg["models"] else None,
            "started_ms": started, "ended_ms": ended,
            "state": "active" if now - ended < 3600_000 else "done",
            "raw_path": None,
        })
        total["sessions"] += 1
    if sess_agg:
        upsert_client(con, SOURCE, SOURCE, None, now)
    con.commit()
    return total
