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
  idle P8 transition; power cost only, not a throughput difference).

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
