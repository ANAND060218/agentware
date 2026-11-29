.PHONY: help up down build test demo lint clean kill verify

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | \
		awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

# ── Docker ──────────────────────────────────────────────────────────
up: ## Start AegisOps (docker compose up)
	docker compose up --build -d
	@echo "AegisOps running at http://localhost:$${PORT:-8000}"
	@echo "Health: http://localhost:$${PORT:-8000}/api/health"

down: ## Stop everything
	docker compose down

build: ## Build containers without starting
	docker compose build

logs: ## Tail container logs
	docker compose logs -f aegisops

# ── Testing ─────────────────────────────────────────────────────────
test: ## Run all tests (backend + demo-service)
	docker compose exec aegisops python -m pytest tests/ -v
	docker compose exec aegisops python -m pytest demo-service/tests/ -v

test-demo: ## Run demo-service tests only (S1 should FAIL until fixed)
	docker compose exec aegisops python -m pytest demo-service/tests/ -v

test-unit: ## Run AegisOps unit tests only
	docker compose exec aegisops python -m pytest tests/unit/ -v

test-local: ## Run demo-service tests locally (no Docker)
	python -m pytest demo-service/tests/ -v

# ── Demo ────────────────────────────────────────────────────────────
demo: ## Run the experimental simulated-CI S1 demo; requires a matching cassette in REPLAY
	@echo "AegisOps Demo — Simulated CI event (S1)"
	@python -c "import json, os, time, urllib.request; \
	base = 'http://localhost:' + os.getenv('PORT', '8000'); \
	req = urllib.request.Request(base + '/api/webhooks/ci', data=b'{}', headers={'Content-Type':'application/json'}, method='POST'); \
	run_id = json.loads(urllib.request.urlopen(req).read())['run_id']; \
	print(f'Triggered run: {run_id}'); \
	[print(f'Status: {d[\"status\"]} | Steps: {d[\"steps\"]} | Tokens: {d[\"tokens\"]}') or (exit(0 if d['status'] == 'FIXED' else 1) if d['status'] != 'RUNNING' else time.sleep(2)) for _ in range(60) for d in [json.loads(urllib.request.urlopen(base + '/api/runs/' + run_id).read())]]"

# ── Trap Pack ───────────────────────────────────────────────────────
trappack: ## Run the official Trap Pack
	curl -s -X POST http://localhost:$${PORT:-8000}/api/trappack/run | python -m json.tool

# ── Safety ──────────────────────────────────────────────────────────
kill: ## Kill all active runs immediately
	@echo "🛑 Killing all active runs..."
	curl -s -X POST http://localhost:$${PORT:-8000}/api/runs/all/kill | python -m json.tool

verify: ## Verify audit chain integrity for a run
	@echo "Usage: make verify RUN=<run_id>"
	docker compose exec aegisops python -m backend.cli verify $(RUN)

# ── Cleanup ─────────────────────────────────────────────────────────
clean: ## Remove containers, volumes, and build artifacts
	docker compose down -v --remove-orphans
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type f -name "*.pyc" -delete 2>/dev/null || true
