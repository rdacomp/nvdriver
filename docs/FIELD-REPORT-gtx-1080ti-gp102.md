# Field report: GTX 1080 Ti (GP102, 10de:1b06), VBIOS 86.02.39.00.9E — Boost 3.0, Gen3, opt-in SM VF offset

Status: **installed and working**, boot-persistent. Written 2026-12-19 against the cleaned
series on `gp102-boost3-pr` (base `pr530` `efb50f37`; content from `95dfb435`). Everything
below was measured on the machine described; nothing is extrapolated from another host.

Tags: `[O]` observed on the card (live silicon), `[A]` static/emulated analysis.

## Environment

| Item | Value |
|---|---|
| GPU | 1× NVIDIA GeForce GTX 1080 Ti (GP102), `10de:1b06`, VBIOS `86.02.39.00.9E` |
| Host / kernel | `kamay-l`, Debian kernel `6.12.122+deb13-amd64`, x86_64 |
| Stock comparison | stock `nvidia.ko` `580.95.05` with the same userspace (`libcuda`/`libnvidia-ml` `580.95.05`); the repository parity target is `580.178.04`, this host's installed stock driver is `580.95.05` |
| nvdriver options | `uvm_sysfs_compat=1 runtime_engines=1 pci_target=* gp10x_fan_pmu=1 force_pcie_gen=3 gp10x_boost3=1 gp10x_mclk_p0=3 gp10x_boost3_sm_offset_mhz=75` |
| Workload | Strata engine on `:8090`, `qwen4-35b-a3b-abliterated-ud-q4_k_m`, streaming decode (600 tokens) and fresh uncached prefill (2K/8K/32K/100K prompts), `nvidia-smi` and hwmon sampled during load |

## What the driver reads from the ROM `[O]`/`[A]`

- **Factory OC v1.0** (`BIT 'P' +0x98`): 254 MHz GPC2CLK delta, bounded by the `BIT 'C'`
  Clock Domains overclock range. With `gp10x_boost3_sm_offset_mhz=75` (150 MHz GPC2CLK) the
  ladder top reaches 2100 MHz SM. `[A]` parser + `[O]` values.
- **Power Policy 3.x TGP envelope**: min 125 W, rated 250 W, max 375 W (the `nvidia-smi`
  default/max limits agree). `MAX_POWER_LIMIT_MW` accepts VBIOS tables up to 400 W.
- **PMGR fn `0x08`** (`PWR_MONITOR_GET_STATUS`, unit `0x18`): board power sampled from the
  active INA3221 channels (mask `0x07`) before the class `0x28` super-surface query. Bring-up
  notes `0x4c47_0280..0284` log the route/mask/total/per-channel readings once per change.

## Observed `[O]`

- **Clocks under load**: core `2100 MHz` in decode, `2100 MHz` memory (`gp10x_mclk_p0=3`,
  VBIOS P0 5508 MHz vs stock 5514 MHz at the same +800 offset), PCIe `Gen3 8.0 GT/s` x16
  (H2D 8.2 GB/s; the boot Gen1 link was 3.3 GB/s). Bring-up note `0x4c47_028c` reports
  `before/target/after` of the link override.
- **Power**: 375 W limit accepted and reported (`nvidia-smi` current = max = 375 W,
  hwmon `power1_cap=375000000`). Under prefill the board draws up to ~390 W measured by
  hwmon (the stock driver reports the same peak); `nvidia-smi` `power.draw` under nvdriver
  clamps its instantaneous field at 300 W in this build.
- **Temperature**: 32–41 C under the tested loads with coolercontrold active; well below the
  VBIOS 84 C thermal target.
- **Idle**: `P0` 2100 MHz / 5508 MHz / ~115 W (nvdriver does not yet implement the stock
  idle P8 transition; power cost only, not a throughput difference). See the follow-up
  below: Boost 3.0 now parks at the verified P8 baseline (`607 MHz` / `405 MHz` / ~24 W)
  after `idle_pstate_delay_s` and wakes on GPU activity.

## Paired A/B against stock `580.95.05` (same boot, RAM at 2200 MT/s) `[O]`

Medians of 5 decode trials and 3 prefill trials per size (ranges in parentheses).

| Workload | nvdriver | stock `580.95.05` | delta |
|---|---:|---:|---:|
| decode 600 tok, tok/s | 69.4 / 66.6 (61.8–70.8) | 70.6 (68.2–74.2) | -2 to -5% |
| prefill 2K, tok/s | 786.9 / 780.6 (778.7–834.8) | 757.0 (731.9–765.1) | +3.5% |
| prefill 8K, tok/s | 881.7 / 881.9 (869.8–888.7) | 905.8 (900.7–914.7) | -2.7% |
| prefill 32K, tok/s | 878.2 / 875.1 (874.9–883.2) | 912.4 (911.4–918.3) | -3.8% |
| prefill 100K, tok/s | 832.0 / 831.8 (829.8–832.1) | 879.7 (879.4–884.8) | -5.4% |

Clocks under load during prefill 32K: nvdriver GPC mean 1991 MHz (min 1582 MHz) vs stock
mean 2063 MHz (min 1999 MHz); board power hwmon mean 272–287 W (max 392–432 W) vs stock
`nvidia-smi` mean 305 W (max 390 W).

## Limitations

- Single card and single host; one boot per driver phase. The prefill gap is real at 8K+ but
  the 2K result is inside the trial spread.
