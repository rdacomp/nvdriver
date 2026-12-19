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
- `nvidia-smi` `power.draw` under nvdriver clamps at 300 W; hwmon `power1_average` is the
  live PMGR sample and is the number used above.
- `gddr5x_timing_profile=1` was not enabled for these runs. Applying it changed `t0`/`t1`
  and the next request failed; it remains opt-in and off.
