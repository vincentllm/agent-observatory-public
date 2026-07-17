#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [[ "${SITES_ENV_READY:-}" != "1" ]]; then
  exec "${script_dir}/sites-env.sh" -- "$0" "$@"
fi

private_snapshot="${SITES_PROJECT_ROOT}/public/observatory-data.json"
if [[ -e "${private_snapshot}" ]]; then
  echo "Refusing to build while the ignored local observatory snapshot exists." >&2
  echo "Use npm run dev for local data, or move the snapshot outside public/ before building." >&2
  exit 78
fi

vinext="${SITES_PROJECT_ROOT}/node_modules/.bin/vinext"
if [[ ! -x "${vinext}" ]]; then
  echo "vinext is unavailable. Run npm run install:ci and wait for it to finish before building." >&2
  exit 69
fi

echo "Running bounded vinext build..."
node "${script_dir}/run-with-timeout.mjs" \
  "${SITES_BUILD_TIMEOUT:-3m}" \
  "${SITES_BUILD_KILL_AFTER:-10s}" \
  -- "${vinext}" build

"${script_dir}/validate-artifact.sh"
