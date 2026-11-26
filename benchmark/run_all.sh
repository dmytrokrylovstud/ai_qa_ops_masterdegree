#!/bin/zsh
cd "$(dirname "$0")"
set -a; source ../backend/.env; set +a
P=../backend/.venv/bin/python
M=gpt-4.1-mini
for api in shoplite taskboard; do
  $P harness.py single --tool manual --api $api
done
for r in 1 2 3 4 5; do
  for api in shoplite taskboard; do
    $P harness.py single --tool aiqa --api $api --mode hybrid --model $M --run $r
    $P harness.py single --tool aiqa --api $api --mode llm_only --model $M --run $r
    $P harness.py single --tool schemathesis --api $api --run $r
  done
  $P harness.py single --tool aiqa --api taskboard --scenario postman --mode hybrid --model $M --run $r
done
for r in 1 2 3; do
  for api in shoplite taskboard; do
    $P harness.py single --tool aiqa --api $api --mode deterministic --run $r
    $P harness.py single --tool aiqa --api $api --mode hybrid --model gpt-4o-mini --run $r
    $P harness.py single --tool aiqa --api $api --mode hybrid --model gpt-5.4-mini --run $r
  done
  $P harness.py single --tool aiqa --api taskboard --scenario postman --mode deterministic --run $r
  $P harness.py adaptive --run $r --model $M
done
$P harness.py adaptive --run 1 --mode deterministic --model $M
echo DONE