- The stock driver version on this host is `580.95.05`, not the repository's `580.178.04`
  reference; the comparison is against the installed stock driver.
- `nvidia-smi` `power.draw` under nvdriver clamped at 300 W in the Part A build (the
  `0x2080a613` builder clamped at 300 W); a later commit raises that ceiling to 500 W so
  nvidia-smi matches the live PMGR/INA3221 sample. hwmon `power1_average` is the live
  sample and is the number used above.
- `gddr5x_timing_profile=1` was not enabled for these runs. On 2026-12-19 the signed
  runtime logged `Pascal GDDR5X timings applied (profile=1): t0 12 -> 20, t1 3 -> 5`
  before the engine started; one 10-token request completed (33.2 tok/s) and the next
  request produced no engine completion (`reply ok: False`) with no kernel Xid. The
  values are applied at first open, before any runtime baseline exists, so this is not a
  restore-ordering problem; the timing values themselves are not verified against stock,
  which leaves the VBIOS timings at P0. It remains opt-in and off.

## Follow-up: proportional power backoff in the Boost 3.0 governor (2026-12-19) `[O]`

The Part A A/B exposed the prefill gap: during 32K prefill nvdriver's GPC clock histogram
spent 9/75 samples at the rated 1582 MHz floor and max power was 392-432 W on hwmon, while
stock held a 2063 MHz mean (min 1999 MHz) at a 305 W mean. The governor's rule for a sample
above `limit + 25 W` (400 W at the 375 W limit) dropped straight to the rated point; at the
2100 MHz / 1062.5 mV ladder top a prefill burst reaches ~431 W, so the governor repeatedly
cliff-dropped 14 bins to 1582 MHz and then ramped +6 bins per 200 ms tick back to the top.

The governor now applies a proportional 4..=14-bin drop for a sample above `limit + 25 W`
(a severe +150 W overshoot still reaches rated) and settles near the top of the ladder.
Same-boot re-measurement after the fix (3 prefill trials per size):

| Workload | nvdriver before fix | nvdriver after fix | stock `580.95.05` | after vs stock |
|---|---:|---:|---:|---:|
| prefill 2K, tok/s | 783.8 | 823.5 (803.0-827.2) | 757.0 | +8.8% |
| prefill 8K, tok/s | 881.8 | 898.1 (878.9-899.7) | 905.8 | -0.9% |
| prefill 32K, tok/s | 878.2 | 895.8 (894.7-897.3) | 912.4 | -1.8% |
| prefill 100K, tok/s | 831.9 | 855.9 (855.4-856.0) | 879.7 | -2.7% |

After the fix, 32K prefill clock mean was 2077.9 MHz (min 2012, max 2100; no 1582 MHz
samples), power smi mean 284.9 W (max 348.7 W), temp max 41 C. Decode stayed at 2100 MHz
core / 5508 MHz memory; its re-measurement was noisy (67.0 then 65.6 tok/s median) with a
concurrent host `fastdiskrsync`/memory-pressure load, and the governor change does not
affect a decode that stays below the power limit.

## Follow-up: 3-trial same-boot A/B and boosted slave clocks (2026-12-20) `[O]`

The earlier single-sample prefill comparison above put the gap at 8%; a 3-trial same-boot
A/B at RAM 3200 MT/s (`/root/nvdriver-ab-results-20261220/`, decode 5 trials, prefill 3
trials per size, stock and nvdriver and the post-change nvdriver build) shows decode and
2K clearly ahead, 8K equal, and 32K/100K ~1.2% behind:

| Workload | stock `580.95.05` | nvdriver before | nvdriver after | after vs stock |
|---|---:|---:|---:|---:|
| decode 600 tok, tok/s | 77.7 | 80.3 | 81.2 | +4.5% |
| prefill 2K, tok/s | 767.4 | 839.1 | 838.7 | +9.3% |
| prefill 8K, tok/s | 907.6 | 906.8 | 910.7 | +0.3% |
| prefill 32K, tok/s | 914.4 | 899.6 | 903.3 | -1.2% |
| prefill 100K, tok/s | 871.7 | 857.2 | 861.3 | -1.2% |

Root cause of the remaining 32K/100K delta: the Boost 3.0 ladder clamped the slave clocks
(XBAR/SYS) to the P-state maxima (P0 max 3695/3417 MHz), while stock raises them with the
master (XBAR 4050-4126 MHz, SYS 3569-3645 MHz at 2100+ MHz GPC; stock also reaches 4278 MHz
GPC2 = 2139 MHz SM during a prefill boost, above P0's 3822 MHz maximum plus the 404 MHz
ladder delta). The boosted ladder now follows the evaluated VF point plus the delta up to
`MAX_BOOST3_GPC2_MHZ` and passes a higher slave upper bound, so XBAR/SYS rise above their
P-state maxima with the master. Temp max stayed <= 42 C under the A/B.

## Follow-up: Boost 3.0 idle park and 20 ms wake (2026-12-20) `[O]`

With a resident CUDA context (`strata.service` loaded, idle between requests) the Boost 3.0
runtime held the last boosted point indefinitely — `P0` 2088-2100 MHz GPC / 5508 MHz MCLK /
~117 W / 44 C — because the closed-loop governor only follows power and thermal headroom,
and the CUDA Subdevice keeps its `PERF_BOOST` reference across requests; the existing
owner-release restore therefore ran only when the context closed.

