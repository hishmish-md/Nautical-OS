PYTHON ?= python3

.PHONY: all index test check clean-pyc

all: index test

index:
	$(PYTHON) tools/build_search_index.py

test:
	$(PYTHON) -m unittest discover -s tests -v

check: index test

clean-pyc:
	find . -type d -name '__pycache__' -exec rm -rf {} +
