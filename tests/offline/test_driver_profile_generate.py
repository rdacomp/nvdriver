#!/usr/bin/env python3
"""Offline tests of `tools/driver_profile.py generate`: which rendered tables alias an older release's."""
import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import driver_profile as profile  # noqa: E402

BODY = "pub static KEYS: &[u32] = &[\n    1,\n    2,\n];\n"


def rendered(version, body=BODY):
    return profile.GENERATED.format(version) + "\n//! digest of the release's RM object\n\n" + body


def aliases(files):
    with contextlib.redirect_stdout(io.StringIO()):
        return profile.alias_equal_tables(files)


class AliasTests(unittest.TestCase):
    def test_equal_tables_alias_the_oldest_owner(self):
        out = aliases([("1.0", "keys", rendered("1.0")), ("2.0", "keys", rendered("2.0")),
                       ("3.0", "keys", rendered("3.0"))])
        self.assertEqual(out[("1.0", "keys")], rendered("1.0"))
        for v in ("2.0", "3.0"):  # both resolve to the original owner, not to each other
            self.assertIn("pub use crate::profile::v1_0::keys::{KEYS};", out[(v, "keys")])

    def test_one_row_difference_is_not_aliased(self):
        near = BODY.replace("    2,\n", "    3,\n")
        out = aliases([("1.0", "keys", rendered("1.0")), ("2.0", "keys", rendered("2.0", near))])
        self.assertEqual(out[("2.0", "keys")], rendered("2.0", near))

    def test_equal_text_of_another_kind_is_not_aliased(self):
        out = aliases([("1.0", "keys", rendered("1.0")), ("2.0", "tables", rendered("2.0"))])
        self.assertEqual(out[("2.0", "tables")], rendered("2.0"))


if __name__ == "__main__":
    unittest.main()