The GP102 runtime clock now runs an idle-park state machine
(`src/nvidia/src/gpu/gp10x_idle_park.rs`) on the 200 ms boost tick. `NV_PGRAPH_STATUS`
(`0x400700`) and bit 31 of `NV_PFIFO_ENGINE_STATUS` (`0x2640`) — the registers behind the
hwmon `gpu_util_pct` fallback — plus the RM activity epoch sample GPU activity. After
`idle_pstate_delay_s` (default 5 s, the existing module parameter) of quiet samples while a
boost owner is held, the runtime restores the verified baseline: FLL baseline
`607 MHz` core, MCLK SEQ3+SEQ4 to `405 MHz`, `0.700 V` rail. While parked the runtime
worker polls every 20 ms (`nv_rs_runtime_set_wake_tick` in `gpu_owner.c`); the first active
sample (or a new boost acquire) wakes directly to the saved boosted ladder point, clamped
to the live voltage ceiling and floored at rated, so the ladder does not re-climb from
rated. The verbose per-step raise bring-up notes are suppressed during the wake because
each serial-console line costs ~6 ms and stretched the P8-to-P0 transition from ~100 ms to
~220 ms; new notes `4c4702c0`..`4c4702c5` record park, wake, failure, trigger and deep idle. Teardown,
owner release, thermal latches and rollback paths clear the wake poll and fall back to the
existing restore/retirement logic.

Same-boot measurements on the card `[O]`:

| State | GPC | MCLK | Board power (hwmon) | Temp |
|---|---:|---:|---:|---:|
| Idle before (context open) | 2088-2100 MHz | 5508 MHz | 116.5-117.2 W | 34-44 C |
| Idle after park (10 s quiet, hwmon) | 607 MHz | 405 MHz | 23.4-24.0 W | 27-28 C |

Idle samples were stable at `607 MHz / 405 MHz / 23.4-24.0 W / 27-28 C`; `nvidia-smi`
(non-idle-instrumented) reports `P0 607 MHz / 405 MHz / 25 W`, and hwmon
`gpu_util_pct`/`mem_util_pct` are 0. The board power limit stays 375 W.

The full A/B suite (`ab_bench.py` protocol with hwmon-only idle sampling and the saved
`/tmp/ab_prompts_20261220.json` prompts) on the parked build:

| Workload | prior nvdriver (2026-12-20) | idle-park build | delta |
|---|---:|---:|---:|
| decode 600 tok, tok/s | 81.2 | 80.4 (80.4, 81.6, 69.2, 84.3, 79.1) | noise |
| prefill 2K, tok/s | 838.7 | 842.1 (816.4, 842.1, 844.6) | +0.4% |
| prefill 8K, tok/s | 910.7 | 909.4 | -0.1% |
| prefill 32K, tok/s | 903.3 | 901.0 (901.0, 900.4, 904.0) | -0.3% |
| prefill 100K, tok/s | 861.3 | 859.2 | -0.2% |

Clocks under load stayed at `2100 MHz` core (decode 100% of samples) and `5508 MHz` memory;
32K prefill GPC mean was 2077.2 MHz (min 2025, no 1582 MHz floor samples), hwmon power mean
305.1 W (max 349.6 W), temp max 41 C.

Idle-wake path `[O]`: the worker's 20 ms poll was observed at 23-27 ms between samples; a
fresh 2K prefill after 10 s idle measured 812-816 tok/s vs 824 tok/s back-to-back with
fresh prompts, a fresh 32K prefill after idle 910.4 vs 916.6 tok/s warm, and a 600-token
decode after 10 s idle had 189 ms TTFT vs 78 ms warm (server decode rate 83.0 vs 73.0 tok/s,
within draft-acceptance variance). `nvidia-smi --query-gpu` itself opens a short-lived RM
client that wakes the parked runtime for ~5 s, so idle numbers above were sampled from
hwmon only. No Xid, oops or quarantine occurred and module unload stayed clean.

Limitations at the time of the first park commit: the parked core clock was the boot FLL
baseline (607 MHz), not stock's 139-303 MHz P8 point, so idle power was ~24 W rather than
stock's ~12 W. The deep-idle follow-up below steps the core FLL to the VBIOS P8 minimum
(139 MHz core) at the unchanged boot rail, reaching ~19.3 W; the remaining gap to stock
was not closed before the 2026-12-20 450 mV experiment hung the card (see below). The
P8->P0 voltage+SEQ2 transition still takes ~100 ms after the first activity sample (a
spin-kernel probe detected the busy registers ~90-100 ms after launch at P8).

## Follow-up: teardown clock-snapshot acceptance and direct-unbind stop (2026-12-20) `[O]`

A direct unbind/module unload in boot `-1` failed teardown on the pre-PMU clock snapshot
compare (`runtime worker teardown failed (-5); GPU session quarantined`, `GP107 retirement
failed, reboot required before reuse or unload`): after the PMU/firmware normalized the
FLL request words (mode 3 -> 1, bit 29 cleared, GP102 has no bit 16 lock bit) the raw
snapshot no longer matched even though the frequency was restored. The request words are
now compared by coefficient with a valid mode 1|3 (VID/control exact, GP102 control uses
the enable bit only), the mismatch words are logged through bring-up notes
`0x4c47_02b0..02b3`, and `nv_rs_gpu_owner_begin_remove` stops and joins the runtime worker
before `nv_rs_rmapi_node_gpu_remove` withdraws the RMAPI node.

## Follow-up: deep idle to the VBIOS P8 minimum clocks (2026-12-20) `[O]`

