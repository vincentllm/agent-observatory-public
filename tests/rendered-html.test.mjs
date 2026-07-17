import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { rm, writeFile } from "node:fs/promises";
import test from "node:test";

const developmentPreviewMeta =
  /<meta(?=[^>]*\bname=["']codex-preview["'])(?=[^>]*\bcontent=["']development["'])[^>]*>/i;

test("renders development preview metadata", async () => {
  const workerUrl = new URL("../dist/server/index.js", import.meta.url);
  workerUrl.searchParams.set("test", `${process.pid}-${Date.now()}`);
  const { default: worker } = await import(workerUrl.href);

  const response = await worker.fetch(
    new Request("http://localhost/", {
      headers: { accept: "text/html" },
    }),
    {
      ASSETS: {
        fetch: async () => new Response("Not found", { status: 404 }),
      },
    },
    {
      waitUntil() {},
      passThroughOnException() {},
    },
  );

  assert.equal(response.status, 200);
  assert.match(
    response.headers.get("content-type") ?? "",
    /^text\/html\b/i,
  );
  const html = await response.text();
  assert.match(html, developmentPreviewMeta);
  assert.match(html, /Agent Task Observatory/);
  assert.match(html, /synthetic-example/);
  assert.doesNotMatch(
    html,
    /\/Users\/|\/home\/|\/mnt\/[A-Za-z]\/|[A-Za-z]:[\\/]Users[\\/]/,
  );
});

test("refuses a production build when a private local snapshot exists", async () => {
  const snapshot = new URL("../public/observatory-data.json", import.meta.url);
  await writeFile(snapshot, '{"mode":"local-snapshot"}\n', "utf8");
  try {
    const result = await new Promise((resolve, reject) => {
      const child = spawn("bash", ["scripts/build-verified.sh"], {
        cwd: new URL("..", import.meta.url),
        env: process.env,
        stdio: ["ignore", "pipe", "pipe"],
      });
      let stderr = "";
      child.stderr.setEncoding("utf8");
      child.stderr.on("data", (chunk) => { stderr += chunk; });
      child.once("error", reject);
      child.once("close", (code) => resolve({ code, stderr }));
    });
    assert.equal(result.code, 78);
    assert.match(result.stderr, /Refusing to build/);
  } finally {
    await rm(snapshot, { force: true });
  }
});
