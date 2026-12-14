#!/usr/bin/env bash
for startup in hyperbase pulsequeue verifield ledgernest tensorforge voltcore; do
  echo "==================== STARTUP: $startup ===================="
  venv/bin/python backend/scripts/test_questions.py samples/.cache/5b9b8568a5dcbf9d.json samples/.cache/github_sahith69_333f5a13f55efa07.json "$startup" "$@"
done