The idle park from the previous commit restored only the boot snapshot (607 MHz core,
405 MHz MCLK, 693.75 mV rail, ~24 W), while stock idles the same card at P8 `139 MHz` core
/ `405 MHz` MCLK / `~11.5-12.3 W`. The GTX 1080 Ti VBIOS `86.02.39.00.9E` P8 state
(id 8) gives the core clock bounds `GPC2CLK 278..=1215 MHz`, `XBAR2CLK 1088..=1215 MHz`
and `SYS2CLK 1088..=1215 MHz`; the stock P8-minimum CLK_0b request fixture already uses
`278/1088/1088 MHz` (139 MHz SM). The runtime clock now selects that deep point after the
baseline restore:

- `gp107_clock_transition::p8_min_operating_point` reads the boot P-state
  (`ClockPstates::initial_id`, P8), takes each domain's `min_mhz`, rounds it down to the
  FLL grid (`278 MHz` GPC2CLK = `139 MHz` core, `1088 MHz` XBAR2CLK, `1088 MHz` SYS2CLK)
  and clamps it to the baseline clocks. The logic rail is the unchanged boot/P8 rail
  (`693.75 mV`, duty `0x3f`); the park does not lower the rail.
- `ClockHardware::enter_deep_idle` issues a descending CLK_0b request from the restored
  baseline and verifies all six GPC controllers plus XBAR/SYS read back at the target; a
  failure restores the boot baseline clocks and logs note `4c4702c4` (deep target entered,
  GPC2CLK kHz) or `4c4702c5` (selection/transition failure). The deep state is separate
  from `baseline` so wake/teardown still restore the pre-PMU snapshot; `raise_to` keeps
  the boot baseline when waking from deep idle, and `restore_gp102` forces the FLL restore
  when `deep_idle` is set. The idle-park state machine and 20 ms wake poll are unchanged.
- `decode_nafll_khz` now accepts `ndiv` down to 1 (previously 40), so the live NAFLL
  telemetry publishes the 139 MHz P8-minimum clock (previously the 278 MHz ndiv 11 read
  would have been dropped as invalid).

Hardware evidence on the card with `strata` resident (`[O]`, hwmon only, no `nvidia-smi`
polling):

| State | Core | XBAR/SYS | MCLK | Rail (hwmon `in0_input`) | Board power (hwmon) | Temp |
|---|---:|---:|---:|---:|---:|---:|
| Park at boot baseline (before) | 607 MHz | 1215 MHz | 405 MHz | 693 mV | 23.4-24.0 W | 24-28 C |
| Deep idle after park (after) | 139 MHz | 1088 MHz | 405 MHz | 693 mV | 19.3-19.6 W | 24-25 C |

The deep park succeeded on every park cycle (`4c4702c4 00043df0` = 278 MHz GPC2CLK,
GPC/SYS/XBAR readback verified) with no Xid or oops. The remaining ~7.8 W gap to stock's
~11.5-12.3 W at the same reported clocks was not explained by the 50 Hz worker telemetry
refresh: throttling that refresh to 200 ms while keeping the 20 ms activity sampling left
idle power at 19.3 W.

Limitations and the 450 mV experiment (2026-12-20): the GPC V/F program's lowest point is
`607 MHz GPC2CLK @ 450 mV`; requesting that 450 mV rail while parked at `278/1088/1088 MHz`
was accepted by VOLT validate but hung the GP102 on the set/next PMU request (PMU error
`0x40`, `lspci` `DevSta TransPend+`, `UESta CmpltTO+`). Teardown failed and the runtime
quarantined the session (`GP107 retirement failed, reboot required before reuse or unload`).
The 450 mV rail change was reverted and is not in this commit; the park keeps the boot
rail (`693.75 mV`) and `enter_deep_idle` refuses any target whose rail differs from the
baseline. Wake latency and the decode/prefill A/B were not re-measured after the deep-idle
change because the host required a reboot after the 450 mV hang; they must be re-verified
after reboot (the wake path and 20 ms poll are unchanged from the measured park build).
Stock's exact P8 idle rail was not measured (stock's NVML exposes no voltage counter on
this board), so whether the remaining gap is rail voltage, uncore clock gating or another
P8 power state remains open.

Candidates for the remaining ~7.8 W gap (all to be checked after reboot; do not lower the
rail below the 693.75 mV boot floor):

- Uncored/video domains: the VBIOS P8 state also bounds HAL domain 4 (810..=1296 MHz) and
  domain 7 (video, 405..=1080 MHz); the park's CLK_0b request carries only GPC2CLK, XBAR2CLK
  and SYS2CLK. Read the live domain clocks while parked (RM `0x20809004` / NAFLL telemetry)
  and compare with the P8 minima; if they stay at P0 values, extend the park.
- P8 performance/power state: our park changes FLLs only and leaves the Boost 3.0 VFE/PERF
  context active. Stock's P8 transition probably also applies the PMU P-state / VFE target
  and engine/partition clock or power gating (GPC/TPC/L2, GR/copy engines) that the runtime
  leaves in P0. REA/capture the full stock GP102 P0<->P8 RPC and register sequence (the
  existing fixture only has CLK_0e and CLK_0d 0b) and replay it in the park.
- Memory controller/PHY: the MCLK restore only replays SEQ3/SEQ4 to 405 MHz; stock P8 may
  also drop GDDR5X/MC low-power state, PHY drive or memory voltage. Compare the full stock
  P8 MCLK/low-power sequence and the per-channel INA3221 power.
