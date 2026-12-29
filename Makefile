.PHONY: up down logs codegen typecheck test

up:
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f

codegen:
	cd apps/api && PYTHONPATH=. uv run python ../../scripts/export_openapi.py ../../openapi.json
	cd apps/web && pnpm run codegen

typecheck:
	cd apps/api && uv run mypy app tests
	cd apps/web && pnpm exec tsc --noEmit

test:
	cd apps/api && uv run pytest
	cd apps/web && pnpm exec tsc --noEmit
