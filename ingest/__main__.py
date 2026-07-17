"""ingest CLI：

  python3 -m ingest --all                          # 全部数据源幂等入库 + 构建 tasks
  python3 -m ingest --source kimi                  # 只入 kimi-code
  python3 -m ingest --source codex --db /tmp/o.sqlite3
  python3 -m ingest --export-eval --task <task_id> # 导出任务为 EvalTask JSON
  python3 -m ingest --export-eval --all-tasks      # 导出全部候选任务
  python3 -m ingest --export-web                   # 导出前端静态快照 public/observatory-data.json

默认路径：--kimi-home ~/.kimi-code  --codex-home ~/.codex
          --eval-proxy-dir $EVAL_PROXY_DIR（未设置时使用 ~/.local/share/eval-proxy）
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path

from . import codex_rollout, eval_proxy, export_eval, export_web, kimi_wire, normalize
from .db import connect, table_counts

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB = REPO_ROOT / "data" / "observatory.sqlite3"
DEFAULT_EVAL_PROXY_DIR = Path(os.environ.get(
    "EVAL_PROXY_DIR", Path.home() / ".local" / "share" / "eval-proxy"))
DEFAULT_OUT = DEFAULT_EVAL_PROXY_DIR / "eval_tasks.jsonl"


def main() -> None:
    ap = argparse.ArgumentParser(prog="ingest")
    ap.add_argument("--all", action="store_true", help="全部数据源")
    ap.add_argument("--source", choices=["kimi", "codex", "eval-proxy"])
    ap.add_argument("--export-eval", action="store_true", help="导出 EvalTask（桥接 eval-proxy）")
    ap.add_argument("--export-web", action="store_true", help="导出前端静态快照 JSON")
    ap.add_argument("--web-out", default=None, help="快照输出路径（默认 data/web/observatory-data.json）")
    ap.add_argument("--task", action="append", help="要导出的 task_id（可多次）")
    ap.add_argument("--all-tasks", action="store_true", help="导出全部候选任务")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="EvalTask JSONL 输出路径")
    ap.add_argument("--force", action="store_true", help="重复导出也强制写入")
    ap.add_argument("--db", default=str(DEFAULT_DB))
    ap.add_argument("--kimi-home", default=os.path.expanduser("~/.kimi-code"))
    ap.add_argument("--codex-home", default=os.path.expanduser("~/.codex"))
    ap.add_argument("--eval-proxy-dir", default=str(DEFAULT_EVAL_PROXY_DIR))
    args = ap.parse_args()

    if not args.all and not args.source and not args.export_eval and not args.export_web:
        ap.error("specify --all, --source, --export-eval or --export-web")

    con = connect(args.db)

    if args.export_eval:
        print("[export]", export_eval.export_tasks(
            con, args.out, task_ids=args.task,
            export_all=args.all_tasks, force=args.force))

    if args.export_web:
        print("[web]", export_web.export_web(con, args.web_out))

    if args.all or args.source:
        sources = ["kimi", "codex", "eval-proxy"] if args.all else [args.source]
        for src in sources:
            if src == "kimi":
                print("[kimi]", kimi_wire.ingest(con, args.kimi_home))
            elif src == "codex":
                print("[codex]", codex_rollout.ingest(con, args.codex_home))
            else:
                print("[eval-proxy]", eval_proxy.ingest(con, args.eval_proxy_dir))
        print("[tasks]", normalize.build_tasks(con))

    print("[db]", args.db, table_counts(con))
    con.close()


if __name__ == "__main__":
    main()
