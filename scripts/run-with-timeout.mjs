#!/usr/bin/env node

import { spawn } from "node:child_process";

function milliseconds(value) {
  const match = String(value).match(/^(\d+(?:\.\d+)?)(ms|s|m|h)?$/);
  if (!match) throw new Error(`invalid duration: ${value}`);
  const scale = { ms: 1, s: 1000, m: 60000, h: 3600000 }[match[2] || "ms"];
  return Number(match[1]) * scale;
}

const separator = process.argv.indexOf("--");
if (separator !== 4 || process.argv.length < 6) {
  console.error("usage: run-with-timeout.mjs <timeout> <kill-after> -- <command> [args...]");
  process.exit(64);
}

const timeoutMs = milliseconds(process.argv[2]);
const killAfterMs = milliseconds(process.argv[3]);
const [command, ...args] = process.argv.slice(separator + 1);
const child = spawn(command, args, { stdio: "inherit", env: process.env });
let timedOut = false;
let killTimer;

const timeoutTimer = setTimeout(() => {
  timedOut = true;
  console.error(`command exceeded ${process.argv[2]}; sending SIGTERM`);
  child.kill("SIGTERM");
  killTimer = setTimeout(() => child.kill("SIGKILL"), killAfterMs);
}, timeoutMs);

child.once("error", (error) => {
  clearTimeout(timeoutTimer);
  if (killTimer) clearTimeout(killTimer);
  console.error(error.message);
  process.exit(69);
});

child.once("exit", (code, signal) => {
  clearTimeout(timeoutTimer);
  if (killTimer) clearTimeout(killTimer);
  if (timedOut) process.exit(124);
  if (signal) {
    console.error(`command terminated by ${signal}`);
    process.exit(1);
  }
  process.exit(code ?? 1);
});
