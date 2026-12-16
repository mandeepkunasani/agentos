.PHONY: up down logs test test-frontend reset
up:
	docker compose up -d --build
down:
	docker compose down
logs:
	docker compose logs -f api worker
test:
	cd backend && pytest
test-frontend:
	cd frontend && npm test
reset:
	docker compose down -v
