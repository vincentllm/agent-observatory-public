"""Eval 桥接：把 TaskCard 导出为 EvalTask JSON，追加到指定任务文件。

导出即进入清洗状态机入口 state=INGESTED；后续 SANITIZED→…→FROZEN 由 task-miner /
eval-harness 推进；公开仓库不包含任何真实任务导出。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from .common import ms_now

REQUIRED_KEYS = [
    "task_id", "task_family_id", "dataset_version", "project", "context",
    "prompt", "policy", "verifier", "taxonomy", "provenance", "split", "state",
]


def build_eval_task(task, sessions) -> dict:
    """task/tasks 行 + 关联 session 行 → EvalTask JSON。"""
    import json as _json

    taxonomy = _json.loads(task["taxonomy_json"] or "{}")
    provenance = _json.loads(task["provenance_json"] or "{}")
    prompt = task["prompt_text"] or task["title"]
    grade = task["grade"]
    cwd = task["cwd"]
    now = datetime.now(tz=timezone.utc)
    return {
        "task_id": f"obs-{task['task_id']}",
        "task_family_id": task["intent"],
        "dataset_version": f"obs-{now:%Y%m}",
        "project": Path(cwd).name if cwd else provenance.get("sources", ["unknown"])[0],
        "context": {
            "type": "git" if grade == "B" else "none",
            "repo": cwd if grade == "B" else None,
            "base_commit": None,      # 待 eval-session launcher 补齐
            "container_image": None,
            "fixture_bundle": None,
        },
        "prompt": prompt,
        "policy": {
            "network": False,
            "timeout_seconds": 1800,
            "max_tokens": 32000,
            "allowed_paths": [],
            "forbidden_paths": [],
        },
        "verifier": {"hidden_test_bundle": None, "commands": []},
        "taxonomy": {
            "intent": task["intent"],
            "skills": taxonomy.get("skills", []),
            "scope": None,
            "difficulty": None,
        },
        "provenance": {
            "source_task_id": task["task_id"],
            "sources": provenance.get("sources", []),
            "trajectory": provenance.get("raw_paths", []),
            "sanitizer_version": "0.1.0",
            "content_hash": "sha256:" + sha256(prompt.encode("utf-8")).hexdigest(),
        },
        "split": "unassigned",
        "state": "INGESTED",
        "eval_grade": grade,
        "exported_at": now.isoformat(),
    }


def validate_eval_task(obj: dict) -> list:
    """检查必填字段，返回缺失/错误列表（空 = 通过）。"""
    errs = [f"missing key: {k}" for k in REQUIRED_KEYS if k not in obj]
    for k in ("type", "repo", "base_commit"):
        if "context" in obj and k not in obj["context"]:
            errs.append(f"missing context.{k}")
    for k in ("intent", "skills"):
        if "taxonomy" in obj and k not in obj["taxonomy"]:
            errs.append(f"missing taxonomy.{k}")
    for k in ("source_task_id", "sanitizer_version", "content_hash"):
        if "provenance" in obj and k not in obj["provenance"]:
            errs.append(f"missing provenance.{k}")
    return errs


def _existing_ids(out_path: Path) -> set:
    ids = set()
    if out_path.exists():
        with open(out_path, encoding="utf-8") as f:
            for line in f:
                try:
                    ids.add(json.loads(line).get("task_id"))
                except Exception:
                    continue
    return ids


def export_tasks(con, out_path: str, task_ids: list | None = None,
                 export_all: bool = False, force: bool = False) -> dict:
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    query = "SELECT * FROM tasks"
    cond, params = [], []
    if task_ids:
        cond.append(f"task_id IN ({','.join('?' for _ in task_ids)})")
        params += task_ids
    if not export_all and not task_ids:
        raise ValueError("specify task_ids or export_all")
    if cond:
        query += " WHERE " + " AND ".join(cond)
    tasks = con.execute(query, params).fetchall()

    existing = _existing_ids(out)
    exported, skipped = 0, []
    with open(out, "a", encoding="utf-8") as f:
        for t in tasks:
            sessions = con.execute(
                "SELECT s.* FROM sessions s JOIN task_sessions ts ON ts.session_id = s.session_id"
                " WHERE ts.task_id = ?", (t["task_id"],)).fetchall()
            obj = build_eval_task(t, sessions)
            errs = validate_eval_task(obj)
            if errs:
                skipped.append((t["task_id"], errs))
                continue
            if obj["task_id"] in existing and not force:
                skipped.append((t["task_id"], ["already exported"]))
                continue
            line = json.dumps(obj, ensure_ascii=False)
            f.write(line + "\n")
            existing.add(obj["task_id"])
            export_id = f"exp-{uuid.uuid4().hex[:12]}"
            con.execute(
                "INSERT INTO eval_exports (export_id, task_id, exported_ms, target_file, eval_task_json)"
                " VALUES (?,?,?,?,?)",
                (export_id, t["task_id"], ms_now(), str(out), line))
            con.execute("UPDATE tasks SET eval_state = 'INGESTED' WHERE task_id = ?",
                        (t["task_id"],))
            exported += 1
    con.commit()
    return {"exported": exported, "skipped": skipped, "target": str(out)}
