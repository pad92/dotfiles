"""Pinned RTK release installed by the agent_cli role."""

import hashlib
import io
import shutil
import stat
import tarfile
import tempfile
import unittest
from pathlib import Path

from ansible_test_environment import (
    ROOT,
    ansible_test_environment,
    local_play,
    run_playbook,
    write_playbook,
)

VERSION = "9.9.9"
FAKE_RTK = f"#!/bin/sh\necho 'rtk {VERSION}'\n".encode()


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class RtkInstallTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.home = self.work / "home"
        self.home.mkdir()
        self.archive = self.work / "rtk-test.tar.gz"
        self.write_archive(FAKE_RTK)

    def write_archive(self, content):
        with tarfile.open(self.archive, "w:gz") as tar:
            info = tarfile.TarInfo("rtk")
            info.size = len(content)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(content))
            license_info = tarfile.TarInfo("LICENSE")
            tar.addfile(license_info, io.BytesIO(b""))
        self.digest = hashlib.sha256(self.archive.read_bytes()).hexdigest()

    def run_play(self, *arguments, checksum=None, opt_in=True, extra_vars=None):
        play = local_play(
            vars={
                "agent_cli_home": str(self.home),
                # RTK is opt-in; opt_in=False keeps the role default.
                **({"agent_cli_rtk_enabled": True} if opt_in else {}),
                "agent_cli_rtk_version": VERSION,
                "agent_cli_rtk_asset": self.archive.name,
                "agent_cli_rtk_url": self.archive.as_uri(),
                "agent_cli_rtk_checksum": checksum or f"sha256:{self.digest}",
                **(extra_vars or {}),
            },
            tasks=[
                {
                    "ansible.builtin.import_role": {
                        "name": str(ROOT / "ansible/roles/agent_cli"),
                        "tasks_from": "rtk",
                    }
                }
            ],
        )
        playbook = write_playbook(self.work / "play.yml", [play])
        return run_playbook(
            playbook, *arguments, env=ansible_test_environment(self.work)
        )

    def test_installs_verified_binary_and_is_idempotent(self):
        first = self.run_play()
        self.assertEqual(first.returncode, 0, first.stdout + first.stderr)
        binary = self.home / ".local/bin/rtk"
        self.assertEqual(binary.read_bytes(), FAKE_RTK)
        self.assertTrue(stat.S_IMODE(binary.stat().st_mode) & stat.S_IXUSR)
        second = self.run_play()
        self.assertEqual(second.returncode, 0, second.stdout + second.stderr)
        self.assertIn("changed=0 ", second.stdout)

    def test_checksum_mismatch_installs_nothing(self):
        result = self.run_play(checksum="sha256:" + "0" * 64)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.home / ".local/bin/rtk").exists())

    def test_disabled_installs_nothing(self):
        result = self.run_play(extra_vars={"agent_cli_rtk_enabled": False})
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.home / ".local/bin/rtk").exists())

    def test_installs_nothing_by_default(self):
        result = self.run_play(opt_in=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertFalse((self.home / ".local/bin").exists())

    # The role names its download directory with the "rtk-" prefix.
    def test_download_directory_is_removed(self):
        def download_directories():
            return set(Path(tempfile.gettempdir()).glob("rtk-*"))

        before = download_directories()
        result = self.run_play()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(download_directories() - before, set())

    def test_check_mode_reports_install_without_creating_files(self):
        result = self.run_play("--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("would install RTK", result.stdout)
        self.assertFalse((self.home / ".local/bin/rtk").exists())
        self.assertNotRegex(result.stdout, r"changed=0\b")

    def test_check_mode_is_unchanged_when_version_matches(self):
        installed = self.run_play()
        self.assertEqual(installed.returncode, 0, installed.stdout + installed.stderr)
        result = self.run_play("--check")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertRegex(result.stdout, r"changed=0\b")