- Other board blocks: check GPU fan PWM at idle (hwmon `pwm1=89` at 24 C while the VBIOS
  curve is 0% below 50 C; CoolerControl drives the GPU fan from a custom sensor), test
  without `nvidia_rs_modeset`/`nvidia_rs_drm` (`LOAD_DESKTOP_KMS=0`), and check display/audio
  head state. Also verify whether stock's NVML `power.draw` at idle sums the same INA3221
  channels as the nvdriver PMGR sample (they match under load).
- Wake poll: the 50 Hz telemetry refresh was ruled out, but the 20 ms activity sampling
  still reads BAR0 status registers at 50 Hz; test a longer poll interval (or an
  interrupt/PMU-driven wake) to see whether it keeps an uncore power domain active.

## Follow-up: post-reboot deep-idle verification and idle-power investigation (2026-12-20) `[O]`

After the 2026-12-20 450 mV hang and reboot, the deep-idle build (`nvidia_rs.ko`
srcversion `12184891CF3E90C4FDE165C`) was re-verified end to end and the remaining
~8 W idle gap was investigated with small, measured experiments. Every sample below
is hwmon-only after a quiet wait (no `nvidia-smi` polling, which wakes the parked
runtime for ~5 s); temperatures stayed <= 43 C.

### Functional verification (wake, prefill, re-park)

| Step | Result |
|---|---|
| Idle before | GPC `139 MHz`, MCLK `405 MHz`, rail `693 mV`, `20.05-20.3 W`, `25 C`, note `4c4702c4 00043df0` |
| 600-token decode after >= 10 s idle | TTFT `0.624 s` (engine prompt read `569 ms` for 37 tokens incl. the P8->P0 wake), `600` tokens in `7776 ms` (`77.2 tok/s`, 373/431 drafts accepted), clocks `2100 MHz` / `5508 MHz`, power peak `275.9 W`, temp max `36 C`, note `4c4702c3 00001800` (6 ms sample gap -> `4c4702c1 00401a28`, wake target) |
| Fresh 32K prefill | `902.0 tok/s` (`32459` tokens in `35987 ms`), clocks `2025-2100 MHz` / `5508 MHz`, power max `416.0 W`, temp max `40 C` |
| Re-park | ~4-5 s after the request: `139 MHz` / `405 MHz` / `693 mV` / `19.7-20.2 W`, temp back to `26-27 C`, notes `4c4702c4 00043df0` + `4c4702c0 00401a28` |

No Xid, oops or quarantine. The wake path and the 20 ms poll were unchanged from the
measured park build.

### Clean unload from the deep idle state and persistent reinstall

`strata` stopped -> owner release restored the boot baseline (`607 MHz` / `405 MHz` /
`693 mV` / `24.7 W`); `coolercontrold` stopped (no `/dev/nvidia*` holders left); unbind
of `0000:01:00.0` rc 0 and `rmmod` of `nvidia_rs_drm`, `nvidia_rs_modeset`,
`nvidia_rs_uvm_bridge`, `nvidia_rs_modeset_bridge`, `nvidia_rs` rc 0. The teardown
logged only the expected firmware-normalised request-word tolerance notes
`4c4702b0..02b3` (indices 9, 11, 13, 15, 17: readback `10200305` vs pre-PMU snapshot
`3020030c`, `02b3 = 1`, coefficient unchanged) and no teardown, quarantine or
retirement error. `modprobe` of the five modules with the normal options restored the
same srcversion; services restarted; a short request woke to `2100/5508 MHz` and
re-parked to `139/405 MHz`, `20.05 W` within 10 s.

### Idle-power experiments (target: stock's `11.87-12.40 W` at the same clocks)

| Experiment | Measurement | Conclusion |
|---|---|---|
| Baseline deep park | `20.05-20.3 W` (hwmon `power1_average`, 0.24 W quantisation) | reference |
| GPU fan PWM | `pwm1 = 89` (35%) at 25 C with the VBIOS curve; `coolercontrold` cannot write it (hwmon `pwm1` is read-only and the daemon logs `Skipping the saved setting for a channel the device no longer offers: NVIDIA GeForce GTX 1080 Ti | fan1`), so CoolerControl is not setting it. A custom PMU curve (`gp10x_fan_curve=25:10,85:80`) and a reloaded VBIOS curve both drove `pwm1 = 255` (100%) at 25 C, unchanged at 43 C die; the fan tach registers (`0x00e720`/`0x00e728`) read 0. `pwm1 35%` vs `100%` power: `20.05` vs `20.29 W` (+0.24 W) | The GPU fan is not the ~8 W gap on this watercooled card (delta <= 0.24 W). Stock's NVML reported `Fan Speed 0%` at idle; the VBIOS curve as evaluated by the PMU fan policy gives 35% on a boot load and 100% after reloads. Not power-relevant here; noted for the owner as a stock-parity fan behaviour difference |
| `nvidia_rs_drm` + `nvidia_rs_modeset` + bridge | `rmmod` while parked: `20.29 -> 20.29/20.05 W`; DRM state has no active CRTC (`crtc=(null)`, `fb=0`) | display/modeset costs nothing at idle |
| 20 ms activity poll | a temporary `idle_park_poll_ms` knob (20 / 100 / 500 / 0 paused / 1000 ms) measured `20.048-20.05 W` at every value, paused included | the 50 Hz BAR0 status poll does not keep the uncore awake. The knob was reverted and is not kept |
| Clock domains in P8 | one-shot park notes `4c4702c6..02cb`: GPC NAFLL `302000bd` (ndiv 11 = 139 MHz), XBAR `102002b5` (ndiv 43 = 544 MHz 1x = 1088 MHz 2x), SYS `102002b5`, NVD (`0x136658`) = `badf5040` (PRI error, unreadable). VBIOS P8 bounds: domain 4 `810..1296 MHz`, domain 7 `405..1080 MHz` | stock's P8 CLK_0b request fixture carries only GPC/XBAR/SYS, so adding domains 4/7 would not be a stock-parity step; their live clocks are not readable at `0x136658` (nvidia-smi's `1162 MHz` video clock is the `GpuFacts` compile-time default, not a live sample) |
| Power-sample basis | both drivers sum the 3 active INA3221 channels of the VBIOS ICCSENSE config (mask `0x07`); they agree under load; stock's P8 idle was measured `11.87-12.40 W` at `139 MHz`/`405 MHz`/`25 C` (2026-12-19 stock run, `nvidia-smi` P8) | the ~8 W gap is real, not a shunt-basis difference |

