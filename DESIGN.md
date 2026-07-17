# Agent Observatory Design

## Scope

Agent Observatory separates immutable local evidence from derived task summaries and public source code:

```text
Codex / Kimi / optional proxy traces
  -> source adapters
  -> ignored local store
  -> normalized sessions, tasks, usage, and timing
  -> ignored local snapshot
  -> Dashboard
```

Collectors preserve source-specific semantics while normalizing these token dimensions:

- non-cache input;
- output and reasoning output when available;
- cache read;
- cache creation/write;
- total normalized usage.

Timing keeps agent wall time, tool intervals, and model-active time separate. Net output throughput excludes tool intervals where the source provides enough evidence.

## Privacy architecture

The UI imports a tracked synthetic fixture at build time. A browser may replace it with `/observatory-data.json` only when the user explicitly generated that ignored local file. A clean CI or public build therefore cannot accidentally depend on a developer's local snapshot.

Raw trace content, prompt-derived titles, full paths, session identifiers, exports, and annotations stay outside Git. Optional remote annotation is a separate explicit action and never runs during build, test, or local collection.

## Evaluation boundary

The ingest layer can export candidate tasks for a separate evaluation harness, but the Dashboard is not a scoring authority. Replay context, sanitization, hidden tests, and verifier execution belong in the evaluation system and require their own review gates.

## Public build contract

- Node.js `>=22.13.0` and the committed npm lockfile are authoritative.
- `.openai/hosting.json` contains only logical optional bindings.
- `npm test` must build and validate the Worker artifact from a clean source checkout.
- CI rejects tracked local snapshots, databases, secrets, and generated artifacts.
