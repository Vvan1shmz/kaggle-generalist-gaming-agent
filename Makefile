.PHONY: check test smoke

# Aggregate check used by the Loop Engineering checker agent.
check:
	bash scripts/check.sh

test:
	python3 -m unittest discover -s tests -t . -v

# Needs xvfb and the competition kit; not implemented yet (exits non-zero).
smoke:
	bash scripts/smoke_4games.sh
