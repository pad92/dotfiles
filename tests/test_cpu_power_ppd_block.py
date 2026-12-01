"""power-profiles-daemon AMD block: decision filters, boost probe and role tasks.

power-profiles-daemon 0.30 drops its amd_pstate driver when a cpufreq policy
refuses the boost write with EINVAL (firmware CpbDis bit). The cpu_power role
then blocks that driver with a drop-in, removes the block on positive evidence
only, and applies EPP itself while the block is in place.
"""

import errno
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml
from ansible.errors import AnsibleFilterError
from ansible_test_environment import (
    ROOT,
    ansible_test_environment,
    load_module,
    run_playbook,
)
from test_ansible_modules import Module, Result

ROLE = ROOT / "ansible/roles/cpu_power"
filters = load_module("cpu_power_filters", "ansible/filter_plugins/cpu_power.py")
boost = load_module("cpufreq_boost_module", "ansible/library/dotfiles_cpufreq_boost.py")
UNIT = """[Unit]
Description=Power Profiles daemon

[Service]
Type=dbus
BusName=org.freedesktop.UPower.PowerProfiles
# To enable debugging add a -vv to the ExecStart line
ExecStart=/opt/ppd/power-profiles-daemon --verbose
"""


class BlockDecisionTests(unittest.TestCase):
    def decide(self, status, version, last="0.30"):
        return filters.ppd_amd_pstate_block(status, version, last)

    def test_affected_release_with_a_refused_boost_needs_the_block(self):
        for version in ("0.30-1", "1:0.30-2", "0.23-1", "0.30.r3.gabc1234-1"):
            with self.subTest(version=version):
                self.assertEqual(self.decide("unsupported", version), "present")

    def test_accepted_or_missing_boost_removes_the_block(self):
        self.assertEqual(self.decide("supported", "0.30-1"), "absent")
        self.assertEqual(self.decide("absent", "0.30-1"), "absent")

    def test_a_release_that_tolerates_einval_removes_the_block(self):
        for version in ("0.31-1", "0.30.1-1", "1.0-1"):
            with self.subTest(version=version):
                self.assertEqual(self.decide("unsupported", version), "absent")

    def test_missing_evidence_leaves_the_drop_in_alone(self):
        # No probe (AMD P-State not active, not AMD) or no package version.
        self.assertEqual(self.decide(None, "0.30-1"), "unchanged")
        self.assertEqual(self.decide("unsupported", ""), "unchanged")
        self.assertEqual(self.decide("unsupported", "git"), "unchanged")

    def test_an_invalid_last_affected_version_fails(self):
        with self.assertRaises(AnsibleFilterError):
            self.decide("unsupported", "0.30-1", last="latest")

    def test_exec_start_comes_from_the_unit(self):
        self.assertEqual(
            filters.systemd_exec_start(UNIT), "/opt/ppd/power-profiles-daemon --verbose"
        )

    def test_exec_start_must_be_unique(self):
        for unit in ("[Service]\nType=dbus\n", UNIT + "ExecStart=/usr/bin/other\n"):
            with self.subTest(unit=unit), self.assertRaises(AnsibleFilterError):
                filters.systemd_exec_start(unit)

    def test_filters_are_exported(self):
        self.assertEqual(
            filters.FilterModule().filters(),
            {
                "ppd_amd_pstate_block": filters.ppd_amd_pstate_block,
                "systemd_exec_start": filters.systemd_exec_start,
            },
        )


class BoostProbeTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for policy, value in (("policy0", "0"), ("policy1", "1")):
            (self.root / policy).mkdir()
            (self.root / policy / "boost").write_text(value + "\n")

    def invoke(self, check=False):
        with (
            patch.object(
                boost,
                "AnsibleModule",
                return_value=Module({"root": str(self.root)}, check),
            ),
            self.assertRaises(Result) as caught,
        ):
            boost.main()
        return caught.exception

    def refuse(self, refused_errno, policy="policy1"):
        """Make the kernel refuse writes to one policy's boost control."""
        original = Path.open

        def opener(path, mode="r", *args, **kwargs):
            if "w" in mode and path.parent.name == policy:
                raise OSError(refused_errno, os.strerror(refused_errno))
            return original(path, mode, *args, **kwargs)

        return patch.object(Path, "open", opener)

    def test_accepted_writes_report_supported_and_keep_the_values(self):
        for check in (False, True):
            with self.subTest(check=check):
                result = self.invoke(check)
                self.assertFalse(result.failed)
                self.assertEqual(result.data["status"], "supported")
                self.assertFalse(result.data["changed"])
                self.assertEqual((self.root / "policy0/boost").read_text(), "0\n")
                self.assertEqual((self.root / "policy1/boost").read_text(), "1\n")

    def test_einval_reports_the_refusing_policies(self):
        with self.refuse(errno.EINVAL):
            result = self.invoke()
        self.assertFalse(result.failed)
        self.assertEqual(result.data["status"], "unsupported")
        self.assertEqual(result.data["refused"], [str(self.root / "policy1/boost")])

    def test_other_write_errors_fail_instead_of_deciding(self):
        # EACCES says nothing about boost support: an unprivileged run.
        with self.refuse(errno.EACCES):
            result = self.invoke()
        self.assertTrue(result.failed)
        self.assertIn("policy1/boost", result.data["msg"])

    def test_no_boost_control_reports_absent(self):
        for control in self.root.glob("policy*/boost"):
            control.unlink()
        result = self.invoke()
        self.assertEqual(result.data["status"], "absent")


