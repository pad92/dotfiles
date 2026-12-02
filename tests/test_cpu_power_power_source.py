"""cpu_power: power-saver on battery, the AC profile back on external power.

The role installs a switch script, a oneshot unit and a udev rule. The switch
changes the power-profiles-daemon profile only when the power source changes,
so a profile picked by hand survives unrelated udev events.
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import ROOT, ansible_test_environment, run_playbook

ROLE = ROOT / "ansible/roles/cpu_power"
UNIT = "dotfiles-power-profile.service"
# Remembers enabled units and logs every call, so the role's systemd tasks see
# the effect of their own changes and the second run is idempotent.
FAKE_SYSTEMCTL = """#!/usr/bin/env python3
import json, os, sys
args = [a for a in sys.argv[1:] if not a.startswith("--no-") and a != "--"]
with open(os.environ["SYSTEMCTL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
path = os.environ["SYSTEMCTL_STATE"]
state = json.load(open(path)) if os.path.exists(path) else []
verb, units = (args[0], args[1:]) if args else ("", [])
if verb in ("enable", "disable"):
    state = sorted(set(state) | set(units)) if verb == "enable" else [u for u in state if u not in units]
    json.dump(state, open(path, "w"))
elif verb == "is-enabled":
    enabled = units[0] in state
    print("enabled" if enabled else "disabled")
    sys.exit(0 if enabled else 1)
elif verb == "show":
    unit = units[-1]
    # Like systemd, a unit without its file is not found.
    loaded = "loaded" if os.path.exists(os.environ["UNIT_FILE"]) else "not-found"
    print(f"Id={unit}\\nLoadState={loaded}\\nActiveState=inactive\\nSubState=dead"
          f"\\nUnitFileState={'enabled' if unit in state else 'disabled'}\\nNeedDaemonReload=no")
"""
FAKE_UDEVADM = """#!/bin/sh
echo "udevadm $*" >> "$SYSTEMCTL_LOG.udev"
"""
FAKE_PPD = """#!/bin/sh
echo "$*" >> "$PPD_LOG"
[ -z "$PPD_FAIL" ]
"""


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class PowerSourceSwitchTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.bin = self.work / "bin"
        self.bin.mkdir()
        for name, script in (
            ("systemctl", FAKE_SYSTEMCTL),
            ("udevadm", FAKE_UDEVADM),
            ("powerprofilesctl", FAKE_PPD),
        ):
            (self.bin / name).write_text(script)
            (self.bin / name).chmod(0o755)
        self.log = self.work / "systemctl.jsonl"
        self.ppd_log = self.work / "ppd.log"
        self.supplies = self.work / "power_supply"
        self.paths = {
            "cpu_power_ppd_on_battery_path": self.work / "libexec/on-battery",
            "cpu_power_ppd_power_source_switch_path": self.work / "libexec/switch",
            "cpu_power_ppd_power_source_unit_path": self.work / f"systemd/{UNIT}",
            "cpu_power_ppd_power_source_rule_path": self.work
            / "rules.d/80-power.rules",
            "cpu_power_ppd_power_source_state_path": self.work / "run/source",
        }
        # systemd, udev and /run directories exist on any host, but not
        # /usr/local/libexec: Arch Linux does not ship it, so the role must
        # create it (the first PadsP5560 deployment failed there).
        self.libexec = self.work / "libexec"
        for path in self.paths.values():
            if path.parent != self.libexec:
                path.parent.mkdir(parents=True, exist_ok=True)
        self.env = {
            **os.environ,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "SYSTEMCTL_LOG": str(self.log),
            "SYSTEMCTL_STATE": str(self.work / "enabled.json"),
            "PPD_LOG": str(self.ppd_log),
            "PPD_FAIL": "",
            "POWER_SUPPLY_ROOT": str(self.supplies),
        }

    def run_role(
        self, succeed=True, check=False, tasks_from="ppd_power_source", **extra_vars
    ):
        playbook = self.work / "play.yml"
        playbook.write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "environment": {"PATH": self.env["PATH"]},
                        "vars": {
                            **{k: str(v) for k, v in self.paths.items()},
                            **extra_vars,
                        },
                        "tasks": [
                            {
                                "ansible.builtin.include_role": {
                                    "name": "cpu_power",
                                    "tasks_from": tasks_from,
                                }
                            }
                        ],
                    }
                ]
            )
        )
        env = ansible_test_environment(self.work)
        env["ANSIBLE_ROLES_PATH"] = str(ROOT / "ansible/roles")
        env.update({k: self.env[k] for k in ("SYSTEMCTL_LOG", "SYSTEMCTL_STATE")})
        env["UNIT_FILE"] = str(self.paths["cpu_power_ppd_power_source_unit_path"])
        result = run_playbook(
            playbook, *(["--check"] if check else []), env=env, cwd=self.work
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, succeed, output)
        return output

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def supply(self, name, kind, online=None):
        directory = self.supplies / name
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "type").write_text(f"{kind}\n")
        if online is not None:
            (directory / "online").write_text(f"{online}\n")

    def switch(self, fail=False):
        env = {**self.env, "PPD_FAIL": "1" if fail else ""}
        return subprocess.run(
            [str(self.paths["cpu_power_ppd_power_source_switch_path"])],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def profiles(self):
        if not self.ppd_log.exists():
            return []
        return self.ppd_log.read_text().splitlines()

    def test_install_enables_the_unit_and_applies_once(self):
        output = self.run_role(cpu_power_ppd_battery_profile="power-saver")
        rule = self.paths["cpu_power_ppd_power_source_rule_path"].read_text()
        self.assertIn('ENV{POWER_SUPPLY_TYPE}=="Mains|USB"', rule)
        self.assertIn('ENV{POWER_SUPPLY_SCOPE}!="Device"', rule)
        # restart queues a new run even while one is in progress.
        self.assertIn(f"systemctl --no-block restart {UNIT}", rule)
        unit = self.paths["cpu_power_ppd_power_source_unit_path"].read_text()
        self.assertIn("After=power-profiles-daemon.service", unit)
        # power-profiles-daemon orders itself after multi-user.target: being
        # wanted by it made an ordering cycle that blocked graphical.target.
        self.assertIn("WantedBy=graphical.target", unit.splitlines())
        self.assertNotIn("WantedBy=multi-user.target", unit.splitlines())
        # The battery test is the very script the hypridle actions use.
        self.assertEqual(
            self.paths["cpu_power_ppd_on_battery_path"].read_bytes(),
            (
                ROOT / "ansible/roles/dotfiles/files/home/.bin/power-on-battery.sh"
            ).read_bytes(),
        )
        calls = self.calls()
        self.assertIn(["enable", UNIT], calls)
        self.assertIn(["start", UNIT], calls)
        self.assertIn("udevadm control --reload", Path(f"{self.log}.udev").read_text())

        # Nothing changed: no new start, so a hand-picked profile stays.
        self.log.unlink()
        output = self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.assertIn("changed=0", output)
        self.assertNotIn(["start", UNIT], self.calls())

    def test_install_removes_the_multi_user_link(self):
        unit = self.paths["cpu_power_ppd_power_source_unit_path"]
        link = unit.parent / "multi-user.target.wants" / UNIT
        link.parent.mkdir(parents=True)
        link.symlink_to(unit)
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.assertFalse(link.is_symlink())
        self.assertIn(["daemon-reload"], self.calls())

    def test_install_creates_a_missing_libexec_directory(self):
        self.assertFalse(self.libexec.exists())
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.assertEqual(self.libexec.stat().st_mode & 0o777, 0o755)
        for name in (
            "cpu_power_ppd_on_battery_path",
            "cpu_power_ppd_power_source_switch_path",
        ):
            with self.subTest(path=name):
                self.assertTrue(os.access(self.paths[name], os.X_OK))

    def test_switch_follows_the_power_source_and_nothing_else(self):
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.supply("AC", "Mains", 0)
        self.supply("BAT0", "Battery")

        self.assertEqual(self.switch().returncode, 0)
        self.assertEqual(self.profiles(), ["set power-saver"])
        # A udev event that changes no power source leaves the profile alone.
        self.assertEqual(self.switch().returncode, 0)
        self.assertEqual(self.profiles(), ["set power-saver"])

        (self.supplies / "AC/online").write_text("1\n")
        self.assertEqual(self.switch().returncode, 0)
        self.assertEqual(self.profiles(), ["set power-saver", "set balanced"])

    def test_a_failed_switch_is_retried_on_the_next_event(self):
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.supply("BAT0", "Battery")
        self.assertNotEqual(self.switch(fail=True).returncode, 0)
        self.assertFalse(self.paths["cpu_power_ppd_power_source_state_path"].exists())
        self.assertEqual(self.switch().returncode, 0)
        self.assertEqual(self.profiles(), ["set power-saver", "set power-saver"])

    def test_null_profile_removes_the_switch(self):
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.paths["cpu_power_ppd_power_source_state_path"].write_text("battery\n")
        self.log.unlink()
        self.run_role(cpu_power_ppd_battery_profile=None)
        self.assertIn(["disable", UNIT], self.calls())
        for name, path in self.paths.items():
            with self.subTest(path=name):
                self.assertFalse(path.exists())
        # A host that never had the switch only checks for it.
        self.log.unlink()
        self.assertIn("changed=0", self.run_role())
        self.assertEqual([call for call in self.calls() if call[0] != "show"], [])

    # The host still sets a battery profile, but without the package group
    # there is no daemon to switch: the whole role removes the switch.
    def test_role_removes_the_switch_when_the_daemon_group_is_dropped(self):
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        self.run_role(
            tasks_from="main",
            packages_selected_groups=[],
            cpu_power_ppd_battery_profile="power-saver",
        )
        self.assertIn(["disable", UNIT], self.calls())
        for name, path in self.paths.items():
            with self.subTest(path=name):
                self.assertFalse(path.exists())

    def test_check_mode_on_a_fresh_host_writes_and_starts_nothing(self):
        self.run_role(check=True, cpu_power_ppd_battery_profile="power-saver")
        for name, path in self.paths.items():
            with self.subTest(path=name):
                self.assertFalse(path.exists())
        verbs = {call[0] for call in self.calls()}
        self.assertFalse(verbs & {"enable", "start", "daemon-reload"}, verbs)

    def test_unknown_profiles_are_refused(self):
        for extra in (
            {"cpu_power_ppd_battery_profile": "eco"},
            {
                "cpu_power_ppd_battery_profile": "power-saver",
                "cpu_power_ppd_ac_profile": "max",
            },
        ):
            with self.subTest(extra=extra):
                output = self.run_role(succeed=False, **extra)
                self.assertIn("Validate the power profiles", output)
                self.assertFalse(
                    self.paths["cpu_power_ppd_power_source_rule_path"].exists()
                )

    @unittest.skipUnless(shutil.which("udevadm"), "requires udevadm")
    def test_udev_rule_syntax(self):
        self.run_role(cpu_power_ppd_battery_profile="power-saver")
        result = subprocess.run(
            [
                "udevadm",
                "verify",
                str(self.paths["cpu_power_ppd_power_source_rule_path"]),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
