#!/bin/sh
# Frame-rate smoke test for the display + GPU fence path: kmscube in atomic mode (GBM/EGL render,
# explicit fences, page flips) for a fixed number of frames, failing below a minimum fps.
# A fence that only completes through its timeout (NV_RS_SEMSURF_FENCE_MAX_TIMEOUT_MS, 5 s) shows
# up here as ~0.2 fps while a single still frame still looks fine.
#
# Needs the display to itself (no compositor holding DRM master: stop sddm first) and a GL
# userspace that matches the loaded driver. Every open of the GPU runs under a timeout.
#
# kmscube renders through a GBM surface with the modifier given here. Without one, NVIDIA GBM places
# the linear surfaces in PCI memory, which display cannot scan out: the commit fails with EINVAL on
# stock 620 as well (SD-23 in the scanout-surfaces PR). The default is the NVIDIA block-linear
# modifier KWin uses on Turing; pass "none" to test the linear path.
#
# Usage: sh tools/kms_fps_smoke.sh [device] [frames] [min_fps] [modifier|none]
# Exit: 0 pass, 1 too slow or kmscube failed, 2 timed out (treat as a stop signal, AGENTS.md §2).
set -u
DEV=${1:-/dev/dri/card0}
FRAMES=${2:-300}
MIN_FPS=${3:-30}
MODIFIER=${4:-0x0300000000606014}
# Even at MIN_FPS the run fits with 10 s to spare for EGL start-up.
LIMIT=$((FRAMES / MIN_FPS + 10))

command -v kmscube >/dev/null || { echo "FAIL: kmscube not installed"; exit 1; }
if [ "$MODIFIER" = none ]; then
    set -- -A -D "$DEV" -c "$FRAMES"
else
    set -- -A -D "$DEV" -c "$FRAMES" -m "$MODIFIER"
fi
out=$(timeout "$LIMIT" kmscube "$@" 2>&1)
rc=$?
if [ "$rc" -eq 124 ]; then
    echo "FAIL: kmscube did not render $FRAMES frames within ${LIMIT}s (below $((FRAMES / LIMIT)) fps)"
    exit 2
fi
# kmscube reports "Rendered N frames in S sec (F fps)" when it stops after -c frames.
line=$(printf '%s\n' "$out" | grep -E '^Rendered [0-9]+ frames' | tail -1)
if [ "$rc" -ne 0 ] || [ -z "$line" ]; then
    printf '%s\n' "$out" | tail -15
    echo "FAIL: kmscube exit $rc, no frame report"
    exit 1
fi
fps=$(printf '%s\n' "$line" | sed -E 's/.*\(([0-9.]+) fps\).*/\1/')
if awk -v f="$fps" -v m="$MIN_FPS" 'BEGIN { exit !(f >= m) }'; then
    echo "PASS: $line (min $MIN_FPS fps)"
    exit 0
fi
echo "FAIL: $line (min $MIN_FPS fps)"
exit 1
