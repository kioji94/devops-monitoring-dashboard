.PHONY: install lint test dashboards validate up down e2e incident logs clean

PROM_IMAGE := $(shell awk '/^FROM/{print $$2}' docker/prometheus/Dockerfile)
AM_IMAGE   := $(shell awk '/^FROM/{print $$2}' docker/alertmanager/Dockerfile)

install:
	pip install -r requirements-dev.txt

lint:
	ruff check .
	ruff format --check .
	yamllint -c .yamllint.yml .

test:
	python -m pytest --cov=app --cov=incident-recorder --cov=scripts

dashboards:
	python scripts/build_dashboards.py

validate:
	docker run --rm -v "$(PWD)/prometheus:/etc/prometheus:ro" --entrypoint promtool $(PROM_IMAGE) check config /etc/prometheus/prometheus.yml
	docker run --rm -v "$(PWD):/work:ro" -w /work --entrypoint promtool $(PROM_IMAGE) test rules tests/prometheus/alerts_test.yml
	docker run --rm -v "$(PWD)/alertmanager:/cfg:ro" --entrypoint amtool $(AM_IMAGE) check-config /cfg/alertmanager.yml

up:
	docker compose up -d --build

down:
	docker compose down -v --remove-orphans

e2e:
	python scripts/e2e_test.py

# Manual incident: 40% errors + 800ms latency for 4 minutes, then recover.
incident:
	python scripts/chaos.py set --error-rate 0.4 --latency-ms 800
	sleep 240
	python scripts/chaos.py reset

logs:
	docker compose logs -f --tail=50

clean: down
	rm -rf artifacts .pytest_cache .ruff_cache .coverage coverage.xml
