#!/bin/sh
# Host test of the entry gate (kernel-open/nvidia/entry_gate.c), plain and under ThreadSanitizer where it works.
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$TASK_ROOT"
TASK_OUT="$TASK_ROOT/target/entry-gate"
mkdir -p "$TASK_OUT"
cc -std=gnu11 -O1 -Wall -Wextra -Werror -pthread tests/entry-gate/fixture.c -o "$TASK_OUT/fixture"
"$TASK_OUT/fixture"
if cc -std=gnu11 -O1 -g -pthread -fsanitize=thread tests/entry-gate/fixture.c -o "$TASK_OUT/fixture-tsan" 2>/dev/null; then
    "$TASK_OUT/fixture-tsan"
fi
