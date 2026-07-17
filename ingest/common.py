"""通用工具：时间解析、文本截断、归一化、hash。"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone


def ms_now() -> int:
    return int(datetime.now(tz=timezone.utc).timestamp() * 1000)


def iso_to_ms(s: str | None) -> int | None:
    """ISO8601（含 Z / +00:00 / 纳秒）→ epoch ms。解析失败返回 None。"""
    if not s:
        return None
    try:
        t = s.strip()
        # 纳秒 → 微秒（python fromisoformat 最多接受 6 位小数）
        m = re.match(r"^(.*\.\d{6})\d+(.*)$", t)
        if m:
            t = m.group(1) + m.group(2)
        if t.endswith("Z"):
            t = t[:-1] + "+00:00"
        dt = datetime.fromisoformat(t)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except Exception:
        return None


def to_ms(v) -> int | None:
    """接受 epoch ms int/float 或 ISO 字符串。"""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return int(v)
    return iso_to_ms(str(v))


def truncate(s: str | None, n: int = 80) -> str:
    if not s:
        return ""
    s = s.strip()
    return s if len(s) <= n else s[: n - 1] + "…"


_ws_re = re.compile(r"\s+")


def norm_text(s: str | None) -> str:
    """归一化文本：用于跨 session 的 prompt 去重归并。"""
    if not s:
        return ""
    return _ws_re.sub(" ", s.strip().lower())[:2000]


def short_hash(s: str, n: int = 16) -> str:
    return hashlib.sha256(s.encode("utf-8", errors="replace")).hexdigest()[:n]


def json_dumps(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def extract_text(content) -> str:
    """从 kimi/codex 的 message content（字符串或 parts 列表）中提取纯文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for p in content:
            if isinstance(p, dict):
                if p.get("type") in ("text", "input_text", "output_text") and p.get("text"):
                    parts.append(str(p["text"]))
                elif "text" in p and isinstance(p["text"], str):
                    parts.append(p["text"])
            elif isinstance(p, str):
                parts.append(p)
        return "\n".join(parts)
    return str(content)
