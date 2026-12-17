"""reload_stage1.sh for a 620 release reloads Stage 2 when that stack is loaded (nvidia_rs on the release's GSP-RM,
nvidia_rs_modeset, nvidia_rs_drm; no stock module) with udev's exec queue stopped and timed rmmods. Run in a
bubblewrap sandbox in which every command that would change the machine only records itself."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

from desktop_profile_sandbox import profile_registry_binds
from test_uninstall_unbind_order import sandbox_works

ROOT = Path(__file__).resolve().parents[2]
RELEASE = "620.73.04"
BDF = "0000:01:00.0"

# LOADED: the modules lsmod lists. RMMOD_HANG: a module whose rmmod never returns.
HOOKS = r'''
for cmd in insmod modprobe sv systemctl install depmod udevadm chmod ln mknod; do
    eval "$cmd() { echo \"$cmd \$*\" >> /work/ops; }"
done
rmmod() {
    echo "rmmod $*" >> /work/ops
    if [ "$1" = "${RMMOD_HANG:-}" ]; then sleep 30; fi
}
lsmod() { echo "Module Size Used"; for m in ${LOADED}; do echo "$m 1 0"; done; }
mokutil() { echo "SecureBoot disabled"; }
modinfo() {
    case "$*" in
        *"-F nv_rs_profiles"*) echo 615.71.09 620.73.04 620.85.02 621.73.03 ;;
        *"-F version"*) echo 620.73.04 ;;
        *"-F depends"*) echo ;;
        *"-F parm"*) echo ;;
        *) return 1 ;;
    esac
}
'''


@unittest.skipUnless(sandbox_works(), "requires bubblewrap and a usable namespace")
class Reload620Tests(unittest.TestCase):
    def reload(self, loaded, rmmod_hang=""):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "tools").mkdir()
            for script in ("reload_stage1.sh", "desktop_release.sh"):
                shutil.copyfile(ROOT / "tools" / script, work / "tools" / script)
            (work / "tools/sign_modules.sh").write_text("exit 0\n")
            for ko in ("nvidia_rs", "nvidia_rs_modeset", "nvidia_rs_drm"):
                (work / "kernel-open").mkdir(exist_ok=True)
                (work / "kernel-open" / f"{ko}.ko").write_text(ko)
            (work / "boot/grub").mkdir(parents=True)
            (work / "boot/grub/grub.cfg").write_text(
                "menuentry Ubuntu {}\nmenuentry 'Ubuntu — nvidia_rs Desktop (Stage 2)' {\n"
                "\tlinux\t/vmlinuz root=UUID=r ro quiet nv_rs_desktop=stage2\n}\n")
            (work / "lockdown").write_text("[none] integrity confidentiality\n")
            (work / "hooks.sh").write_text(HOOKS)
            # the GPU is bound to nvidia_rs, so the reload unbinds it and binds it again
            (work / "sys/bus/pci/drivers/nvidia_rs" / BDF).mkdir(parents=True)
            result = subprocess.run(
                [shutil.which("bwrap"), "--unshare-all", "--uid", "0", "--gid", "0",
                 "--die-with-parent", "--cap-drop", "ALL",
                 "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                 "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                 "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--tmpfs", "/run",
                 "--ro-bind-try", "/etc/alternatives", "/etc/alternatives",
                 "--tmpfs", "/usr/local/sbin",
                 "--dir", "/run/systemd/system",
                 "--bind", tmp, "/work", *profile_registry_binds(), "--bind", str(work / "boot"), "/boot",
                 "--bind", str(work / "sys/bus"), "/sys/bus",
                 "--ro-bind", str(work / "lockdown"), "/sys/kernel/security/lockdown",
                 "--clearenv", "--setenv", "PATH", "/usr/bin:/bin",
                 "--setenv", "NV_RS_DRIVER_VERSION", RELEASE,
                 "--setenv", "NV_RS_ALLOW_UNSIGNED", "1",
                 "--setenv", "NV_RS_ALLOW_MISSING_FW", "1",
                 "--setenv", "NV_RS_RMMOD_TIMEOUT", "1",
                 "--setenv", "LOADED", " ".join(loaded),
                 "--setenv", "RMMOD_HANG", rmmod_hang,
                 "--setenv", "BASH_ENV", "/work/hooks.sh",
                 "/bin/bash", "/work/tools/reload_stage1.sh"],
                capture_output=True, text=True, timeout=60,
            )
            ops = (work / "ops").read_text().splitlines() if (work / "ops").exists() else []
            return result, ops

    def test_stage2_reload_sequence(self):
        result, ops = self.reload(["nvidia_rs_drm", "nvidia_rs_modeset", "nvidia_rs"])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stop = ops.index("udevadm control --stop-exec-queue")
        start = ops.index("udevadm control --start-exec-queue")
        rmmods = [op for op in ops if op.startswith("rmmod ")]
        self.assertEqual(rmmods, ["rmmod nvidia_rs_drm", "rmmod nvidia_rs_modeset"])
        self.assertTrue(all(stop < ops.index(op) < start for op in rmmods))
        insmods = [op for op in ops if op.startswith("insmod ")]
        self.assertEqual(len(insmods), 3, ops)
        self.assertRegex(insmods[0], r"/nvidia_rs\.ko compat_chardev_major=1 uvm_sysfs_compat=1 "
                                     rf"pci_target={BDF} runtime_engines=1 gsp_abi=580 "
                                     rf"ga10x_gsp_rm={RELEASE} driver_version={RELEASE}$")
        self.assertRegex(insmods[1], r"/nvidia_rs_modeset\.ko$")
        self.assertRegex(insmods[2], r"/nvidia_rs_drm\.ko modeset=1 fbdev=1 compat_drm_name=1$")
        self.assertTrue(all(stop < ops.index(op) < start for op in insmods))
        installed = [op.split()[-1] for op in ops if op.startswith("install -m 0644 ")]
        self.assertEqual(sorted(Path(p).name for p in installed),
                         ["nvidia_rs.ko", "nvidia_rs_drm.ko", "nvidia_rs_modeset.ko"])
        self.assertFalse(any("bridge" in op or "nvidia-modeset" in op for op in ops), ops)

    def test_a_loaded_stock_driver_is_refused_before_anything_changes(self):
        for stock in ("nvidia", "nvidia_modeset"):
            with self.subTest(stock=stock):
                result, ops = self.reload([stock, "nvidia_rs_modeset", "nvidia_rs"])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f"{stock} is loaded", result.stderr)
                self.assertEqual(ops, [], ops)

    def test_a_hanging_rmmod_stops_without_a_rollback(self):
        result, ops = self.reload(["nvidia_rs_drm", "nvidia_rs_modeset", "nvidia_rs"], rmmod_hang="nvidia_rs_modeset")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("rmmod nvidia_rs_modeset did not complete", result.stderr)
        self.assertFalse(any(op.startswith("insmod ") for op in ops), ops)
        # the EXIT trap starts udev's queue again
        self.assertEqual(ops[-1], "udevadm control --start-exec-queue", ops)


if __name__ == "__main__":
    unittest.main()