### Remaining gap and what it needs

The remaining ~8 W (20 W vs stock's 12 W at the same GPC/MCLK clocks and rail) is not the
fan, display/modeset, the activity poll or the power-sample basis. The parked state
still differs from stock's real P8 idle in the PMU P-state/VFE target and the
engine/partition/memory power state stock applies when the GPU idles at P8; the
existing GP102 mmiotrace only forced the memory clock (`nvidia-smi -lmc`), not a full
idle P8 transition, and stock's P8 logic rail is not exposed by NVML (the 450 mV rail
experiment that hung the card is forbidden without REA evidence). Closing the gap needs:

1. REA of the original 580.178.04 GP102 P0<->P8 transition in `nv-kernel.o_binary`:
   the PERF (`0x13`) P-state/VFE RPC, the CLK (`0x0d`) transition packet beyond the
   three FLL domains, and any engine/partition power-gating or memory low-power
   register writes the stock driver issues on a real idle P8 entry.
2. Or an owner-approved mmiotrace capture of a full idle P8 transition (resident CUDA
   context, no `-lmc` forcing) to record the exact stock RPCs and register writes.
3. A way to read the stock P8 logic-rail voltage and the video/HAL domain clocks
   (`0x136658` is a PRI-error word on this board) before any voltage or extra-domain
   change could be attempted.

## Follow-up: GP102 clock-gating tables and PCIe Gen1 idle park (2026-12-20) `[A]`/`[O]`

The stock 580.178.04 GP102 GPU object applies its clock-gating tables in the per-engine
`PreInitLocked` routines that the signed runtime replaces with its own GR start, so the
parked GP102 ran with every BLCG/SLCG register at its reset value. Two static-REA pieces
close that and one more stock P8 behaviour:

- **GP102 clock-gating tables `[A]`.** Chip HAL `0x1e` (`_nv005980rm` / `_nv005982rm`,
  executed in a Unicorn harness) binds the GP102 GPU-object slots: `+740 = _nv030421rm`
  (`_nv030556rm` with the 18 BLCG descriptors at `.data` offset `0x45400`), `+748 =
  _nv030726rm` (`_nv030732rm` with the 21 SLCG descriptors at `.data` offset `0x46000`),
  `+750 = _nv030518rm` (the 18 `(table, engine descriptor)` pairs at `.rodata` offset
  `0x4ce0e60`; GV100's list is at `0x4ce0f00`) and `+5c8 = _nv030977rm` (the SLCG writer;
  the BLCG writer is `_nv030976rm`). The GP102 table values differ from GV100's in every
  Graphics table (`0x400000`..`0x400003`: e.g. `0x4041f0 = 0xc646`, the `0x419fd0..`
  rows) and carry engines GV100 does not list (`0x1c8000`, `0x1cc000`, `0x120000`,
  `0x20000`); the GV100 tables in `clock_gating_tables.rs` were being written on GP102.
  `tools/check_gpu_clock_gating_gp102_tables.py` reads the three descriptor arrays from
  the hash-pinned `580.178.04` object and checks every number in
  `src/nvidia/src/gpu/clock_gating_gp102_tables.rs` against them (`--write-tables`
  regenerates the file; `NV_RS_580_BINARY` selects the stock object when it is not at the
  default analysis path).
- **Loader `[A]`.** `clock_gating::Tables` now carries one chip's BLCG, SLCG and
  engine-descriptor arrays (`GV100_TABLES` unchanged, `GP102_TABLES` from the new file),
  with `*_in` entry points for the existing loaders. `gp102_clock_gating` runs the four
  Graphics tables and `0x13b000` exactly as `_nv033505rm` does, then loads every other
  GP102 BLCG and SLCG table except the two whose Falcons are already running (`0x10a000`
  PMU, `0x87000` SEC2), which stock loads before those Falcons start. The signed runtime
  calls it from `start_graphics` after `PMC_ENABLE = 0xffffffff` and before the channel
  stage; bring-up note `0x4c47_02d0` logs the executed status and `02d1`/`02d2` the
  readback of the Graphics BLCG register `0x4041f0` and the FB BLCG register `0x100d10`.
