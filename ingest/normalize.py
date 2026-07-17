"""归一化：intent 规则分类、skills 推断、EvalGrade 判定、Task 构建与跨 session 归并。"""
from __future__ import annotations

import json
import os
from pathlib import Path

from .common import json_dumps, norm_text, truncate

# 有序规则：先命中高分词者优先。刻意简单，后续可替换为模型分类。
INTENT_RULES = [
    ("bug_fix",  ["修复", "fix", "bug", "报错", "错误", "失败", "异常", "crash", "error",
                  "不工作", "不行", "失效", "panic", "traceback"]),
    ("ops",      ["部署", "deploy", "发布", "上线", "kubectl", "k8s", "helm", "镜像",
                  "pod", "集群", "namespace", "rollout", "证书", "skopeo"]),
    ("review",   ["review", "审查", "评审", "code review", "pr #"]),
    ("test",     ["测试", "test", "单测", "用例", "coverage", "回归"]),
    ("refactor", ["重构", "refactor", "清理", "cleanup", "优化结构", "重命名"]),
    ("docs",     ["文档", "document", "readme", "说明", "注释"]),
    ("explain",  ["解释", "为什么", "怎么理解", "如何理解", "what is", "why", "原理",
                  "是什么意思", "怎么回事"]),
    ("data",     ["统计", "分析", "数据", "报表", "dashboard", "指标"]),
    ("feature",  ["实现", "添加", "新增", "支持", "implement", "add", "create", "创建",
                  "开发", "做个", "做一个", "设计"]),
]

SKILL_RULES = [
    ("rust",       ["rust", "cargo", ".rs"]),
    ("python",     ["python", ".py", "pip", "pytest"]),
    ("frontend",   ["react", "next", "typescript", ".tsx", "css", "前端", "页面"]),
    ("kubernetes", ["kubectl", "k8s", "helm", "pod", "集群", "namespace", "docker", "镜像"]),
    ("shell",      ["bash", "shell", ".sh", "脚本"]),
    ("sql",        ["sql", "sqlite", "mysql", "数据库"]),
]


def classify_intent(prompt: str | None) -> str:
    if not prompt:
        return "other"
    text = prompt.lower()
    for intent, kws in INTENT_RULES:
        if any(kw in text for kw in kws):
            return intent
    return "other"


def infer_skills(*texts: str | None) -> list:
    blob = " ".join(t for t in texts if t).lower()
    return [skill for skill, kws in SKILL_RULES if any(kw in blob for kw in kws)]


def is_in_git_repo(cwd: str | None) -> bool:
    """cwd 向上最多 6 级存在 .git 即视为 git 仓库内（grade B）。"""
    if not cwd:
        return False
    try:
        p = Path(cwd)
        if not p.exists():
            return False
        for _ in range(6):
            if (p / ".git").exists():
                return True
            if p.parent == p:
                break
            p = p.parent
    except OSError:
        return False
    return False


_PREFIX = {"kimi-code": "kimi", "codex": "codex", "eval-proxy": "ep"}


def _task_short_id(source: str, session_id: str) -> str:
    if source == "eval-proxy":
        return session_id.removeprefix("ep-session-")
    return session_id.removeprefix("session_")


def _load_pricing() -> dict:
    path = Path(__file__).parent / "pricing.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def compute_cost(model: str | None, in_tok: int, out_tok: int, cache_read: int) -> float:
    """按 pricing.json 估算成本（USD）。价格表为空时恒 0 —— 诚实优于错误数字。"""
    if not model:
        return 0.0
    pricing = _load_pricing()
    m = model.lower()
    for pattern, p in pricing.items():
        if pattern.lower() in m:
            return (in_tok * p.get("input", 0) + out_tok * p.get("output", 0)
                    + cache_read * p.get("cache_read", 0)) / 1_000_000
    return 0.0


def build_tasks(con) -> dict:
    """从 sessions/turns 派生 tasks（确定性 task_id，幂等）。"""
    sessions = con.execute(
        "SELECT session_id, source, cwd, title, model, started_ms, ended_ms, state, raw_path"
        " FROM sessions ORDER BY started_ms"
    ).fetchall()
    prompt_by_session = {}
    for row in con.execute(
        "SELECT session_id, prompt_text FROM turns WHERE turn_index = 0 AND prompt_text IS NOT NULL"
    ):
        prompt_by_session[row["session_id"]] = row["prompt_text"]

    seen_prompt = {}   # (source, prompt_norm) -> task_id
    members = {}       # task_id -> [session rows]
    for s in sessions:
        prompt = prompt_by_session.get(s["session_id"]) or s["title"] or ""
        key = (s["source"], norm_text(prompt))
        if key[1] and key in seen_prompt:
            task_id = seen_prompt[key]
        else:
            task_id = f"{_PREFIX.get(s['source'], s['source'])}-{_task_short_id(s['source'], s['session_id'])}"
            if key[1]:
                seen_prompt[key] = task_id
        members.setdefault(task_id, []).append((s, prompt))

    existing_eval_state = {
        r["task_id"]: r["eval_state"]
        for r in con.execute("SELECT task_id, eval_state FROM tasks WHERE eval_state IS NOT NULL")
    }

    n_tasks = 0
    for task_id, items in members.items():
        first = items[0]
        prompt = first[1]
        states = {s["state"] for s, _ in items}
        if "active" in states:
            state = "active"
        elif "error" in states:
            state = "error"
        elif states == {"abandoned"}:
            state = "abandoned"
        else:
            state = "done"
        cwd = next((s["cwd"] for s, _ in items if s["cwd"]), None)
        grade = "B" if is_in_git_repo(cwd) else "C"  # A 需 launcher 采集，保留
        intent = classify_intent(prompt)
        skills = infer_skills(prompt, cwd)
        sources = sorted({s["source"] for s, _ in items})
        con.execute(
            """INSERT OR REPLACE INTO tasks
               (task_id, title, intent, grade, state, eval_state, cwd, created_ms,
                last_active_ms, prompt_text, prompt_norm, taxonomy_json, provenance_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (task_id, truncate(prompt, 80) or task_id, intent, grade, state,
             existing_eval_state.get(task_id), cwd,
             min(s["started_ms"] or 0 for s, _ in items),
             max(s["ended_ms"] or 0 for s, _ in items),
             truncate(prompt, 2000), norm_text(prompt),
             json_dumps({"intent": intent, "skills": skills}),
             json_dumps({"sources": sources,
                         "raw_paths": [s["raw_path"] for s, _ in items if s["raw_path"]][:5],
                         "sanitizer_version": "0.1.0"})),
        )
        for s, _ in items:
            con.execute("INSERT OR IGNORE INTO task_sessions (task_id, session_id) VALUES (?,?)",
                        (task_id, s["session_id"]))
        n_tasks += 1
    con.commit()
    return {"tasks": n_tasks, "merged_sessions": len(sessions) - n_tasks}
