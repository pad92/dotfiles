"""Renovate configuration and the RTK checksum post-upgrade task."""

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "renovate.json"
SCRIPT = ROOT / "scripts/renovate/update_rtk_checksum.sh"
AGENT_DEFAULTS = ROOT / "ansible/roles/agent_cli/defaults/main.yml"
DOTFILES_DEFAULTS = ROOT / "ansible/roles/dotfiles/defaults/main.yml"
GITLAB_CI = ROOT / ".gitlab-ci.yml"

ASSET = "rtk-oss-x86_64-unknown-linux-musl.tar.gz"
OLD_DIGEST = "a" * 64
NEW_DIGEST = "0123456789abcdef" * 4


class GitLabLoader(yaml.SafeLoader):
    """SafeLoader that keeps GitLab's !reference tags as plain lists."""


GitLabLoader.add_constructor(
    "!reference", lambda loader, node: loader.construct_sequence(node)
)


def python_regex(pattern):
    """Turn a JavaScript named group (?<name>...) into Python's (?P<name>...)."""
    return re.compile(re.sub(r"\(\?<(?=[A-Za-z])", "(?P<", pattern))


def custom_manager(datasource=None, file_pattern=None):
    for manager in json.loads(CONFIG.read_text())["customManagers"]:
        if datasource and manager.get("datasourceTemplate") == datasource:
            return manager
        if file_pattern and file_pattern in manager["managerFilePatterns"][0]:
            return manager
    raise AssertionError(f"no custom manager for {datasource or file_pattern}")


class RenovateConfigTests(unittest.TestCase):
    def test_annotated_rtk_version_is_extracted(self):
        manager = custom_manager(file_pattern="^ansible/.+")
        matches = [
            m.groupdict()
            for m in python_regex(manager["matchStrings"][0]).finditer(
                AGENT_DEFAULTS.read_text()
            )
        ]
        version = yaml.safe_load(AGENT_DEFAULTS.read_text())["agent_cli_rtk_version"]
        self.assertEqual(
            [(m["datasource"], m["depName"], m["currentValue"]) for m in matches],
            [("github-releases", "rtk-ai/rtk", str(version))],
        )

    def test_every_pinned_plugin_is_extracted(self):
        manager = custom_manager(datasource="git-refs")
        text = DOTFILES_DEFAULTS.read_text()
        found = {
            (m["depName"], m["currentDigest"])
            for m in python_regex(manager["matchStrings"][0]).finditer(text)
        }
        defaults = yaml.safe_load(text)
        pinned = {
            (plugin["repo"], plugin["version"])
            for key in ("dotfiles_zsh_plugins", "dotfiles_vim_pack_plugins")
            for plugin in defaults[key]
        }
        self.assertEqual(found, pinned)

    def test_inline_pyyaml_pins_are_extracted(self):
        manager = custom_manager(datasource="pypi")
        text = GITLAB_CI.read_text()
        found = [
            m["currentValue"]
            for m in python_regex(manager["matchStrings"][0]).finditer(text)
        ]
        self.assertEqual(len(found), text.count("PyYAML=="))
        self.assertTrue(found)

    def test_ci_caches_no_renovate_clone(self):
        ci = yaml.load(GITLAB_CI.read_text(), Loader=GitLabLoader)
        job = ci["renovate"]
        cached = [path for cache in job["cache"] for path in cache["paths"]]
        self.assertNotIn("RENOVATE_BASE_DIR", job["variables"])
        self.assertEqual(
            [job["variables"]["RENOVATE_CACHE_DIR"]],
            [f"$CI_PROJECT_DIR/{path.rstrip('/')}" for path in cached],
        )

    def test_renovate_config_changes_trigger_the_tests_and_validator(self):
        ci = yaml.load(GITLAB_CI.read_text(), Loader=GitLabLoader)
        test_inputs = [
            rule["changes"]
            for rule in ci[".unit_test_rules"]["rules"]
            if "changes" in rule
        ]
        self.assertTrue(test_inputs)
        for changes in test_inputs:
            self.assertIn("renovate.json", changes)
        validator = [
            r["changes"] for r in ci["renovate_config"]["rules"] if "changes" in r
        ]
        self.assertEqual(validator, [["renovate.json", ".gitlab-ci.yml"]])

    def test_ci_allows_the_rtk_post_upgrade_command_only(self):
        rule = next(
            r
            for r in json.loads(CONFIG.read_text())["packageRules"]
            if "postUpgradeTasks" in r
        )
        [command] = rule["postUpgradeTasks"]["commands"]
        ci = yaml.load(GITLAB_CI.read_text(), Loader=GitLabLoader)
        allowed = [
            re.compile(p)
            for p in json.loads(
                ci["renovate"]["variables"]["RENOVATE_ALLOWED_COMMANDS"]
            )
        ]
        self.assertTrue(
            any(p.search(command.replace("{{{newVersion}}}", "1.3.0")) for p in allowed)
        )
        for injected in ("1.3.0; id", "1.3.0 && id", "$(id)"):
            rendered = command.replace("{{{newVersion}}}", injected)
            self.assertFalse(any(p.search(rendered) for p in allowed), rendered)


