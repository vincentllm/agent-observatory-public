#!/usr/bin/env node

import { createReadStream } from "node:fs";
import { mkdir, readdir, stat, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { basename, dirname, join, relative } from "node:path";
import { createInterface } from "node:readline";

const HOME = homedir();
const CODEX_ROOT = join(HOME, ".codex", "sessions");
const KIMI_ROOT = join(HOME, ".kimi-code", "sessions");
const PROXY_ROOT = process.env.EVAL_PROXY_DIR || join(HOME, ".local", "share", "eval-proxy");
const PROXY_JSONL = join(PROXY_ROOT, "data", "kimicode.jsonl");
const OUTPUT = new URL("../public/observatory-data.json", import.meta.url);
const emptyUsage = () => ({ input: 0, output: 0, cacheRead: 0, cacheWrite: 0, reasoning: 0, total: 0 });
const asNumber = (value) => Number.isFinite(Number(value)) ? Number(value) : 0;
const asMillis = (value) => { const parsed = iso(value); return parsed ? new Date(parsed).valueOf() : null; };

function unionDuration(intervals) {
  const ordered = intervals.filter(([start, end]) => Number.isFinite(start) && Number.isFinite(end) && end >= start).sort((a, b) => a[0] - b[0]);
  if (!ordered.length) return 0;
  let total = 0, start = ordered[0][0], end = ordered[0][1];
  for (const [nextStart, nextEnd] of ordered.slice(1)) {
    if (nextStart <= end) end = Math.max(end, nextEnd);
    else { total += end - start; start = nextStart; end = nextEnd; }
  }
  return total + end - start;
}

async function walk(root, predicate) {
  const found = [];
  async function visit(dir) {
    let entries = [];
    try { entries = await readdir(dir, { withFileTypes: true }); } catch { return; }
    for (const entry of entries) {
      const path = join(dir, entry.name);
      if (entry.isDirectory()) await visit(path);
      else if (entry.isFile() && predicate(path)) found.push(path);
    }
  }
  await visit(root);
  return found;
}

async function readJsonl(path, onEvent) {
  const lines = createInterface({ input: createReadStream(path, { encoding: "utf8" }), crlfDelay: Infinity });
  let count = 0;
  for await (const line of lines) {
    if (!line.trim()) continue;
    try { onEvent(JSON.parse(line)); count += 1; } catch { /* Preserve unparsed evidence in Raw. */ }
  }
  return count;
}

function compactTitle(text, fallback) {
  const value = String(text ?? "").replace(/\s+/g, " ").trim();
  if (!value) return fallback;
  return value.length > 92 ? `${value.slice(0, 89)}…` : value;
}

function iso(value) {
  if (!value) return null;
  const date = typeof value === "number" ? new Date(value < 10_000_000_000 ? value * 1000 : value) : new Date(value);
  return Number.isNaN(date.valueOf()) ? null : date.toISOString();
}

async function parseCodex(path) {
  let meta = {}, firstAt = null, lastAt = null, firstPrompt = "", turns = 0, tools = 0, complete = false, model = "unknown";
  let usage = emptyUsage();
  const agentStarts = new Map(), agentIntervals = [], toolStarts = new Map(), toolIntervals = [];
  const events = await readJsonl(path, (row) => {
    const at = iso(row.timestamp ?? row.payload?.started_at ?? row.payload?.completed_at);
    if (at) { firstAt = !firstAt || at < firstAt ? at : firstAt; lastAt = !lastAt || at > lastAt ? at : lastAt; }
    if (row.type === "session_meta") { meta = row.payload ?? {}; model = meta.model ?? meta.model_provider ?? model; }
    if (row.type === "turn_context") model = row.payload?.model ?? model;
    if (row.type === "event_msg" && row.payload?.type === "user_message") { turns += 1; firstPrompt ||= row.payload.message ?? ""; }
    if (row.type === "event_msg" && row.payload?.type === "task_started") agentStarts.set(row.payload.turn_id, asMillis(row.timestamp) ?? asNumber(row.payload.started_at) * 1000);
    if (row.type === "event_msg" && row.payload?.type === "task_complete") {
      complete = true;
      const start = agentStarts.get(row.payload.turn_id), end = asMillis(row.timestamp) ?? asNumber(row.payload.completed_at) * 1000;
      if (start && end >= start) agentIntervals.push([start, end]);
    }
    if (row.type === "event_msg" && row.payload?.type === "token_count") {
      const total = row.payload.info?.total_token_usage;
      if (total && asNumber(total.total_tokens) >= usage.total) {
        const rawInput = asNumber(total.input_tokens), cacheRead = asNumber(total.cached_input_tokens);
        usage = { input: Math.max(0, rawInput - cacheRead), output: asNumber(total.output_tokens), cacheRead, cacheWrite: 0, reasoning: asNumber(total.reasoning_output_tokens), total: asNumber(total.total_tokens) };
      }
    }
    const responseType = row.type === "response_item" ? String(row.payload?.type ?? "") : "";
    const callId = row.payload?.call_id;
    if (/function_call|custom_tool_call/.test(responseType) && !/output/.test(responseType)) {
      tools += 1;
      if (callId) toolStarts.set(callId, asMillis(row.timestamp));
    }
    if (/function_call_output|custom_tool_call_output/.test(responseType) && callId && toolStarts.has(callId)) {
      const start = toolStarts.get(callId), end = asMillis(row.timestamp);
      if (start && end && end >= start) toolIntervals.push([start, end]);
    }
  });
  const sessionId = meta.session_id ?? meta.id ?? basename(path, ".jsonl");
  const agentDurationMs = unionDuration(agentIntervals), toolDurationMs = unionDuration(toolIntervals), modelDurationMs = Math.max(0, agentDurationMs - toolDurationMs);
  return { id: `codex:${relative(CODEX_ROOT, path)}`, nativeSessionId: sessionId, title: compactTitle(firstPrompt, "Codex session"), source: "codex", sourceLabel: "Codex", model, cwd: meta.cwd ?? "unknown", project: meta.cwd ? basename(meta.cwd) || meta.cwd : "unknown", startedAt: firstAt ?? iso(meta.timestamp), endedAt: lastAt, state: complete ? "completed" : "observed", outcome: "unknown", confidence: 0.65, turns, tools, events, usage, timing: { agentDurationMs, toolDurationMs, modelDurationMs, netOutputTps: modelDurationMs > 0 ? usage.output / (modelDurationMs / 1000) : 0, method: "turn_wall_minus_tool_union" }, rawRef: path, parserVersion: "codex-rollout-v1" };
}

function kimiWorkdir(path) {
  const encoded = relative(KIMI_ROOT, path).split("/")[0] ?? "unknown";
  return encoded.replace(/^wd_/, "").replace(/_[0-9a-f]{12,}$/i, "").replaceAll("_", "/");
}

async function parseKimi(path) {
  let firstAt = null, lastAt = null, firstPrompt = "", turns = 0, tools = 0, cancelled = false, model = "unknown";
  const usage = emptyUsage();
  let modelDurationMs = 0;
  const toolStarts = new Map(), toolIntervals = [];
  const events = await readJsonl(path, (row) => {
    const at = iso(row.time ?? row.created_at);
    if (at) { firstAt = !firstAt || at < firstAt ? at : firstAt; lastAt = !lastAt || at > lastAt ? at : lastAt; }
    if (row.type === "turn.prompt") {
      turns += 1;
      if (!firstPrompt) firstPrompt = Array.isArray(row.input) ? row.input.filter((part) => part?.type === "text").map((part) => part.text).join(" ") : row.input ?? "";
    }
    if (row.type === "turn.cancel") cancelled = true;
    if (row.type === "context.append_loop_event" && row.event?.type === "tool.call") {
      tools += 1;
      if (row.event.toolCallId) toolStarts.set(row.event.toolCallId, asNumber(row.time));
    }
    if (row.type === "context.append_loop_event" && row.event?.type === "tool.result" && row.event.toolCallId && toolStarts.has(row.event.toolCallId)) {
      const start = toolStarts.get(row.event.toolCallId), end = asNumber(row.time);
      if (start && end >= start) toolIntervals.push([start, end]);
    }
    if (row.type === "context.append_loop_event" && row.event?.type === "step.end") {
      modelDurationMs += asNumber(row.event.llmFirstTokenLatencyMs) + asNumber(row.event.llmStreamDurationMs);
    }
    if (row.type === "usage.record") {
      model = row.model ?? model;
      usage.input += asNumber(row.usage?.inputOther);
      usage.output += asNumber(row.usage?.output);
      usage.cacheRead += asNumber(row.usage?.inputCacheRead);
      usage.cacheWrite += asNumber(row.usage?.inputCacheCreation);
    }
  });
  usage.total = usage.input + usage.output + usage.cacheRead + usage.cacheWrite;
  const toolDurationMs = unionDuration(toolIntervals), agentDurationMs = modelDurationMs + toolDurationMs;
  const sessionId = basename(dirname(dirname(dirname(path))));
  const cwd = kimiWorkdir(path);
  return { id: `kimi:${relative(KIMI_ROOT, path)}`, nativeSessionId: sessionId, title: compactTitle(firstPrompt, "Kimi Code session"), source: "kimi-code", sourceLabel: "Kimi Code", model, cwd, project: basename(cwd) || cwd, startedAt: firstAt, endedAt: lastAt, state: cancelled ? "cancelled" : "observed", outcome: "unknown", confidence: 0.55, turns, tools, events, usage, timing: { agentDurationMs, toolDurationMs, modelDurationMs, netOutputTps: modelDurationMs > 0 ? usage.output / (modelDurationMs / 1000) : 0, method: "llm_ttft_plus_stream_excluding_tools" }, rawRef: path, parserVersion: "kimi-wire-v1" };
}

function summarize(tasks) {
  const totals = tasks.reduce((sum, task) => {
    sum.tasks += 1; sum.turns += task.turns; sum.tools += task.tools;
    for (const key of Object.keys(sum.usage)) sum.usage[key] += task.usage[key] ?? 0;
    sum.timing.agentDurationMs += task.timing.agentDurationMs; sum.timing.toolDurationMs += task.timing.toolDurationMs; sum.timing.modelDurationMs += task.timing.modelDurationMs;
    return sum;
  }, { tasks: 0, turns: 0, tools: 0, usage: emptyUsage(), timing: { agentDurationMs: 0, toolDurationMs: 0, modelDurationMs: 0, netOutputTps: 0 } });
  totals.timing.netOutputTps = totals.timing.modelDurationMs > 0 ? totals.usage.output / (totals.timing.modelDurationMs / 1000) : 0;
  const bySource = Object.values(tasks.reduce((groups, task) => {
    const row = groups[task.source] ??= { source: task.source, label: task.sourceLabel, tasks: 0, tokens: 0 };
    row.tasks += 1; row.tokens += task.usage.total; return groups;
  }, {}));
  const byDay = Object.values(tasks.reduce((groups, task) => {
    const day = task.startedAt?.slice(0, 10); if (!day) return groups;
    const row = groups[day] ??= { day, input: 0, output: 0, cache: 0, total: 0 };
    row.input += task.usage.input; row.output += task.usage.output; row.cache += task.usage.cacheRead + task.usage.cacheWrite; row.total += task.usage.total; return groups;
  }, {})).sort((a, b) => a.day.localeCompare(b.day));
  return { ...totals, bySource, byDay };
}

async function sourceInventory(codexFiles, kimiFiles) {
  let proxy = { available: false, bytes: 0, path: PROXY_JSONL };
  try { const info = await stat(PROXY_JSONL); proxy = { available: true, bytes: info.size, path: PROXY_JSONL }; } catch {}
  return { codex: { files: codexFiles.length, path: CODEX_ROOT }, kimi: { files: kimiFiles.length, path: KIMI_ROOT }, evalProxy: proxy };
}

async function main() {
  const codexFiles = await walk(CODEX_ROOT, (path) => path.endsWith(".jsonl"));
  const kimiFiles = await walk(KIMI_ROOT, (path) => path.endsWith("wire.jsonl"));
  const tasks = [];
  for (const path of codexFiles) tasks.push(await parseCodex(path));
  for (const path of kimiFiles) tasks.push(await parseKimi(path));
  tasks.sort((a, b) => String(b.startedAt).localeCompare(String(a.startedAt)));
  const payload = { schemaVersion: 1, generatedAt: new Date().toISOString(), mode: "local-snapshot", inventory: await sourceInventory(codexFiles, kimiFiles), summary: summarize(tasks), tasks };
  await mkdir(new URL("../public/", import.meta.url), { recursive: true });
  const serialized = `${JSON.stringify(payload, null, 2)}\n`;
  await writeFile(OUTPUT, serialized, "utf8");
  console.log(`[collect] ${tasks.length} task candidates (${codexFiles.length} Codex, ${kimiFiles.length} Kimi) -> public/observatory-data.json`);
  console.log(`[collect] ${payload.summary.usage.total.toLocaleString()} normalized tokens`);
}

main().catch((error) => { console.error(error); process.exitCode = 1; });
