# Privacy Boundary

Agent Observatory is local-first. The public source tree contains code, configuration examples, an empty Sites binding manifest, and a synthetic Dashboard fixture only.

## Never publish

The following paths are ignored and rejected by CI when tracked:

- `data/`, SQLite databases, exports, logs, and annotations;
- `public/observatory-data.json` and `app/observatory-data.json`;
- `config/llm.local.json`, `.env*`, credentials, and private pricing overrides;
- build output, dependency directories, runtime state, and temporary workspaces.

The tracked `app/observatory-data.example.json` is synthetic and is the only data embedded in a clean build.

## Local collection

`npm run dev` does not scan the home directory. Collection is explicit through `npm run collect` or `npm run dev:local`.

Local snapshots may contain prompt-derived titles, native session identifiers, project names, workspace paths, raw trace references, model names, timing, and token usage. Treat those files as sensitive even though they remain on disk and are Git-ignored.

Production builds fail closed while `public/observatory-data.json` exists, and artifact validation rejects any copied snapshot. The local-data workflow is for the development server only.

The optional LLM analyzer is disabled by default. When enabled, it sends only the task metadata documented in `scripts/analyze-local.mjs` to the endpoint selected in `config/llm.local.json`; the configured provider's privacy and retention policy then applies.

## Public-release checklist

1. Export tracked source without the original `.git` directory.
2. Build from a clean checkout that has no local snapshot.
3. Confirm the build embeds `synthetic-example`, not `local-snapshot`.
4. Scan all tracked files and the complete new history for names, emails, home paths, credentials, prompts, session identifiers, and internal document IDs.
5. Publish from a new root commit with a non-personal author identity.

Rewriting an existing repository cannot erase copies, pull-request refs, provider logs, or backups. A new repository and clean root history are the intended publication boundary.
