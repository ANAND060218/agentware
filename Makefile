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
demo: ## Run the primary demo (S1: inject fault, watcher detects, agent fixes)
	@echo "🚀 AegisOps Demo — S1: None-handling 500 in payment endpoint"
	@echo "   Injecting fault and waiting for autonomous fix..."
	curl -s -X POST http://localhost:$${PORT:-8000}/api/scenarios/s1/inject | python -m json.tool
	@echo "\n👀 Watch Mission Control at http://localhost:$${PORT:-8000}"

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
