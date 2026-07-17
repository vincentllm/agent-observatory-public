"""kimi-code 轨迹适配器：~/.kimi-code/sessions/wd_*/session_*/agents/*/wire.jsonl

事件模型（已核实）：
- metadata: {protocol_version, created_at(ms)}
- turn.prompt: {input:[{type:text,text}], origin, time}
- context.append_loop_event: step.begin{uuid,turnId,step} / step.end{uuid,usage,finishReason,
  llmFirstTokenLatencyMs,llmStreamDurationMs,llmRequestBuildMs} / tool.call{toolCallId,turnId,name,args}
  / tool.result{toolCallId,result} / content.part（不入库）
- llm.request: {kind,provider,model,modelAlias,turnStep:"<turnId>.<step>",time}
- usage.record: turn 级聚合（与 step.end.usage 重复，跳过）
- turn.cancel: {time}

token 映射：input_tokens = inputOther + inputCacheCreation；cache_read = inputCacheRead；
cache_creation = inputCacheCreation；output = output。
"""
from __future__ import annotations

import glob
import json
import os
from collections import Counter

from .common import extract_text, iso_to_ms, json_dumps, ms_now, short_hash, to_ms, truncate
from .db import upsert, upsert_client

SOURCE = "kimi-code"


def _load_session_index(kimi_home: str) -> dict:
    path = os.path.join(kimi_home, "session_index.jsonl")
    idx = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    idx[d["sessionId"]] = d
                except Exception:
                    continue
    return idx


def iter_session_dirs(kimi_home: str):
    base = os.path.join(kimi_home, "sessions")
    for wd in sorted(glob.glob(os.path.join(base, "wd_*"))):
        for sd in sorted(glob.glob(os.path.join(wd, "session_*"))):
            if os.path.isdir(sd):
                yield sd


def _parse_wire(path: str) -> dict:
    """单遍解析一个 wire.jsonl，返回结构化事件集合。"""
    ev = {
        "prompts": [],        # [(time, text)]
        "step_begin": {},     # uuid -> {turnId, step, time}
        "step_end": {},       # uuid -> {usage, finishReason, ttft, dur, time}
        "llm_requests": [],   # [{turnStep, provider, model, time}]
        "tool_calls": {},     # toolCallId -> {turnId, name, args, time}
        "tool_results": {},   # toolCallId -> {time, is_error}
        "cancels": [],        # [time]
        "times": [],
    }
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
            except Exception:
                continue
            t = d.get("type")
            ts = to_ms(d.get("time"))
            if ts:
                ev["times"].append(ts)
            if t == "metadata":
                c = to_ms(d.get("created_at"))
                if c:
                    ev["times"].append(c)
            elif t == "turn.prompt":
                text = extract_text(d.get("input"))
                ev["prompts"].append({"time": ts, "text": text,
                                      "origin": d.get("origin")})
            elif t == "llm.request":
                ev["llm_requests"].append({
                    "turnStep": d.get("turnStep"),
                    "provider": d.get("provider"),
                    "model": d.get("modelAlias") or d.get("model"),
                    "time": ts,
                })
            elif t == "turn.cancel":
                if ts:
                    ev["cancels"].append(ts)
            elif t == "context.append_loop_event":
                e = d.get("event", {})
                et = e.get("type")
                if et == "step.begin":
                    ev["step_begin"][e.get("uuid")] = {
                        "turnId": e.get("turnId"), "step": e.get("step"), "time": ts,
                    }
                elif et == "step.end":
                    ev["step_end"][e.get("uuid")] = {
                        "usage": e.get("usage") or {},
                        "finishReason": e.get("finishReason"),
                        "ttft": e.get("llmFirstTokenLatencyMs"),
                        "dur": e.get("llmStreamDurationMs"),
                        "time": ts,
                    }
                elif et == "tool.call":
                    cid = e.get("toolCallId") or e.get("uuid")
                    ev["tool_calls"][cid] = {
                        "turnId": e.get("turnId"), "name": e.get("name") or "unknown",
                        "args": e.get("args"), "time": ts,
                    }
                elif et == "tool.result":
                    cid = e.get("toolCallId") or e.get("parentUuid")
                    res = e.get("result") or {}
                    is_err = bool(res.get("isError") or res.get("is_error") or res.get("error"))
                    ev["tool_results"][cid] = {"time": ts, "is_error": is_err}
    return ev