@unittest.skipUnless(shutil.which("curl"), "requires curl")
class UpdateRtkChecksumTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.defaults = self.work / "main.yml"
        self.original = (
            "agent_cli_rtk_enabled: false\n"
            "agent_cli_rtk_version: 1.3.0\n"
            f"agent_cli_rtk_asset: {ASSET}\n"
            f"agent_cli_rtk_checksum: sha256:{OLD_DIGEST}\n"
            "agent_cli_rtk_bin_dir: /bin\n"
        )
        self.defaults.write_text(self.original)
        self.releases = self.work / "releases"

    def publish(self, checksums, version="1.3.0"):
        release = self.releases / f"v{version}"
        release.mkdir(parents=True)
        (release / "checksums.txt").write_text(checksums)

    def run_script(self, version="1.3.0"):
        return subprocess.run(
            ["sh", str(SCRIPT), version],
            env={
                "PATH": "/usr/bin:/bin",
                "RTK_DEFAULTS": str(self.defaults),
                "RTK_RELEASES_URL": self.releases.as_uri(),
            },
            capture_output=True,
            text=True,
            check=False,
        )

    def test_copies_the_asset_checksum(self):
        self.publish(
            f"{'f' * 64}  rtk-x86_64-unknown-linux-musl.tar.gz\n"
            f"{NEW_DIGEST}  {ASSET}\n"
        )
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            self.defaults.read_text(),
            self.original.replace(OLD_DIGEST, NEW_DIGEST),
        )

    def test_accepts_binary_mode_lines(self):
        self.publish(f"{NEW_DIGEST} *{ASSET}\n")
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"sha256:{NEW_DIGEST}", self.defaults.read_text())

    def test_missing_asset_leaves_the_defaults_untouched(self):
        self.publish(f"{NEW_DIGEST}  rtk-other.tar.gz\n")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no single sha256", result.stderr)
        self.assertEqual(self.defaults.read_text(), self.original)
        self.assertEqual(
            sorted(p.name for p in self.work.iterdir()), ["main.yml", "releases"]
        )

    def test_duplicate_asset_lines_are_refused(self):
        self.publish(f"{NEW_DIGEST}  {ASSET}\n{'b' * 64}  {ASSET}\n")
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(self.defaults.read_text(), self.original)

    def test_missing_release_fails(self):
        result = self.run_script()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot download", result.stderr)
        self.assertEqual(self.defaults.read_text(), self.original)

    def test_version_must_match_the_defaults(self):
        self.publish(f"{NEW_DIGEST}  {ASSET}\n", version="1.4.0")
        result = self.run_script("1.4.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not 1.4.0", result.stderr)
        self.assertEqual(self.defaults.read_text(), self.original)

    def test_version_dots_are_literal(self):
        self.defaults.write_text(self.original.replace("1.3.0", "1x3y0"))
        self.publish(f"{NEW_DIGEST}  {ASSET}\n")
        result = self.run_script("1.3.0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not 1.3.0", result.stderr)

    def test_rejects_unsafe_versions(self):
        for version in ("", "1.3.0;id", "../1.3.0", "1.3.0 x"):
            with self.subTest(version=version):
                result = self.run_script(version)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(self.defaults.read_text(), self.original)


if __name__ == "__main__":
    unittest.main()
