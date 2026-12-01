# Accuracy eval

Runs the real pipeline (live LLM + MCP servers) against manually annotated
fixtures and produces a markdown + JSON report — one command, per CLAUDE.md.

```
make eval              # = uv run python eval/run_eval.py
```

## Requirements (live run)

- `.env` with a working `LLM_BASE_URL` / `LLM_API_KEY` (same process
  settings the API/worker use).
- Reachable MCP servers (`rag_default`, ISO bases, Jira, Confluence) —
  the defaults point at the docker-compose network, so either run
  `make up` first or set the `*_MCP_URL` variables in `.env`.
- Never runs in CI (no secrets, no live LLM — the same rule as the
  `live`-marked tests).

Run-level knobs come from the profiled config, e.g. the per-fixture
timeout: `make eval` reads `eval.timeout_seconds` from `config/default.yaml`
(override: `APP__EVAL__TIMEOUT_SECONDS=600` or `--prof <profile>`).

## Fixtures

One JSON file per case in `eval/fixtures/` (or pass a single file /
another directory via `--fixtures`):

```json
{
  "id": "iso20022_pacs008_obowiazkowe_pola",
  "query": "Jakie pola są obowiązkowe w wiadomości pacs.008.001.02 ...?",
  "user_id": "eval-user",
  "permissions": ["read"],
  "expect": {
    "audit_status": ["ok", "high_confidence"],
    "min_sources": 1,
    "source_types": ["rag_iso20022"],
    "must_mention": ["pacs.008"]
  }
}
```

| field | meaning |
| --- | --- |
| `id` | unique case id (non-empty) |
| `query` | the question sent to the agent (non-empty) |
| `user_id` / `permissions` | identity for the run (defaults: `eval-user`, `["read"]`) |
| `expect.audit_status` | accepted final statuses (any-of) |
| `expect.min_sources` | minimum number of sources returned |
| `expect.source_types` | source types that must be present (matched against each source's `source_type` — the MCP server name unless the service overrides it) |
| `expect.must_mention` | substrings that must appear in the final answer (case-insensitive) |

All `expect` fields are optional; an empty `expect` means "the run must
complete without error".

## Report

Written to `eval/reports/eval_<UTC stamp>.{md,json}`. The markdown report
has a summary table plus per-fixture check details; the JSON report is
the machine-readable form. Exit codes: `0` = all fixtures passed,
`1` = at least one fixture failed, `2` = setup error (no fixtures,
missing LLM credentials, unreadable fixture file).

## Privacy

Reports carry fixture ids, verdicts, audit status, confidence, source
counts and check details — **never the generated answers or document
content** (CLAUDE.md privacy rule).