def ingest_session(con, session_dir: str, index: dict) -> dict:
    session_id = os.path.basename(session_dir)
    state = {}
    state_path = os.path.join(session_dir, "state.json")
    if os.path.exists(state_path):
        try:
            state = json.load(open(state_path, encoding="utf-8"))
        except Exception:
            state = {}

    wires = sorted(glob.glob(os.path.join(session_dir, "agents", "*", "wire.jsonl")))
    if not wires:
        return {"session_id": session_id, "skipped": True}

    # 先落占位 session 行（turns/requests 有外键依赖），解析完再覆盖完整数据
    upsert(con, "sessions", {
        "session_id": session_id, "source": SOURCE, "source_id": session_id,
        "client_id": SOURCE, "cwd": None, "title": None, "model": None,
        "started_ms": None, "ended_ms": None, "state": "done",
        "raw_path": wires[0],
    })

    main_wire = os.path.join(session_dir, "agents", "main", "wire.jsonl")
    all_times, models = [], Counter()
    stats = {"turns": 0, "requests": 0, "tool_calls": 0}
    first_prompt = None
    cancels_all = []
    last_step_time = None

    for wire_path in wires:
        agent = os.path.basename(os.path.dirname(wire_path))
        ev = _parse_wire(wire_path)
        all_times += ev["times"]
        cancels_all += ev["cancels"]
        if ev["step_end"]:
            t = max(v["time"] or 0 for v in ev["step_end"].values())
            last_step_time = max(last_step_time or 0, t)

        # turns：turn.prompt 顺序编号；wire 内 turnId（"0","1",…）与 prompt 顺序对应
        turn_id_of_wire = {}  # wire turnId -> turn_id
        for idx, p in enumerate(ev["prompts"]):
            turn_id = f"{session_id}:t{idx}"
            turn_id_of_wire[str(idx)] = turn_id
            started = p["time"]
            # turn 结束 ≈ 下一个 prompt 之前；cancel 落在区间内则标记 cancelled
            nxt = ev["prompts"][idx + 1]["time"] if idx + 1 < len(ev["prompts"]) else None
            status = "ok"
            for c in ev["cancels"]:
                if started and c >= started and (nxt is None or c < nxt):
                    status = "cancelled"
            upsert(con, "turns", {
                "turn_id": turn_id, "session_id": session_id, "turn_index": idx,
                "prompt_text": p["text"], "started_ms": started, "ended_ms": nxt,
                "status": status, "source": SOURCE,
                "source_id": f"{session_id}:{agent}:t{idx}",
            })
            stats["turns"] += 1
            if first_prompt is None and p["text"]:
                first_prompt = p["text"]

        # step.begin 的 uuid → (turnId, step) 索引，用于 llm.request 配对
        step_by_turnstep = {
            f"{b['turnId']}.{b['step']}": uuid for uuid, b in ev["step_begin"].items()
        }

        for r in ev["llm_requests"]:
            uuid = step_by_turnstep.get(r["turnStep"] or "")
            end = ev["step_end"].get(uuid) if uuid else None
            begin = ev["step_begin"].get(uuid) if uuid else None
            usage = (end or {}).get("usage") or {}
            in_cache_create = int(usage.get("inputCacheCreation") or 0)
            req_id = uuid or short_hash(f"{session_id}:{agent}:{r['turnStep']}:{r['time']}")
            if begin and str(begin.get("turnId")) in turn_id_of_wire:
                turn_id = turn_id_of_wire[str(begin["turnId"])]
            elif ev["prompts"]:
                turn_id = turn_id_of_wire.get("0")
            else:
                turn_id = None
            finish = (end or {}).get("finishReason") or ("cancelled" if not end else "")
            status = "ok" if finish in ("end_turn", "stop", "tool_use", "") else (
                "cancelled" if "cancel" in finish else "error")
            model = r["model"]
            if model:
                models[model] += 1
            ttft = (end or {}).get("ttft")
            dur = (end or {}).get("dur")
            upsert(con, "requests", {
                "request_id": f"kimi-{req_id}", "session_id": session_id,
                "turn_id": turn_id,
                "ts_ms": r["time"] or (begin or {}).get("time") or 0,
                "provider": r["provider"], "model": model, "status": status,
                "http_status": None,
                "latency_ms": (ttft or 0) + (dur or 0) if end else None,
                "ttft_ms": ttft,
                "input_tokens": int(usage.get("inputOther") or 0) + in_cache_create,
                "output_tokens": int(usage.get("output") or 0),
                "cache_read_tokens": int(usage.get("inputCacheRead") or 0),
                "cache_creation_tokens": in_cache_create,
                "cost_usd": 0, "source": SOURCE,
                "source_id": f"{session_id}:{agent}:{req_id}",
            })
            stats["requests"] += 1

        for cid, call in ev["tool_calls"].items():
            res = ev["tool_results"].get(cid)
            duration = None
            if res and res.get("time") and call.get("time"):
                duration = max(0, res["time"] - call["time"])
            upsert(con, "tool_calls", {
                "tool_call_id": f"kimi-{session_id}:{cid}", "session_id": session_id,
                "turn_id": turn_id_of_wire.get(str(call.get("turnId"))),
                "ts_ms": call.get("time") or 0,
                "tool_name": call["name"],
                "args_summary": truncate(json_dumps(call.get("args")), 200),
                "duration_ms": duration,
                "status": "error" if (res and res["is_error"]) else "ok",
                "source": SOURCE, "source_id": f"{session_id}:{agent}:{cid}",
            })
            stats["tool_calls"] += 1

    idx_entry = index.get(session_id) or {}
    cwd = idx_entry.get("workDir")
    started = min(all_times) if all_times else iso_to_ms(state.get("createdAt"))
    ended = max(all_times) if all_times else iso_to_ms(state.get("updatedAt"))
    now = ms_now()
    if ended and now - ended < 3600_000:
        sess_state = "active"
    elif cancels_all and last_step_time and max(cancels_all) >= last_step_time:
        sess_state = "abandoned"
    else:
        sess_state = "done"
    title = state.get("title") or truncate(first_prompt, 80)
    upsert(con, "sessions", {
        "session_id": session_id, "source": SOURCE, "source_id": session_id,
        "client_id": SOURCE, "cwd": cwd, "title": truncate(title, 200),
        "model": models.most_common(1)[0][0] if models else None,
        "started_ms": started, "ended_ms": ended, "state": sess_state,
        "raw_path": main_wire if os.path.exists(main_wire) else wires[0],
    })
    upsert_client(con, SOURCE, SOURCE, None, started)
    return {"session_id": session_id, **stats}


def ingest(con, kimi_home: str) -> dict:
    index = _load_session_index(kimi_home)
    total = {"sessions": 0, "skipped": 0, "turns": 0, "requests": 0, "tool_calls": 0}
    for sd in iter_session_dirs(kimi_home):
        try:
            r = ingest_session(con, sd, index)
        except Exception as e:  # 单个坏会话不阻塞整体
            print(f"[kimi] WARN {sd}: {e}")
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
