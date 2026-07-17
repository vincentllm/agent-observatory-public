"""codex 轨迹适配器：~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl

事件模型（已核实）：
- session_meta: {session_id, cwd, originator, cli_version, model_provider, timestamp}
- turn_context: {turn_id, cwd, model, ...}
- event_msg.task_started: {turn_id, started_at}
- event_msg.user_message: {message, ...}（不带 turn_id，按顺序归属当前打开 turn）
- event_msg.task_complete: {turn_id, last_agent_message}
- event_msg.token_count: {info.last_token_usage{input_tokens,cached_input_tokens,output_tokens}}
- response_item.function_call / custom_tool_call: {call_id, name, arguments/input}
  + 对应 *_output（按 call_id 配对）
"""
from __future__ import annotations

import glob
import json
import os
from collections import Counter

from .common import extract_text, iso_to_ms, json_dumps, ms_now, short_hash, truncate
from .db import upsert, upsert_client

SOURCE = "codex"


def iter_rollouts(codex_home: str):
    base = os.path.join(codex_home, "sessions")
    return sorted(glob.glob(os.path.join(base, "**", "rollout-*.jsonl"), recursive=True))


def ingest_file(con, path: str) -> dict:
    meta = None
    turns_open = {}          # turn_uuid -> turn_index
    turn_seq = 0
    first_prompt = None
    models = Counter()
    cwd = None
    all_times = []
    call_pending = {}        # call_id -> {name, args, ts, turn_id}
    stats = {"turns": 0, "requests": 0, "tool_calls": 0}

    def current_turn_id():
        # 最近一个未完成的 turn 的归一 turn_id
        if turns_open:
            idx = turns_open[list(turns_open.keys())[-1]]
            return f"{meta['session_id']}:t{idx}"
        return None

    with open(path, encoding="utf-8") as f:
        for line_no, line in enumerate(f):
            try:
                d = json.loads(line)
            except Exception:
                continue
            ts = iso_to_ms(d.get("timestamp"))
            if ts:
                all_times.append(ts)
            typ = d.get("type")
            payload = d.get("payload") if isinstance(d.get("payload"), dict) else {}
            ptype = payload.get("type")

            if typ == "session_meta":
                meta = payload
                cwd = payload.get("cwd")
                # 先落占位 session 行（turns/requests 有外键依赖），文件处理完再覆盖完整数据
                upsert(con, "sessions", {
                    "session_id": meta["session_id"], "source": SOURCE,
                    "source_id": meta["session_id"], "client_id": SOURCE,
                    "cwd": cwd, "title": None, "model": None,
                    "started_ms": iso_to_ms(meta.get("timestamp")),
                    "ended_ms": None, "state": "done", "raw_path": path,
                })
                continue
            if meta is None:
                continue  # 没有 session_meta 前的事件无法归属

            sid = meta["session_id"]

            if typ == "turn_context":
                if payload.get("model"):
                    models[payload["model"]] += 1
                if payload.get("cwd"):
                    cwd = cwd or payload.get("cwd")
            elif typ == "event_msg" and ptype == "task_started":
                tu = payload.get("turn_id") or f"auto-{turn_seq}"
                if tu not in turns_open:
                    turns_open[tu] = turn_seq
                    turn_seq += 1
                    upsert(con, "turns", {
                        "turn_id": f"{sid}:t{turns_open[tu]}", "session_id": sid,
                        "turn_index": turns_open[tu], "prompt_text": None,
                        "started_ms": iso_to_ms(payload.get("started_at")) or ts,
                        "ended_ms": None, "status": "ok", "source": SOURCE,
                        "source_id": f"{sid}:{tu}",
                    })
                    stats["turns"] += 1
            elif typ == "event_msg" and ptype == "user_message":
                text = payload.get("message") or ""
                if first_prompt is None and text:
                    first_prompt = text
                tid = current_turn_id()
                if tid:
                    con.execute(
                        "UPDATE turns SET prompt_text = COALESCE(prompt_text, ?) WHERE turn_id = ?",
                        (text, tid))
            elif typ == "event_msg" and ptype == "task_complete":
                tu = payload.get("turn_id")
                if tu in turns_open:
                    idx = turns_open.pop(tu)
                    con.execute("UPDATE turns SET ended_ms = ? WHERE turn_id = ?",
                                (ts, f"{sid}:t{idx}"))
            elif typ == "event_msg" and ptype == "token_count":
                usage = (payload.get("info") or {}).get("last_token_usage") or {}
                req_id = short_hash(f"{path}:{line_no}")
                upsert(con, "requests", {
                    "request_id": f"codex-{req_id}", "session_id": sid,
                    "turn_id": current_turn_id(), "ts_ms": ts or 0,
                    "provider": meta.get("model_provider"),
                    "model": models.most_common(1)[0][0] if models else None,
                    "status": "ok", "http_status": None,
                    "latency_ms": None, "ttft_ms": None,
                    "input_tokens": int(usage.get("input_tokens") or 0),
                    "output_tokens": int(usage.get("output_tokens") or 0),
                    "cache_read_tokens": int(usage.get("cached_input_tokens") or 0),
                    "cache_creation_tokens": 0, "cost_usd": 0,
                    "source": SOURCE, "source_id": f"{sid}:{line_no}",
                })
                stats["requests"] += 1
            elif typ == "response_item" and ptype in ("function_call", "custom_tool_call"):
                cid = payload.get("call_id") or payload.get("id")
                if cid:
                    call_pending[cid] = {
                        "name": payload.get("name") or "unknown",
                        "args": payload.get("arguments") or payload.get("input"),
                        "ts": ts, "turn_id": current_turn_id(),
                    }
            elif typ == "response_item" and ptype in ("function_call_output", "custom_tool_call_output"):
                cid = payload.get("call_id")
                if cid and cid in call_pending:
                    call = call_pending.pop(cid)
                    duration = max(0, ts - call["ts"]) if ts and call["ts"] else None
                    out_text = extract_text(payload.get("output"))
                    is_err = "error" in out_text[:200].lower()
                    upsert(con, "tool_calls", {
                        "tool_call_id": f"codex-{sid}:{cid}", "session_id": sid,
                        "turn_id": call["turn_id"], "ts_ms": call["ts"] or 0,
                        "tool_name": call["name"],
                        "args_summary": truncate(str(call.get("args")), 200),
                        "duration_ms": duration,
                        "status": "error" if is_err else "ok",
                        "source": SOURCE, "source_id": f"{sid}:{cid}",
                    })
                    stats["tool_calls"] += 1

    if meta is None:
        return {"skipped": True, **{k: 0 for k in stats}}
    sid = meta["session_id"]
    # 未配对的 call 也入库（无输出）
    for cid, call in call_pending.items():
        upsert(con, "tool_calls", {
            "tool_call_id": f"codex-{sid}:{cid}", "session_id": sid,
            "turn_id": call["turn_id"], "ts_ms": call["ts"] or 0,
            "tool_name": call["name"],
            "args_summary": truncate(str(call.get("args")), 200),
            "duration_ms": None, "status": "ok",
            "source": SOURCE, "source_id": f"{sid}:{cid}",
        })
        stats["tool_calls"] += 1

    started = min(all_times) if all_times else iso_to_ms(meta.get("timestamp"))
    ended = max(all_times) if all_times else started
    sess_state = "active" if ended and ms_now() - ended < 3600_000 else "done"
    upsert(con, "sessions", {
        "session_id": sid, "source": SOURCE, "source_id": sid,
        "client_id": SOURCE, "cwd": cwd, "title": truncate(first_prompt, 200),
        "model": models.most_common(1)[0][0] if models else None,
        "started_ms": started, "ended_ms": ended, "state": sess_state,
        "raw_path": path,
    })
    upsert_client(con, SOURCE, SOURCE, meta.get("cli_version"), started)
    return stats


def ingest(con, codex_home: str) -> dict:
    total = {"sessions": 0, "skipped": 0, "turns": 0, "requests": 0, "tool_calls": 0}
    for path in iter_rollouts(codex_home):
        try:
            r = ingest_file(con, path)
        except Exception as e:
            print(f"[codex] WARN {path}: {e}")
            total["skipped"] += 1
            continue
        if r.get("skipped"):
            total["skipped"] += 1
            continue
        total["sessions"] += 1
        total["turns"] += r["turns"]
        total["requests"] += r["requests"]
        total["tool_calls"] += r["tool_calls"]
    con.commit()
    return total
