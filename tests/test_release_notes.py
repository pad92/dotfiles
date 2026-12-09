import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts/ci/extract_release_notes.sh"
CHANGELOG = """# Changelog

## [Unreleased]

- Pending.

## [v1.2.1] - 2026-02-01

- Patch note.

## [v1.2] - 2026-01-01

### Fixed

- Minor note.

## [v1.1] - 2025-12-01

"""


class ReleaseNotesTests(unittest.TestCase):
    def extract(self, version: str) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / "CHANGELOG.md").write_text(CHANGELOG)
            return subprocess.run(
                ["sh", str(SCRIPT), version],
                cwd=directory,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_prints_only_the_section_of_the_version(self):
        result = self.extract("v1.2")

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "### Fixed\n\n- Minor note.")

    def test_a_version_without_a_section_fails_the_release(self):
        # A tag pushed before its section, or written without the "v".
        for version in ["v9.9", "1.2"]:
            with self.subTest(version=version):
                result = self.extract(version)

                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "")
                self.assertIn(version, result.stderr)

    def test_an_empty_section_fails_the_release(self):
        result = self.extract("v1.1")

        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
