.PHONY: install install-dev browser doctor demo run test lint typecheck report clean docker

install:
	pip install -r requirements.txt
	python -m playwright install chromium

install-dev: install
	pip install -r requirements-dev.txt

browser:
	python -m playwright install chromium

# Verify keys, provider reachability, browser and fixtures (read-only).
doctor:
	python -m leadforge doctor

# Enrich the three assignment targets with the configured provider.
run:
	python -m leadforge run postman.com supabase.com vapi.ai --graph

# Zero-key reproducible demo (uses the bundled cleaned-page fixtures).
demo:
	python -m leadforge run postman.com supabase.com vapi.ai --offline --graph

test:
	pytest

lint:
	ruff check src tests

typecheck:
	mypy src

report:
	python -m leadforge report output/output.json

docker:
	docker build -t leadforge:latest .

clean:
	rm -rf .cache output/artifacts output/logs output/graph.* .pytest_cache .ruff_cache .mypy_cache
