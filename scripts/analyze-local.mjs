import { createHash } from "node:crypto";
import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import OpenAI from "openai";

const root = process.cwd();
const configPath = process.env.OBSERVATORY_LLM_CONFIG || path.join(root, "config", "llm.local.json");
const snapshotPath = path.join(root, "public", "observatory-data.json");
const outputPath = path.join(root, "data", "llm-annotations.json");

async function loadConfig() {
  try { return JSON.parse(await readFile(configPath, "utf8")); }
  catch (error) {
    if (error?.code !== "ENOENT") throw error;
    throw new Error(`Missing ${configPath}. Copy config/llm.example.json to config/llm.local.json first.`);
  }
}

function parseJson(text) {
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/i)?.[1];
  const candidate = fenced || text.slice(text.indexOf("{"), text.lastIndexOf("}") + 1);
  return JSON.parse(candidate);
}

function taskPayload(task) {
  return { taskId: task.id, title: task.title, tui: task.source, model: task.model,
    project: task.project, state: task.state, turns: task.turns, tools: task.tools,
    usage: task.usage, timing: task.timing };
}

const config = await loadConfig();
if (!config.enabled) throw new Error("LLM analysis is disabled in config/llm.local.json.");
if (config.sendRawTrajectory) throw new Error("Raw trajectory upload is intentionally unsupported in V2.");
const keyName = config.apiKeyEnv || "OBSERVATORY_LLM_API_KEY";
const apiKey = process.env[keyName];
if (!apiKey) throw new Error(`Missing API key environment variable: ${keyName}`);

const snapshot = JSON.parse(await readFile(snapshotPath, "utf8"));
const limitArg = process.argv.find((arg) => arg.startsWith("--limit="));
const limit = Math.min(Number(limitArg?.split("=")[1] || config.maxTasksPerRun || 10), 100);
const client = new OpenAI({ baseURL: config.baseURL, apiKey, timeout: config.timeoutMs || 60000 });
const annotations = [];

for (const task of snapshot.tasks.slice(0, limit)) {
  const payload = taskPayload(task);
  const completion = await client.chat.completions.create({
    model: config.model, temperature: 0.1,
    messages: [
      { role: "system", content: "Label coding-agent task metadata. Return JSON only with: title, normalizedGoal, intent, domain, summary, boundaryDecision(single_task|multi_task|uncertain), boundaryConfidence(0..1), riskLabels(string[]). Do not invent facts." },
      { role: "user", content: JSON.stringify(payload) },
    ],
  });
  const analysis = parseJson(completion.choices[0]?.message?.content || "");
  annotations.push({ taskId: task.id,
    inputHash: createHash("sha256").update(JSON.stringify(payload)).digest("hex"),
    analyzer: { model: config.model, promptVersion: "task-metadata-v1" }, analysis,
    createdAt: new Date().toISOString() });
  process.stdout.write(`Analyzed ${annotations.length}/${limit}\n`);
}

await mkdir(path.dirname(outputPath), { recursive: true });
await writeFile(outputPath, `${JSON.stringify({ schemaVersion: 1, annotations }, null, 2)}\n`);
process.stdout.write(`Saved local-only annotations to ${outputPath}\n`);
