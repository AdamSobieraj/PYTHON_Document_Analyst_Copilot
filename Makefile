UV ?= uv

.PHONY: check lint format types contracts tests test-integration up down eval

# Quality gate (CLAUDE.md): lint + types + import contracts + tests.
# Unit and contract tests run here; compose-based integration tests
# live behind `test-integration` and `live`-marked tests never run in CI.
check: lint types contracts tests

lint:
	$(UV) run ruff check src tests eval
	$(UV) run ruff format --check src tests eval

format:
	$(UV) run ruff format src tests eval
	$(UV) run ruff check --fix src tests eval

types:
	$(UV) run mypy

contracts:
	$(UV) run lint-imports

tests:
	$(UV) run pytest

test-integration:
	$(UV) run pytest -m integration

# Accuracy eval against manually annotated fixtures — needs a live LLM
# (LLM_BASE_URL/LLM_API_KEY in .env) and reachable MCP servers; the
# report lands in eval/reports/. Never runs in CI.
eval:
	$(UV) run python eval/run_eval.py

up:
	docker compose up --build -d

down:
	docker compose down
