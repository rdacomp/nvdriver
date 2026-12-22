"""Offline: tools/kms_fps_smoke.sh classifies kmscube timeout, interrupt, pass and fail from a stub binary."""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "kms_fps_smoke.sh"


def run_smoke(stub, frames="2", min_fps="1"):
    with tempfile.TemporaryDirectory() as tmp:
        bindir = Path(tmp) / "bin"
        bindir.mkdir()
        kmscube = bindir / "kmscube"
        kmscube.write_text(stub)
        kmscube.chmod(kmscube.stat().st_mode | stat.S_IEXEC)
        env = os.environ.copy()
        env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
        env["TMPDIR"] = tmp
        return subprocess.run(
            ["sh", str(SCRIPT), "/dev/dri/card0", frames, min_fps, "none"],
            capture_output=True, text=True, timeout=30, env=env)


class KmsFpsSmokeTests(unittest.TestCase):
    def test_a_complete_run_passes(self):
        result = run_smoke("#!/bin/sh\necho 'Rendered 2 frames in 0.010000 sec (200.000000 fps)'\n")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS:", result.stdout)

    def test_user_interrupt_is_a_failed_smoke(self):
        result = run_smoke(
            "#!/bin/sh\necho 'Rendered 1 frames in 0.010000 sec (100.000000 fps)'\n"
            "echo 'user interrupted!'\n")
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("user input", result.stdout)
        self.assertNotIn("PASS:", result.stdout)

    def test_timeout_exits_2(self):
        result = run_smoke("#!/bin/sh\ntrap '' TERM\nsleep 30\n", frames="1", min_fps="1")
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("did not render", result.stdout)


if __name__ == "__main__":
    unittest.main()
