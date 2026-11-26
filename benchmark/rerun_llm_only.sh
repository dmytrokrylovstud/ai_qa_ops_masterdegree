#!/bin/zsh
cd "$(dirname "$0")"
until grep -q DONE run_all.log; do sleep 5; done
set -a; source ../backend/.env; set +a
for r in 1 2; do for api in shoplite taskboard; do
  ../backend/.venv/bin/python harness.py single --tool aiqa --api $api --mode llm_only --model gpt-4.1-mini --run $r
done; done
echo RERUN_DONE
