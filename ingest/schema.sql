-- Agent Observatory 归一化存储 schema
-- 所有行带 source + source_id 唯一约束，ingest 幂等（INSERT OR REPLACE）
-- 时间统一 epoch ms UTC

CREATE TABLE IF NOT EXISTS cli_clients (
  client_id    TEXT PRIMARY KEY,
  cli_name     TEXT NOT NULL,
  cli_version  TEXT,
  first_seen_ms INTEGER,
  last_seen_ms  INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
  session_id   TEXT PRIMARY KEY,
  source       TEXT NOT NULL,          -- kimi-code | codex | eval-proxy
  source_id    TEXT NOT NULL UNIQUE,   -- 源侧稳定 ID（session 目录名 / rollout session_id / ep-session-<task_id>）
  client_id    TEXT NOT NULL,
  cwd          TEXT,
  title        TEXT,
  model        TEXT,
  started_ms   INTEGER,
  ended_ms     INTEGER,
  state        TEXT NOT NULL DEFAULT 'done',  -- active | done | error | abandoned
  raw_path     TEXT
);

CREATE TABLE IF NOT EXISTS turns (
  turn_id      TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL REFERENCES sessions(session_id),
  turn_index   INTEGER NOT NULL,
  prompt_text  TEXT,
  started_ms   INTEGER,
  ended_ms     INTEGER,
  status       TEXT NOT NULL DEFAULT 'ok',    -- ok | cancelled | error
  source       TEXT NOT NULL,
  source_id    TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id);

CREATE TABLE IF NOT EXISTS requests (
  request_id   TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL REFERENCES sessions(session_id),
  turn_id      TEXT,
  ts_ms        INTEGER NOT NULL,
  provider     TEXT,
  model        TEXT,
  status       TEXT NOT NULL DEFAULT 'ok',    -- ok | error | cancelled
  http_status  INTEGER,
  latency_ms   INTEGER,
  ttft_ms      INTEGER,
  input_tokens INTEGER NOT NULL DEFAULT 0,
  output_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd     REAL NOT NULL DEFAULT 0,
  source       TEXT NOT NULL,
  source_id    TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_requests_session ON requests(session_id);
CREATE INDEX IF NOT EXISTS idx_requests_ts ON requests(ts_ms);
CREATE INDEX IF NOT EXISTS idx_requests_model ON requests(model);

CREATE TABLE IF NOT EXISTS tool_calls (
  tool_call_id TEXT PRIMARY KEY,
  session_id   TEXT NOT NULL REFERENCES sessions(session_id),
  turn_id      TEXT,
  ts_ms        INTEGER NOT NULL,
  tool_name    TEXT NOT NULL,
  args_summary TEXT,
  duration_ms  INTEGER,
  status       TEXT NOT NULL DEFAULT 'ok',    -- ok | error
  source       TEXT NOT NULL,
  source_id    TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);

CREATE TABLE IF NOT EXISTS tasks (
  task_id      TEXT PRIMARY KEY,
  title        TEXT NOT NULL,
  intent       TEXT NOT NULL DEFAULT 'other',
  grade        TEXT NOT NULL DEFAULT 'C',     -- A | B | C replayability grade
  state        TEXT NOT NULL DEFAULT 'done',  -- active | done | error | abandoned
  eval_state   TEXT,                          -- INGESTED → … → FROZEN（导出后置 INGESTED）
  cwd          TEXT,
  created_ms   INTEGER,
  last_active_ms INTEGER,
  prompt_text  TEXT,
  prompt_norm  TEXT,                          -- 归一化 prompt，用于跨 session 归并
  taxonomy_json   TEXT NOT NULL DEFAULT '{}',
  provenance_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_tasks_intent ON tasks(intent);
CREATE INDEX IF NOT EXISTS idx_tasks_grade ON tasks(grade);
CREATE INDEX IF NOT EXISTS idx_tasks_last_active ON tasks(last_active_ms);

CREATE TABLE IF NOT EXISTS task_sessions (
  task_id      TEXT NOT NULL REFERENCES tasks(task_id),
  session_id   TEXT NOT NULL REFERENCES sessions(session_id),
  PRIMARY KEY (task_id, session_id)
);
CREATE INDEX IF NOT EXISTS idx_task_sessions_session ON task_sessions(session_id);

CREATE TABLE IF NOT EXISTS eval_exports (
  export_id    TEXT PRIMARY KEY,
  task_id      TEXT NOT NULL REFERENCES tasks(task_id),
  exported_ms  INTEGER NOT NULL,
  target_file  TEXT NOT NULL,
  eval_task_json TEXT NOT NULL
);