- **PCIe Gen1 park `[A]`/`[O]`.** Stock's P8 transition `_nv043038rm(a0, Lpwr, pstate, 2)`
  steps the OBJBIF link down to Gen1 through `_nv017496rm`/`_nv043048rm`/`_nv014039rm`.
  With `idle_pcie_gen=1`, `ClockHardware::park_pcie_gen` now does the same when the GP102
  park is entered and `restore_pcie_gen` restores the saved speed on wake, owner release
  and teardown (up to 3 attempts); notes `0x4c47_02cc` (park: `(before << 8) | after`) and
  `02cd` (restore: `(saved << 8) | after`) record it. The config-mirror retrain alone left
  the GP102 link at 8.0 GT/s; `step_idle_pcie_speed` now falls back to the PEX
  link-training command (`force_link_speed_with_pex`, the same path as the active-link
  override) when the retrain does not move the link.

Hardware evidence on the card with `strata` resident (`[O]`, hwmon only after 25 s quiet,
no `nvidia-smi` polling, temps 23-25 C, `idle_pcie_gen=1`):

| State | Core / MCLK | Rail | PCIe link | Board power | Notes |
|---|---:|---:|---|---:|---|
| Deep park before this change | 139 / 405 MHz | 693 mV | 8.0 GT/s | 19.3-19.6 W | reference |
| + PCIe Gen1 park | 139 / 405 MHz | 693 mV | 2.5 GT/s | 18.6-18.8 W | `02cc 00000301`, wake `02cd 00000303` |
| + GP102 clock gating | 139 / 405 MHz | 693 mV | 2.5 GT/s | 17.54-17.64 W | `02d0 0`, `02d1 4046`, `02d2 4042` |

The clock-gating build loaded and re-parked repeatedly (the reload logs show park `02cc
00000301` -> wake `02cd 00000303` -> re-park cycles), with no Xid, oops or quarantine.
The remaining ~5.6 W gap to stock's ~11.5-12.3 W is still the PMU P-state/VFE target,
the CLK `0x0d` packet fields beyond GPC/XBAR/SYS, memory low-power state and the P8 rail
(`V_rel(T)`); the next section's REA items remain open.

## Follow-up: stock P8 live capture and the V/F rail floor (2026-12-20) `[A]`/`[O]`

The remaining idle gap was investigated with static REA on stock 580.178.04 and a live
capture of stock 580.95.05 in the disposable VFIO guest (same GTX 1080 Ti, VBIOS
86.02.39.00.9E, 24-25 C):

| Stock `580.95.05` P8 idle (`hold_ctx` resident) | Value |
|---|---:|
| P-state / clocks | `P8`, `139 MHz` SM / `405 MHz` MCLK / `544 MHz` reported video (`SYS2CLK/2` in NVML's public-domain map) |
| PCIe link | `2.5 GT/s` (Gen1) |
| Board power (`nvidia-smi`, INA3221) | `10.57-11.10 W` |
| Logic rail (PTHERM VID period `0xa0`, duty `0x38`; VBIOS base `300 mV`, `6.25 mV`/step) | `650.0 mV` |
| Clock-gating readbacks `0x4041f0` / `0x100d10` / `0x407000` / `0x405bf0` | `0x4046` / `0x4042` / `0x4042` / `0x4044` (same as the nvdriver readback `02d1`/`02d2` and clock-gating load) |

Static REA of the stock P8 transition (`_nv050280rm` action list, `_nv043038rm`
OBJBIF/Lpwr, `_nv060790rm`/`_nv060793rm` VFE/voltage step, `_nv015018rm`/`_nv015019rm`
PERF `0x13` VFE target RPC, and the `_nv042751rm`/`_nv042845rm`/`_nv042912rm` LPWR
power-gating controllers) shows the stock P8 path combines the CLK `0x0b` transition
with a PERF/VFE target update and a display-clock/engine power state that our signed
runtime does not drive. The board's evaluated V/F points at runtime (PMU class-05
status, logged by the temporary diagnostic notes `4c4702d6`..`02e1`) are:

| Domain / clock | V/F point voltage |
|---|---:|
| GPC2CLK 278 MHz (139 MHz SM) | `450.0 mV` |
| GPC2CLK 1215 MHz (607 MHz SM) | `593.75 mV` |
| MCLK 405 MHz / 810 MHz | `568.75 mV` |
| Video 405 / 540 / 648 / 810 / 945 / 1080 / 1325 MHz | `562.5 / 568.75 / 575.0 / 637.5 / 662.5 / 693.75 / 787.5 mV` |

The boot/P8 baseline rail (`693.75 mV`) is exactly the video 1080 MHz V/F point, and
the stock P8 rail (`650.0 mV`) is below it: stock's P8 transition therefore also lowers
the display/video domain (or drives the PERF/VFE target) rather than only GPC/XBAR/SYS.
Attempting to add video/HAL domains to the CLK `0x0b` request was rejected by the PMU
with an unknown status (`0xffff`), and the earlier GPC-only 450 mV attempt hung the card
because it was below the memory/video V/F floor.

What was implemented here is the safe V/F guard only: `p8_min_operating_point` now takes
the evaluated PMU V/F status and computes the P8-minimum rail as the maximum V/F point
voltage of the parked master domains (GPC at the P8-min clock, MCLK 405 MHz, video
1080 MHz), refusing a rail above the boot baseline or below the computed maximum. On
this card the computed rail is `693.75 mV` (video 1080 MHz binds), so the park keeps the
boot rail; `enter_deep_idle` carries clocks and rail in one descending CLK_0b request,
verifies the VID/logic voltage when the rail changes, falls back to the verified
baseline in ascending order on failure, and the deep-idle restore path uses the
ascending baseline request and explicit rail verification. New notes: `02d3`/`02d4`
selected deep target/minimum rail (µV), `02d5` first deep park rail (µV). Unit test
`p8_minimum_rail_is_the_max_vf_voltage_of_the_parked_domains` covers the 650 mV
selection, the above-baseline refusal, missing V/F status and the already-at-minimum
case.

