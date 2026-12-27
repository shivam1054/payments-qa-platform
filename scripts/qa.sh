#!/usr/bin/env bash
# One entry point for local runs and CI.
#   scripts/qa.sh fast        lint, types, unit, component, guards           (seconds)
#   scripts/qa.sh mr          everything an MR must pass                     (~1 min)
#   scripts/qa.sh sim [N]     N simulation seeds (default 500)
#   scripts/qa.sh deep        nightly depth: 5,000 seeds x 300 ops, deep property profile
#   scripts/qa.sh replay N    replay one simulation seed
#   scripts/qa.sh mutants     money-mutant suite (nightly, before release)
#   scripts/qa.sh matrix      regenerate docs/coverage-matrix.md
#   scripts/qa.sh evidence <report> [release]   audit bundle from a JUnit report
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p reports
PYTEST=(uv run pytest -p no:cacheprovider)
case "${1:-}" in
  lint)    uv run ruff check . && uv run ruff format --check . && uv run mypy ;;
  fast)    "$0" lint
           "${PYTEST[@]}" tests/unit tests/component tests/guards -q --junitxml=reports/fast.xml ;;
  mr)      "$0" lint
           "${PYTEST[@]}" tests -n auto -q --junitxml=reports/mr.xml
           uv run python scripts/check_junit.py reports/mr.xml --min-run 190 --max-skips 0 ;;
  sim)     "${PYTEST[@]}" tests/simulation -n auto -q --sim-seeds "${2:-500}" --junitxml=reports/sim.xml ;;
  deep)    HYPOTHESIS_PROFILE=deep "${PYTEST[@]}" tests/property -q --junitxml=reports/property-deep.xml
           "${PYTEST[@]}" tests/simulation -n auto -q --sim-seeds 5000 --sim-ops 300 \
             --sim-start "$(( $(date +%j) * 10000 ))" --junitxml=reports/sim-deep.xml ;;
  replay)  "${PYTEST[@]}" tests/simulation -p no:randomly -q --seed "${2:?seed}" -k keeps_every ;;
  mutants) uv run python scripts/mutants.py ;;
  matrix)  uv run python scripts/coverage_matrix.py ;;
  evidence) uv run python scripts/evidence.py "${2:?junit report}" ${3:+--release "$3" --require-clean} ;;
  *) sed -n '2,12p' "$0"; exit 2 ;;
esac
