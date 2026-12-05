.PHONY: run test replay

# One-command local run: invariant tests, then the seeded calm/jump/toxic desk.
run:
	python run.py

test:
	python -m pytest -q

# Opt-in historical tape. Not part of the default timed run.
replay:
	python -c "import sys; sys.path.insert(0, 'src'); from mm.cli import main; raise SystemExit(main(['--replay', 'tests/fixtures/replay_ok.csv']))"
