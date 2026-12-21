"""Run install.sh's prepare/unbind rollback in a private namespace.

Only shell ordering is tested. The fake sysfs operations do not show that a
GPU can be unbound or that a runtime worker restarts.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from test_uninstall_unbind_order import sandbox_works

ROOT = Path(__file__).resolve().parents[2]
HOOKS = r'''
make() { :; }
mokutil() { return 1; }
mountpoint() { return 1; }
replace_gpu_binding() {
  local driver=/sys/bus/pci/drivers/nvidia_rs bdf=$1
  rm -rf "$driver/$bdf"
  mkdir -p "$driver/$bdf"
}
rebind_gpu() {
  local driver=/sys/bus/pci/drivers/nvidia_rs bdf=0000:01:00.0
  replace_gpu_binding "$bdf"
  touch "$driver/$bdf/prepare_remove"
}
# install.sh reads the nvidia-persistenced state before touching a device.
# The fixture reports it inactive, or active until install.sh stops it when
# PERSISTENCED_ACTIVE=1, so the prepare path is reached either way.
systemctl() {
  case "$1" in
    show)
      if [ "${REBIND_AFTER_SNAPSHOT:-}" = 1 ] && [ ! -e /work/rebound ]; then
        rebind_gpu
        touch /work/rebound
      fi
      if [ "${PERSISTENCED_ACTIVE:-}" = 1 ] && [ ! -e /work/persistenced-stopped ]; then
        echo active
      else
        echo inactive
      fi ;;
    *) return 1 ;;
  esac
}
modinfo() { echo fixture; }
lsmod() { cat /work/modules; }
journalctl() {
  if [ -n "${REBOOT_REQUIRED_BDF:-}" ]; then
    printf 'nvidia_rs %s: nvidia_rs: GP107 retirement failed, reboot required before reuse or unload\n' \
      "$REBOOT_REQUIRED_BDF"
  fi
}
dmesg() { return 0; }
# install.sh saves each GPU's minor through tools/nvdriver_gpu_minor.py run
# under timeout, which execs sudo directly. The fixture reports minor 0 unless
# /work/minors/<bdf> sets one.
timeout() {
  case "$*" in
    *"/tools/nvdriver_gpu_minor.py "*)
      if [ "${REBIND_DURING_SNAPSHOT:-}" = 1 ]; then rebind_gpu; fi
      local bdf=${*: -1}
      if [ -f "/work/minors/$bdf" ]; then cat "/work/minors/$bdf"; else echo 0; fi ;;
    *) printf 'unexpected:timeout %s\n' "$*" >> /work/events; return 98 ;;
  esac
}
sudo() {
  case "$1" in
    systemctl) printf 'systemctl:%s\n' "${*:2}" >> /work/events; return 0 ;;
    mkdir|rm)
      # install.sh's policy lock (master), redirected into the sandbox.
      case "$*" in
        "mkdir -p -- /work"|"mkdir -- /work/policy.lock"|"rm -rf -- /work/policy.lock") command "$@"; return ;;
      esac
      printf 'unexpected:%s\n' "$*" >> /work/events; return 98 ;;
    timeout)
      if [ "$*" = "timeout -k 5 30 systemctl stop nvidia-persistenced" ]; then
        touch /work/persistenced-stopped
        return 0
      fi
      printf 'unexpected:%s\n' "$*" >> /work/events; return 98 ;;
    umount)
      printf 'umount:%s\n' "${@: -1}" >> /work/events
      if [ "${REBIND_ON_ALIAS_UNMOUNT:-}" = 1 ] && [ ! -e /work/rebound ]; then
        rebind_gpu
        touch /work/rebound
      fi
      return 0 ;;
    bash)
      # The alias snapshot: no /dev/nvidia aliases are bound unless ALIASES=1.
      if [ "$#" = 3 ] && [ "$2 $3" = "tools/bind_dev_nodes.sh --list-bound" ]; then
        if [ "${ALIASES:-}" = 1 ]; then printf 'nvidia0\n'; fi
        return 0
      fi
      case "$2 $3" in
        "tools/bind_dev_nodes.sh --list-bound"|"tools/bind_dev_nodes.sh --check-bind") return 0 ;;
        "tools/bind_dev_nodes.sh --bind")
          printf 'alias-bind:%s\n' "$*" >> /work/events; return 0 ;;
      esac
      printf 'unexpected:%s\n' "$*" >> /work/events; return 98 ;;
    tee)
      local data
      IFS= read -r data || true
      case "$2" in
        */prepare_remove)
          local bdf=${2#/sys/bus/pci/drivers/nvidia_rs/}
          bdf=${bdf%/prepare_remove}
          printf 'prepare:%s\n' "$bdf" >> /work/events
          if [ "${REPLACE_LEGACY_ON_PREPARE:-}" = "$bdf" ] && [ ! -e /work/legacy-replaced ]; then
            replace_gpu_binding 0000:01:00.0
            printf '2\n' > /work/minors/0000:01:00.0
            touch /work/legacy-replaced
          fi
          if [ "${FAIL_PREPARE:-}" = 1 ] || [ "${FAIL_PREPARE:-}" = "$bdf" ]; then
            return 1
          fi
          ;;
        */unbind)
          printf 'unbind:%s\n' "$data" >> /work/events
          if [ "${FAIL_UNBIND_ONCE:-}" = "$data" ]; then
            local seen
            seen=$(grep -c "^unbind:$data$" /work/events)
            if [ "$seen" -eq 1 ]; then
              return 1
            fi
          fi
          if [ "${STICKY_BIND:-}" != 1 ]; then
            rm -rf "/sys/bus/pci/drivers/nvidia_rs/$data"
          fi
          ;;
        */bind)
          printf 'bind:%s\n' "$data" >> /work/events
          mkdir -p "/sys/bus/pci/drivers/nvidia_rs/$data"
          ;;
        *) printf 'unexpected:%s\n' "$*" >> /work/events; return 98 ;;
      esac
      ;;
    rmmod)
      printf 'rmmod:%s\n' "$2" >> /work/events
      if [ "${KEEP_LOADED:-}" = "$2" ]; then
        return 0
      fi
      grep -v "^$2 " /work/modules > /work/modules.next || true
      mv /work/modules.next /work/modules
      ;;
    install) printf 'install:%s\n' "$*" >> /work/events; return 1 ;;
    *) printf 'unexpected:%s\n' "$*" >> /work/events; return 98 ;;
  esac
}
'''


@unittest.skipUnless(sandbox_works(), 'requires bubblewrap and unprivileged user namespaces')
class InstallPrepareRollback(unittest.TestCase):
    def exercise(self, devices=('0000:01:00.0',), legacy=(), minors=None,
                 keep_loaded='', fail_prepare='', fail_unbind_once='',
                 reboot_bdf='', sticky_bind='0', persistenced_active='0',
                 aliases='0', rebind_during_snapshot='0',
                 rebind_after_snapshot='0', rebind_on_alias_unmount='0',
                 replace_legacy_on_prepare=''):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            driver = work / 'sys/bus/pci/drivers/nvidia_rs'
            (work / 'minors').mkdir()
            for bdf, minor in (minors or {}).items():
                (work / 'minors' / bdf).write_text(f'{minor}\n')
            for bdf in devices:
                (driver / bdf).mkdir(parents=True)
                if bdf not in legacy:
                    (driver / bdf / 'prepare_remove').touch()
            (work / 'modules').write_text('nvidia_rs 4096 1\n')
            (work / 'events').touch()
            (work / 'hooks.sh').write_text(HOOKS)
            shutil.copyfile(ROOT / 'install.sh', work / 'install.sh')
            command = [shutil.which('bwrap'), '--unshare-all', '--die-with-parent',
                       '--cap-drop', 'ALL', '--ro-bind', '/usr', '/usr',
                       '--symlink', 'usr/bin', '/bin', '--symlink', 'usr/sbin', '/sbin',
                       '--symlink', 'usr/lib', '/lib', '--symlink', 'usr/lib64', '/lib64',
                       '--dev', '/dev', '--proc', '/proc', '--tmpfs', '/tmp',
                       '--bind', str(work), '/work', '--bind', str(work / 'sys'), '/sys',
                       '--chdir', '/work', '--clearenv',
                       '--setenv', 'PATH', '/usr/bin:/bin',
                       '--setenv', 'BASH_ENV', '/work/hooks.sh',
                       '--setenv', 'KEEP_LOADED', keep_loaded,
                       '--setenv', 'FAIL_PREPARE', fail_prepare,
                       '--setenv', 'FAIL_UNBIND_ONCE', fail_unbind_once,
                       '--setenv', 'REBOOT_REQUIRED_BDF', reboot_bdf,
                       '--setenv', 'STICKY_BIND', sticky_bind,
                       '--setenv', 'PERSISTENCED_ACTIVE', persistenced_active,
                       '--setenv', 'ALIASES', aliases,
                       '--setenv', 'REBIND_DURING_SNAPSHOT', rebind_during_snapshot,
                       '--setenv', 'REBIND_AFTER_SNAPSHOT', rebind_after_snapshot,
                       '--setenv', 'REBIND_ON_ALIAS_UNMOUNT', rebind_on_alias_unmount,
                       '--setenv', 'REPLACE_LEGACY_ON_PREPARE', replace_legacy_on_prepare,
                       '--setenv', 'BUILD_BRIDGES', '0',
                       '--setenv', 'SKIP_VOLTA_FOREVER', '1',
                       '--setenv', 'EXTRACT_FIRMWARE', '0',
                       '--setenv', 'NVDRIVER_POLICY_LOCK', '/work/policy.lock',
                       '/bin/bash', '/work/install.sh']
            proc = subprocess.run(command, capture_output=True, text=True, timeout=15)
            events = (work / 'events').read_text().splitlines()
            self.assertFalse([e for e in events if e.startswith('unexpected:')],
                             proc.stderr + '\n' + '\n'.join(events))
            self.assertFalse((work / 'policy.lock').exists(), 'install.sh left its policy lock')
            return proc, events


    def test_binding_change_after_snapshot_aborts_before_preparation(self):
        proc, events = self.exercise(rebind_after_snapshot='1')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'ABORT: PCI binding changed since the rollback snapshot for '
            '0000:01:00.0. Retry installation.',
            proc.stderr,
        )
        self.assertFalse([e for e in events if e.startswith(('prepare:', 'unbind:', 'bind:'))])

    def test_binding_change_during_snapshot_aborts_before_teardown(self):
        proc, events = self.exercise(rebind_during_snapshot='1')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'ABORT: PCI binding changed while saving the rollback snapshot for '
            '0000:01:00.0. Retry installation.',
            proc.stderr,
        )
        self.assertFalse([e for e in events if e.startswith(('prepare:', 'unbind:', 'bind:'))])

    def test_binding_change_during_alias_teardown_aborts_before_preparation(self):
        proc, events = self.exercise(aliases='1', rebind_on_alias_unmount='1')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'PCI binding changed since the rollback snapshot for '
            '0000:01:00.0. Retry installation.',
            proc.stderr,
        )
        self.assertIn('umount:/dev/nvidia0', events)
        self.assertTrue(any(e.startswith('alias-bind:') for e in events))
        self.assertFalse([e for e in events if e.startswith(('prepare:', 'unbind:', 'bind:'))])

    def test_legacy_binding_change_before_detach_aborts_and_keeps_replacement(self):
        proc, events = self.exercise(
            devices=('0000:01:00.0', '0000:02:00.0'),
            legacy=('0000:01:00.0',),
            minors={'0000:01:00.0': 1, '0000:02:00.0': 0},
            replace_legacy_on_prepare='0000:02:00.0',
        )
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'ABORT: PCI binding changed since the rollback snapshot for '
            '0000:01:00.0. Retry installation.',
            proc.stderr,
        )
        self.assertIn('prepare:0000:02:00.0', events)
        self.assertIn('unbind:0000:02:00.0', events)
        self.assertNotIn('unbind:0000:01:00.0', events)
        self.assertNotIn('bind:0000:01:00.0', events)

    def test_prepare_failure_says_reboot_when_the_driver_reported_it(self):
        proc, events = self.exercise(fail_prepare='1', reboot_bdf='0000:01:00.0')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'Could not confirm removal preparation for '
            '/sys/bus/pci/drivers/nvidia_rs/0000:01:00.0. '
            'The driver reports that a reboot is required before binding this GPU '
            'again or unloading the module.',
            proc.stderr,
        )
        self.assertNotIn('retry installation', proc.stderr)
        self.assertNotIn('bind:0000:01:00.0', events)

    def test_prepare_failure_says_retry_when_no_reboot_was_reported(self):
        proc, events = self.exercise(fail_prepare='1', reboot_bdf='0000:09:00.0')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'Could not confirm removal preparation for '
            '/sys/bus/pci/drivers/nvidia_rs/0000:01:00.0. '
            'It may be draining; retry installation.',
            proc.stderr,
        )
        self.assertNotIn('reboot is required', proc.stderr)
        # master stops the calibrator before unloading (nvdriver-tune.service)
        self.assertEqual(events, ['systemctl:stop nvdriver-tune.service', 'prepare:0000:01:00.0'])

    def test_reboot_required_tells_how_to_restart_persistenced_after_the_reboot(self):
        proc, events = self.exercise(fail_prepare='1', reboot_bdf='0000:01:00.0',
                                     persistenced_active='1')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            "Leave nvidia-persistenced stopped until the reboot; afterwards run "
            "'sudo systemctl start nvidia-persistenced' if it is not active.",
            proc.stderr,
        )
        self.assertNotIn('successful retry', proc.stderr)
        self.assertNotIn('systemctl:start nvidia-persistenced', events)

    def test_retry_keeps_persistenced_stopped_until_a_successful_retry(self):
        proc, events = self.exercise(fail_prepare='1', reboot_bdf='0000:09:00.0',
                                     persistenced_active='1')
        self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
        self.assertIn(
            'Start nvidia-persistenced and verify it is active after a successful retry.',
            proc.stderr,
        )
        self.assertNotIn('until the reboot', proc.stderr)
        self.assertNotIn('systemctl:start nvidia-persistenced', events)


if __name__ == '__main__':
    unittest.main()
