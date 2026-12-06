# One command: `make run` builds the image (tests run inside the build) and
# prices the sample book end to end, checking invariants on every row.

IMAGE ?= yubi-bond-engine
INPUT ?= data/sample_bonds.csv
PORT  ?= 8000
PY    ?= .venv/bin/python

.PHONY: run build test ui bench adversarial venv local-run local-test local-ui local-bench clean

run: build
	docker run --rm -v "$(CURDIR)/data:/app/data:ro" $(IMAGE) \
		python -m bondengine run --input $(INPUT) --output out/results.csv

build:
	docker build -t $(IMAGE) .

test: build
	docker run --rm $(IMAGE) python -m pytest -q -p no:cacheprovider

ui: build
	docker run --rm -p $(PORT):8000 $(IMAGE)

bench: build
	docker run --rm $(IMAGE) python -m bondengine bench --bonds 100000

adversarial: build
	docker run --rm $(IMAGE) python -m bondengine run --input data/adversarial_rows.csv --output out/adversarial.csv

# ---- without Docker (Python 3.11+)

venv:
	python3 -m venv .venv && .venv/bin/pip install --no-deps -r requirements-dev.txt

local-run:
	PYTHONPATH=src $(PY) -m bondengine run --input $(INPUT) --output out/results.csv

local-test:
	PYTHONPATH=src $(PY) -m pytest -q

local-ui:
	PYTHONPATH=src $(PY) -m bondengine serve --port $(PORT)

local-bench:
	PYTHONPATH=src $(PY) -m bondengine bench --bonds 100000

clean:
	rm -rf out .pytest_cache
