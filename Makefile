.PHONY: help up down restart clean logs ps verify validate config-validate smoke incident unit dashboards fault reset k6 urls

help:
	@echo "Observability Hackathon starter — common commands"
	@echo "  make up               Build and start the full stack (docker compose up -d --build)"
	@echo "  make down             Stop the stack (keeps named volumes)"
	@echo "  make clean            Stop the stack and delete named volumes (data loss)"
	@echo "  make ps               Show container status (including loki-init)"
	@echo "  make logs             Follow logs for all services"
	@echo "  make verify           Static checks + config validation + live smoke test"
	@echo "  make smoke            Live smoke test against the running stack"
	@echo "  make incident         Inject a fault, verify alert -> auto-triage -> annotation (resets fault)"
	@echo "  make unit             Run AIOps unit tests in the built container"
	@echo "  make dashboards       Regenerate grafana/dashboards/*.json from code"
	@echo "  make fault            Inject a 50% payment-error fault for 120s into checkout-api"
	@echo "  make reset            Reset the checkout-api fault profile"
	@echo "  make k6               Run k6 load test against checkout-api (VUS=5 DURATION=45s)"
	@echo "  make urls             Print local UI / API URLs"

up:
	docker compose up -d --build

down:
	docker compose down --remove-orphans

clean:
	docker compose down -v --remove-orphans

restart:
	docker compose restart

logs:
	docker compose logs -f --tail=100

ps:
	docker compose ps -a

config-validate:
	sh scripts/validate-configs.sh

verify: config-validate smoke

smoke:
	python tests/smoke_test.py

incident:
	python tests/smoke_test.py --incident

unit:
	docker run --rm -v "$(CURDIR):/repo" -e PYTHONPATH=/repo/apps/aiops -w /repo --entrypoint python o11y-aiops:latest -m unittest discover -s /repo/tests -p "test_aiops_unit.py"

dashboards:
	cd apps/aiops && python -m app.build_static ../../grafana/dashboards

fault:
	sh scripts/demo-fault.sh

reset:
	sh scripts/demo-reset.sh

k6:
	sh scripts/run-k6.sh

urls:
	@echo "Grafana:        http://localhost:3000  (admin / admin by default)"
	@echo "AIOps Console:  http://localhost:8088"
	@echo "Prometheus:     http://localhost:9090"
	@echo "Alertmanager:   http://localhost:9093"
	@echo "Loki:           http://localhost:3100"
	@echo "Tempo:          http://localhost:3200"
	@echo "Collector:      http://localhost:13133/healthz"
	@echo "checkout-api:   http://localhost:8089"
	@echo "inventory-api:  http://localhost:8082"
