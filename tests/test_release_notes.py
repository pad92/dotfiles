import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
SCRIPT = ROOT / "scripts/ci/extract_release_notes.sh"
WORKFLOW = ROOT / ".github/workflows/release.yml"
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


def read_step_outputs(path: Path) -> dict[str, str]:
    """Parse $GITHUB_OUTPUT the way the runners do, heredoc delimiters included."""
    outputs = {}
    lines = iter(path.read_text().splitlines()) if path.exists() else iter(())
    for line in lines:
        if "<<" in line:
            name, delimiter = line.split("<<", 1)
            body: list[str] = []
            for body_line in lines:
                if body_line == delimiter:
                    break
                body.append(body_line)
            outputs[name] = "\n".join(body)
        elif "=" in line:
            name, value = line.split("=", 1)
            outputs[name] = value
    return outputs


@unittest.skipUnless(shutil.which("jq") and shutil.which("bash"), "needs jq and bash")
class ReleaseWorkflowTests(unittest.TestCase):
    def run_workflow(self, tag: str, changelog: str) -> str:
        """Run the steps of release.yml with a fake curl; return the release body."""
        workflow = yaml.safe_load(WORKFLOW.read_text())
        steps = workflow["jobs"]["create-release"]["steps"]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            (work / "CHANGELOG.md").write_text(changelog)
            (work / "scripts").mkdir()
            (work / "scripts/ci").symlink_to(SCRIPT.parent)
            bin_dir = work / "bin"
            bin_dir.mkdir()
            payload = work / "payload.json"
            fake_curl = bin_dir / "curl"
            fake_curl.write_text(f"#!/bin/sh\ncat > '{payload}'\n")
            fake_curl.chmod(0o755)
            output_file = work / "github_output"
            outputs: dict[str, dict[str, str]] = {}
            context = {
                "github.ref_name": tag,
                "secrets.GITHUB_TOKEN": "test-token",
            }
            for step in steps:
                if "run" not in step:
                    continue
                env = {
                    "PATH": f"{bin_dir}:{os.environ['PATH']}",
                    "GITHUB_OUTPUT": str(output_file),
                    "GITHUB_REF_NAME": tag,
                    "GITHUB_API_URL": "https://forge.invalid/api/v1",
                    "GITHUB_REPOSITORY": "owner/dotfiles",
                }
                for key, value in (step.get("env") or {}).items():
                    def expand(match: re.Match[str]) -> str:
                        expression = match.group(1).strip()
                        step_output = re.fullmatch(r"steps\.(\w+)\.outputs\.(\w+)", expression)
                        if step_output:
                            return outputs.get(step_output.group(1), {}).get(step_output.group(2), "")
                        return context[expression]

                    env[key] = re.sub(r"\$\{\{(.*?)\}\}", expand, str(value))
                output_file.unlink(missing_ok=True)
                subprocess.run(
                    ["bash", "-e", "-c", step["run"]], cwd=work, env=env, check=True
                )
                if "id" in step:
                    outputs[step["id"]] = read_step_outputs(output_file)
            return yaml.safe_load(payload.read_text())["body"]

    def test_the_release_keeps_notes_that_contain_a_delimiter_line(self):
        # A line equal to the heredoc delimiter used to end the step output
        # early and cut the rest of the notes.
        notes = "- First note.\n\nEOF\n\n- Note after the EOF line."
        changelog = f"# Changelog\n\n## [v2.0] - 2026-12-19\n\n{notes}\n\n## [v1.0]\n\n- Old.\n"

        body = self.run_workflow("v2.0", changelog)

        self.assertEqual(body.strip(), notes)

    def test_the_release_fails_without_notes(self):
        # The extraction runs in an assignment: its failure must still stop the
        # step before curl publishes anything.
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_workflow("v9.9", "# Changelog\n\n## [v1.0]\n\n- Old.\n")


if __name__ == "__main__":
    unittest.main()
