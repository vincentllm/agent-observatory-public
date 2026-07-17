#!/usr/bin/env bash
set -euo pipefail

forbidden_paths='^(data/|dist/|node_modules/|public/observatory-data\.json$|app/observatory-data\.json$|config/llm\.local\.json$|\.env|.*\.pem$|\.sites-runtime/|\.wrangler/|\.vinext/)'
tracked_forbidden="$(git ls-files | grep -E "${forbidden_paths}" || true)"
if [[ -n "${tracked_forbidden}" ]]; then
  echo "Local, generated, or credential-bearing paths are tracked:" >&2
  echo "${tracked_forbidden}" >&2
  exit 1
fi

slash='/'
windows_users='Users'
absolute_path_pattern="(${slash}Users/[^/<[:space:]]+|${slash}home/[^/<[:space:]]+|${slash}mnt/[A-Za-z]/|[A-Za-z]:[\\\\/]+${windows_users}[\\\\/]+[^\\\\/[:space:]]+)"
absolute_home_files="$(git grep -l -I -E "${absolute_path_pattern}" -- . || true)"
if [[ -n "${absolute_home_files}" ]]; then
  echo "Machine-specific absolute paths are present in:" >&2
  echo "${absolute_home_files}" >&2
  exit 1
fi

credential_pattern='(gh[pousr]_[A-Za-z0-9_]{20,}|sk-[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)'
credential_files="$(git grep -l -I -E "${credential_pattern}" -- . || true)"
if [[ -n "${credential_files}" ]]; then
  echo "Credential-shaped content is present in:" >&2
  echo "${credential_files}" >&2
  exit 1
fi

email_pattern='[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}'
email_files="$(git grep -l -I -E "${email_pattern}" -- . || true)"
if [[ -n "${email_files}" ]]; then
  echo "Email addresses are present in public source files:" >&2
  echo "${email_files}" >&2
  exit 1
fi

node --input-type=module <<'NODE'
import { readFile } from "node:fs/promises";

const fixture = JSON.parse(await readFile("app/observatory-data.example.json", "utf8"));
if (fixture.mode !== "synthetic-example") {
  throw new Error("the tracked Dashboard fixture must be synthetic-example");
}
const serialized = JSON.stringify(fixture);
for (const marker of [
  "/" + "Users/",
  "/" + "home/",
  "/" + "mnt/",
  "C:" + "\\" + "Users\\",
  "@users.noreply.github.com",
]) {
  if (serialized.includes(marker)) throw new Error(`synthetic fixture contains forbidden marker: ${marker}`);
}
NODE

echo "Public source boundary passed."
