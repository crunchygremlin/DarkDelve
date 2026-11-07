#!/usr/bin/env bash
# Run the test suite from the project root and preserve pytest's exit status.
# Usage: scripts/check.sh [pytest args...]
set -uo pipefail

cd "$(dirname "$0")/.."
python -m pytest -q "$@"
status=$?
echo "pytest exit=$status"
exit $status
