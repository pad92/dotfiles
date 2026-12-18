import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from jinja2 import Environment, StrictUndefined

TASKS = Path(__file__).parents[1] / "ansible/roles/package_manager/tasks/makepkg.yml"
DROP_IN = "/etc/makepkg.conf.d/zz-dotfiles.conf"

# Excerpts of the packaged configuration that the drop-in builds on.
ARCH = """
CFLAGS="-march=x86-64 -mtune=generic -O2 -pipe -fno-plt"
CXXFLAGS="$CFLAGS -Wp,-D_GLIBCXX_ASSERTIONS"
RUSTFLAGS="-Cforce-frame-pointers=yes"
FFLAGS="-march=x86-64 -mtune=generic -O2 -pipe -fno-plt"
FCFLAGS="$FFLAGS"
OPTIONS=(strip docs !libtool !staticlibs emptydirs zipman purge debug lto)
"""
# CachyOS already builds for the native CPU and leaves Fortran flags unset.
CACHYOS = """
CFLAGS="-march=native -O3 -pipe -fno-plt"
CXXFLAGS="$CFLAGS -Wp,-D_GLIBCXX_ASSERTIONS"
RUSTFLAGS="-C opt-level=3 -C target-cpu=native"
OPTIONS=(strip docs !libtool !staticlibs emptydirs zipman purge !debug lto)
"""
VARIABLES = ("CFLAGS", "CXXFLAGS", "FFLAGS", "FCFLAGS", "RUSTFLAGS")


def drop_in_content():
    tasks = yaml.safe_load(TASKS.read_text(encoding="utf-8"))
    (task,) = [
        task
        for task in tasks
        if task.get("ansible.builtin.copy", {}).get("dest") == DROP_IN
    ]
    # Ansible renders copy content as a Jinja template.
    return (
        Environment(undefined=StrictUndefined)
        .from_string(task["ansible.builtin.copy"]["content"])
        .render()
    )


class MakepkgDropInTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = drop_in_content()

    def effective(self, packaged):
        """Source the packaged excerpt then the drop-in, as makepkg does."""
        with tempfile.TemporaryDirectory() as tmp:
            base, drop_in = Path(tmp, "makepkg.conf"), Path(tmp, "zz-dotfiles.conf")
            base.write_text(packaged, encoding="utf-8")
            drop_in.write_text(self.content, encoding="utf-8")
            script = 'source "$1"; source "$2"; ' + "; ".join(
                f'printf "%s\\0" "${var}"' for var in VARIABLES
            )
            output = subprocess.run(
                ["bash", "-euc", script, "bash", str(base), str(drop_in)],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
        # NUL-separated: a value may span several lines.
        return dict(zip(VARIABLES, output.split("\0")))

    def test_arch_flags_are_retuned_for_the_native_cpu(self):
        flags = self.effective(ARCH)

        for var in ("CFLAGS", "CXXFLAGS", "FFLAGS", "FCFLAGS"):
            words = flags[var].split()
            self.assertEqual(words[-2:], ["-march=native", "-mtune=native"], var)
            self.assertIn("-O2", words, var)
        self.assertIn("-Wp,-D_GLIBCXX_ASSERTIONS", flags["CXXFLAGS"].split())
        self.assertTrue(flags["RUSTFLAGS"].endswith(" -C target-cpu=native"))

    def test_unset_fortran_flags_still_get_optimised(self):
        flags = self.effective(CACHYOS)

        for var in ("FFLAGS", "FCFLAGS"):
            self.assertIn("-O2", flags[var].split(), var)
            self.assertIn("-march=native", flags[var].split(), var)

    def test_native_flags_already_set_are_not_repeated(self):
        flags = self.effective(CACHYOS)

        for var in ("CFLAGS", "CXXFLAGS", "FFLAGS", "FCFLAGS"):
            words = flags[var].split()
            self.assertEqual(words.count("-march=native"), 1, var)
            self.assertEqual(words.count("-mtune=native"), 1, var)
        self.assertEqual(flags["RUSTFLAGS"].count("target-cpu=native"), 1)

    def test_drop_in_is_idempotent_when_sourced_twice(self):
        once = self.effective(CACHYOS)
        twice = self.effective(CACHYOS + "\n" + self.content)

        self.assertEqual(once, twice)

    def test_helper_variables_do_not_leak_into_makepkg(self):
        self.assertNotIn("_var=", self.content)
        self.assertIn("unset _var _opt _last", self.content)

    def test_native_flags_overridden_later_are_appended_again(self):
        # A later -march/-mtune/target-cpu wins, so an earlier native one
        # does not count as already set.
        flags = self.effective(
            CACHYOS
            + 'CFLAGS+=" -march=x86-64-v3 -mtune=generic"\n'
            + 'RUSTFLAGS+=" -Ctarget-cpu=x86-64-v3"\n'
        )

        words = flags["CFLAGS"].split()
        self.assertEqual(words[-2:], ["-march=native", "-mtune=native"])
        self.assertTrue(flags["RUSTFLAGS"].endswith(" -C target-cpu=native"))

    def test_options_after_a_tab_or_newline_are_detected(self):
        # A multi-line value continues on a tab-indented line: the later
        # -march there is the one the compiler keeps.
        flags = self.effective(
            CACHYOS
            + 'CFLAGS+="\n\t-march=x86-64-v3"\n'
            + 'RUSTFLAGS+="\n\t-C target-cpu=native"\n'
        )

        words = flags["CFLAGS"].split()
        self.assertEqual(words[-2:], ["-march=native", "-mtune=native"])
        self.assertEqual(flags["RUSTFLAGS"].count("target-cpu=native"), 2)


if __name__ == "__main__":
    unittest.main()