STUB_PROBE = """#!/usr/bin/python
import os
from ansible.module_utils.basic import AnsibleModule
module = AnsibleModule(argument_spec={"root": {"type": "path"}}, supports_check_mode=True)
module.exit_json(changed=False, status=os.environ["PROBE_STATUS"], refused=[])
"""
FAKE_PACMAN = """#!/bin/sh
[ -n "$PPD_VERSION" ] || exit 1
echo "power-profiles-daemon $PPD_VERSION"
"""
FAKE_SYSTEMCTL = """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["SYSTEMCTL_LOG"], "a") as log:
    log.write(json.dumps(args) + "\\n")
if "--property=FragmentPath" in args:
    print(os.environ["PPD_UNIT"])
elif "show" in args:
    print("Id=power-profiles-daemon.service\\nLoadState=loaded\\nActiveState=active"
          "\\nSubState=running\\nUnitFileState=enabled\\nNeedDaemonReload=no")
"""


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class BlockTaskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.cpu = self.work / "cpu"
        (self.cpu / "amd_pstate").mkdir(parents=True)
        (self.cpu / "amd_pstate/status").write_text("active\n")
        (self.cpu / "cpufreq/policy0").mkdir(parents=True)
        (self.cpu / "cpufreq/policy0/boost").write_text("0\n")
        self.dropin = self.work / "etc/power-profiles-daemon.service.d/block.conf"
        self.dropin.parent.mkdir(parents=True)
        self.unit = self.work / "power-profiles-daemon.service"
        self.unit.write_text(UNIT)
        self.log = self.work / "systemctl.jsonl"
        self.bin = self.work / "bin"
        self.bin.mkdir()
        for name, script in (("pacman", FAKE_PACMAN), ("systemctl", FAKE_SYSTEMCTL)):
            (self.bin / name).write_text(script)
            (self.bin / name).chmod(0o755)
        # Not "library": Ansible loads that directory next to the playbook
        # by itself, which would hide the real probe from the other tests.
        self.stub = self.work / "stub-library"
        self.stub.mkdir()
        (self.stub / "dotfiles_cpufreq_boost.py").write_text(STUB_PROBE)

    def tasks(self):
        tasks = yaml.safe_load((ROLE / "tasks/ppd_amd_pstate_block.yml").read_text())
        templates = [
            t["ansible.builtin.template"]
            for t in tasks
            if "ansible.builtin.template" in t
        ]
        # Guard the rewrite below: the drop-in must still come from a template.
        self.assertEqual(len(templates), 1)
        templates[0]["src"] = str(ROLE / "templates" / templates[0]["src"])
        templates[0].pop("owner")
        templates[0].pop("group")
        return tasks

    def run_tasks(
        self,
        probe=None,
        version="0.30-1",
        processor="AuthenticAMD",
        check=False,
        **extra_vars,
    ):
        """Run the block tasks; probe=None uses the real probe on the fixture."""
        report = {
            "ansible.builtin.copy": {
                "dest": str(self.work / "fact.json"),
                "content": "{{ {'blocked': cpu_power_ppd_amd_pstate_blocked | default('undefined')} | to_json }}",
            }
        }
        playbook = self.work / "play.yml"
        playbook.write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            **yaml.safe_load((ROLE / "defaults/main.yml").read_text()),
                            "ansible_facts": {
                                "processor": ["0", processor],
                                "os_family": "Archlinux",
                            },
                            "cpu_power_sysfs_cpu_root": str(self.cpu),
                            "cpu_power_ppd_amd_pstate_dropin_path": str(self.dropin),
                            **extra_vars,
                        },
                        "tasks": [*self.tasks(), {**report, "check_mode": False}],
                    }
                ]
            )
        )
        env = ansible_test_environment(self.work)
        if probe is not None:
            env["ANSIBLE_LIBRARY"] = f"{self.stub}:{env['ANSIBLE_LIBRARY']}"
        env.update(
            {
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "PPD_VERSION": version,
                "PPD_UNIT": str(self.unit),
                "PROBE_STATUS": probe or "",
                "SYSTEMCTL_LOG": str(self.log),
            }
        )
        result = run_playbook(playbook, *(["--check"] if check else []), env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return json.loads((self.work / "fact.json").read_text())["blocked"]

    def restarts(self):
        if not self.log.exists():
            return 0
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        return sum("restart" in call for call in calls)

    def test_refused_boost_blocks_the_driver_with_the_packaged_command(self):
        self.assertIs(self.run_tasks(probe="unsupported"), True)
        self.assertEqual(
            [
                line
                for line in self.dropin.read_text().splitlines()
                if not line.startswith("#")
            ],
            [
                "[Service]",
                "ExecStart=",
                "ExecStart=/opt/ppd/power-profiles-daemon --verbose --block-driver=amd_pstate",
            ],
        )
        self.assertEqual(self.restarts(), 1)
        # A second run changes nothing and leaves the daemon running.
        self.assertIs(self.run_tasks(probe="unsupported"), True)
        self.assertEqual(self.restarts(), 1)

    # The drop-in comment must not promise an EPP that the role leaves alone.
    def test_the_drop_in_mentions_epp_only_when_the_role_sets_it(self):
        self.run_tasks(probe="unsupported")
        self.assertIn("Ansible applies EPP instead", self.dropin.read_text())
        self.run_tasks(probe="unsupported", cpu_power_amd_pstate_epp=None)
        self.assertNotIn("EPP", self.dropin.read_text())

    def test_accepted_boost_removes_the_block(self):
        self.dropin.write_text(
            "[Service]\nExecStart=\nExecStart=/x --block-driver=amd_pstate\n"
        )
        # Real probe: the fixture's boost control accepts its own value.
        self.assertIs(self.run_tasks(), False)
        self.assertFalse(self.dropin.exists())
        self.assertEqual((self.cpu / "cpufreq/policy0/boost").read_text(), "0\n")
        self.assertEqual(self.restarts(), 1)

    def test_a_fixed_release_removes_the_block(self):
        self.dropin.write_text("[Service]\n")
        self.assertIs(self.run_tasks(probe="unsupported", version="0.31-1"), False)
        self.assertFalse(self.dropin.exists())

    def test_without_evidence_the_drop_in_is_left_alone(self):
        self.dropin.write_text("[Service]\n")
        (self.cpu / "amd_pstate/status").write_text("passive\n")
        self.assertEqual(self.run_tasks(probe="unsupported"), "undefined")
        self.assertTrue(self.dropin.exists())
        self.assertEqual(
            self.run_tasks(probe="unsupported", processor="GenuineIntel"), "undefined"
        )
        self.assertTrue(self.dropin.exists())
        self.assertEqual(self.restarts(), 0)

    def test_check_mode_writes_nothing(self):
        self.run_tasks(probe="unsupported", check=True)
        self.assertFalse(self.dropin.exists())
        self.assertEqual(self.restarts(), 0)


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class EppOwnerTests(unittest.TestCase):
    """power-profiles-daemon owns EPP only while its amd_pstate driver runs."""

    NAMES = (
        "Check for the power-profiles-daemon amd_pstate block",
        "List the CPU power managers that own EPP",
        "Discover EPP controls on unmanaged AMD P-State CPUs",
    )

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.dropin = self.work / "block.conf"

    def owners(self, **facts):
        tasks = yaml.safe_load((ROLE / "tasks/amd_cpu_performance.yml").read_text())
        selected = [task for task in tasks if task.get("name") in self.NAMES]
        self.assertEqual(len(selected), len(self.NAMES))
        output = self.work / "owners.json"
        playbook = self.work / "play.yml"
        playbook.write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "cpu_power_ppd_amd_pstate_dropin_path": str(self.dropin),
                            "cpu_power_active_managers": [
                                "power-profiles-daemon.service"
                            ],
                            "cpu_power_amd_pstate_epp": "balance_performance",
                            # base64 of "active": AMD P-State in active mode.
                            "cpu_power_amd_pstate_status": {"content": "YWN0aXZlCg=="},
                            **facts,
                        },
                        "tasks": [
                            *selected,
                            {
                                "ansible.builtin.copy": {
                                    "dest": str(output),
                                    "content": "{{ {'owners': cpu_power_epp_managers,"
                                    " 'discovered': not (cpu_power_amd_epp_files.skipped"
                                    " | default(false))} | to_json }}",
                                }
                            },
                        ],
                    }
                ]
            )
        )
        result = run_playbook(playbook, env=ansible_test_environment(self.work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(output.read_text())
        # The role looks for EPP controls exactly when nobody else owns EPP.
        self.assertEqual(report["discovered"], not report["owners"])
        return report["owners"]

    def test_running_driver_keeps_ppd_as_epp_owner(self):
        self.assertEqual(self.owners(), ["power-profiles-daemon.service"])
        self.assertEqual(
            self.owners(cpu_power_ppd_amd_pstate_blocked=False),
            ["power-profiles-daemon.service"],
        )

    def test_blocked_driver_hands_epp_to_the_role(self):
        self.assertEqual(self.owners(cpu_power_ppd_amd_pstate_blocked=True), [])
        # Without this run's decision, the drop-in on disk decides.
        self.dropin.write_text("[Service]\n")
        self.assertEqual(self.owners(), [])

    def test_this_runs_decision_wins_over_a_stale_drop_in(self):
        self.dropin.write_text("[Service]\n")
        self.assertEqual(
            self.owners(cpu_power_ppd_amd_pstate_blocked=False),
            ["power-profiles-daemon.service"],
        )


if __name__ == "__main__":
    unittest.main()