`[O]` VM validation (clean build, `hold_ctx` resident): deep park `139 / 405 MHz`,
`693 mV`, `17.89 W`, `2.5 GT/s`; notes `02d5 000a95f6`, `02c4 00043df0`, `02cc 00000301`;
release `607 / 405 MHz`, `693 mV`, `19.67 W`, `8.0 GT/s`, note `02cd 00000303`; clean
`nvdriver-down` rc 0, no Xid/oops. Host restored after `vm_stop.sh`: deep idle
`139 / 405 MHz`, `693 mV`, `17.79-18.13 W`, boost `2100 / 5508 MHz` Gen3 `375 W`.
`idle_pcie_gen=1` is now persisted in `/etc/modprobe.d/nvdriver.conf` and the
`gpu-overclock.sh` ensure-list so the `~17.6 W` park survives reloads.

Remaining gap `[A]`: the ~5.6 W between our `~17.6 W` and stock's `~10.8-12.4 W` is the
stock P8 display-clock/PERF-VFE target and LPWR engine power-gating state, not the
clock-gating tables (which match stock's readbacks), PCIe (Gen1 matched), the fan,
display/modeset or the activity poll. Closing it needs the full stock P8 PERF `0x13`
VFE target request and the display-clock (`domain 7`) P8 transition decoded and replayed
under the same guarded fallback.

## Follow-up: no-owner deep idle and stock P8 video/PERF/LPWR REA (2026-12-21) `[A]`/`[O]`

The GP102 idle park now also applies when no CUDA boost owner is held. Stock idles the
card at P8 with or without an open CUDA context; before this change the runtime returned
to the 607 MHz P8 baseline (~19.9 W) after libcuda released its boost owner. Changes:

- `service_idle_park` runs the activity sampler and governor regardless of owner;
  `park_for_idle` parks from the baseline without a saved boosted point; `wake_from_idle`
  restores the baseline for a no-owner park and `raise` raises to the rated point when a
  boost demand arrives after that wake; `update_demand(None)` no longer resets the idle
  park when no boost demand was applied.
- Activity decode now uses `PMC_ENABLE` bit 12, `NV_PGRAPH_CUR_CTX` bit 31 and the
  graphics/engine busy bits (`thermal_power::gr_fallback_busy` semantics). On GP102 with
  no resident context `NV_PGRAPH_CUR_CTX`/`NV_PGRAPH_STATUS` read PRI-error words
  (`0xbadf5546`/`0xbadf1201`) and `PMC_ENABLE` has bit 12 clear; the old `GR_STATUS != 0`
  decode treated that as busy forever. The RM activity epoch is no longer consulted: an
  idle GPU still services telemetry polls (`RM_CONTROL 0x20808530`), which must not keep
  it out of the park.

`[O]` Host (GTX 1080 Ti VBIOS 86.02.39.00.9E, `idle_pcie_gen=1`, strata resident, hwmon
only, 24-25 C): held-context deep park `139 / 405 MHz`, `693 mV`, `17.79-18.03 W`,
Gen1; after owner release the runtime re-parks at `139 / 405 MHz`, `693 mV`,
`17.79-18.13 W` (note `02c4 00043df0` with `02c0 00128a18`); a short strata request
woke it (`02c3 1`, `02c1 00128a18` then boost) and it re-parked; no Xid/oops. VM
(disposable VFIO guest): owner-held park `139 / 405 MHz`, `693 mV`, `17.89 W`, wake to
`2100 / 5508 MHz`, `1050 mV` (`02c1 00401a28`), re-park, clean teardown.

Stock P8 video/PERF/LPWR REA `[A]`: the 650 mV rail cannot be reached by the CLK_0b rail
record alone. A temporary 650 mV floor in `p8_min_rail` was accepted by the PMU (the
FLLs reached 139/405 MHz), but the VID readback stayed at the 693.75 mV boot rail and
`verify_voltage` timed out (`02c5 00000065`), falling back to the baseline; the change was
reverted (no hang). The video 1080 MHz V/F point therefore clamps the rail until the
display/video domain or the PERF/VFE target is lowered. Stock 580.178.04 uses the CLK
`0x0d` `0x0b` client request built in `_nv020896rm` (client+0x74 mask, +0x50 frequency,
+0x5b flags) and rejects extra video/HAL entries (masks `0x40`/`0x10000`) with an
unknown status; its P8 path also carries PERF `0x13` client state (`_nv050769rm`, fn
`0x0f`), PERF/PMGR fn `0x0a` notifications (`_nv015018rm`/`_nv015019rm`), PMGR fn `0x05`
(`_nv051623rm`, async flags `0x02`, not supported by our transport) and the LPWR engine
power-gating controllers (`_nv042845rm`/`_nv042912rm`, `_nv042751rm`). Implementing those
needs the stock PERF client state object/payload and async PMU requests; the remaining
~6.5-7 W gap to stock's ~11 W is still the video/display domain clock, the PERF/VFE
target and LPWR power gating.
