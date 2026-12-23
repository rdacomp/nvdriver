#!/bin/sh
set -eu
TASK_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$TASK_ROOT"
OUT="$TASK_ROOT/target/hwmon-fixture"
mkdir -p "$OUT"
cc -std=gnu11 -Itests/hwmon-mock tests/hwmon-mock/fixture.c -o "$OUT/fixture"
"$OUT/fixture"
# Old pm_runtime_get_if_active(dev, ign_usage_count) signature: via the Kbuild probe and the version fallback.
cc -std=gnu11 -Itests/hwmon-mock -DNV_RS_KBUILD_PROBED -DNV_RS_PM_RUNTIME_GET_IF_ACTIVE_IGN_USAGE tests/hwmon-mock/fixture.c -o "$OUT/fixture-ign-usage"
"$OUT/fixture-ign-usage"
cc -std=gnu11 -Itests/hwmon-mock "-DLINUX_VERSION_CODE=((6<<16)+(8<<8))" tests/hwmon-mock/fixture.c -o "$OUT/fixture-pre-6-9"
"$OUT/fixture-pre-6-9"
