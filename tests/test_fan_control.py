"""Tests for the fan_control role: curve checks, udev rule and chip detection."""

import copy
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import ROOT, ansible_test_environment, run_playbook

ROLE = ROOT / "ansible/roles/fan_control"
CURVE = [
    {"temp": 30, "pwm": 20},
    {"temp": 50, "pwm": 25},
    {"temp": 65, "pwm": 45},
    {"temp": 78, "pwm": 80},
    {"temp": 90, "pwm": 100},
]
# 30 % of 255 is 76.5: checks the half-up rounding.
CHASSIS_CURVE = [
    {"temp": 30, "pwm": 30},
    {"temp": 50, "pwm": 32},
    {"temp": 65, "pwm": 50},
    {"temp": 78, "pwm": 80},
    {"temp": 90, "pwm": 100},
]
CHIPS = [
    {
        "name": "nct6798",
        "channels": [
            {"pwm": 2, "label": "CPU_FAN", "curve": CURVE},
            {
                "pwm": 3,
                "label": "CHA_FAN2",
                "curve": CHASSIS_CURVE,
            },
        ],
    }
]


def chips_with_curve(curve):
    chips = copy.deepcopy(CHIPS)
    chips[0]["channels"][0]["curve"] = curve
    return chips


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class FanControlRoleTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)
        self.rule = self.work / "rules.d/90-fan-control.rules"
        self.modules = self.work / "modules-load.d/fan-control.conf"
        self.unit = self.work / "system/fan-control-resume.service"
        self.unit.parent.mkdir()
        self.rule.parent.mkdir()
        self.modules.parent.mkdir()
        self.hwmon = self.work / "hwmon"

    def add_chip(self, index, name, points=5, channels=(2, 3)):
        device = self.hwmon / f"hwmon{index}"
        device.mkdir(parents=True)
        (device / "name").write_text(f"{name}\n")
        for channel in channels:
            for point in range(1, points + 1):
                (device / f"pwm{channel}_auto_point{point}_temp").write_text("0\n")

    def run_role(self, expect_success=True, **extra_vars):
        # systemctl would act on the machine running the tests: the unit is
        # checked as a file, without enabling it or reloading systemd.
        tasks = [
            task
            for task in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
            if "ansible.builtin.systemd_service" not in task
        ]
        for task in tasks:
            task.pop("notify", None)
            module = task.get("ansible.builtin.template")
            if module:
                module["src"] = str(ROLE / "templates" / module["src"])
                module.pop("owner")
                module.pop("group")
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
                            "fan_control_udev_rule_path": str(self.rule),
                            "fan_control_modules_load_path": str(self.modules),
                            "fan_control_resume_unit_path": str(self.unit),
                            "fan_control_hwmon_directory": str(self.hwmon),
                            "fan_control_apply_now": False,
                            **extra_vars,
                        },
                        "tasks": tasks,
                    }
                ]
            )
        )
        result = run_playbook(
            playbook, cwd=ROOT, env=ansible_test_environment(self.work)
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode == 0, expect_success, output)
        return output

    def rule_lines(self):
        return [
            line.strip()
            for line in self.rule.read_text().splitlines()
            if line.strip() and not line.startswith("#")
        ]

    def test_rule_writes_the_points_then_smart_fan_mode(self):
        self.run_role(fan_control_chips=CHIPS, fan_control_modules=["nct6775"])
        lines = self.rule_lines()
        self.assertEqual(
            lines[0],
            'ACTION=="add", SUBSYSTEM=="hwmon", ATTR{name}=="nct6798", \\',
        )
        self.assertEqual(lines[1], 'ATTR{pwm2_auto_point1_temp}="30000", \\')
        # 20 % of 255 rounds to 51; the last point is full speed.
        self.assertEqual(lines[2], 'ATTR{pwm2_auto_point1_pwm}="51", \\')
        self.assertIn('ATTR{pwm3_auto_point1_pwm}="77", \\', lines)
        self.assertEqual(lines[10], 'ATTR{pwm2_auto_point5_pwm}="255", \\')
        self.assertEqual(lines[11], 'ATTR{pwm2_enable}="5"')
        self.assertIn('ATTR{pwm3_enable}="5"', lines)
        self.assertEqual(
            [
                line
                for line in self.modules.read_text().splitlines()
                if not line.startswith("#")
            ],
            ["nct6775"],
        )

    def test_resume_unit_replays_the_chip_once(self):
        self.run_role(fan_control_chips=CHIPS, fan_control_modules=["nct6775"])
        unit = self.unit.read_text()
        self.assertEqual(
            [line for line in unit.splitlines() if line.startswith("ExecStart=")],
            [
                "ExecStart=/usr/bin/udevadm trigger --action=add --settle"
                " --subsystem-match=hwmon --attr-match=name=nct6798"
            ],
        )
        self.assertIn("WantedBy=suspend.target hibernate.target", unit)
        self.assertIn("After=suspend.target hibernate.target", unit)

    def test_second_run_changes_nothing(self):
        self.run_role(fan_control_chips=CHIPS, fan_control_modules=["nct6775"])
        output = self.run_role(fan_control_chips=CHIPS, fan_control_modules=["nct6775"])
        self.assertIn("changed=0", output)

    def test_empty_configuration_removes_the_files(self):
        self.rule.write_text("old\n")
        self.modules.write_text("nct6775\n")
        self.unit.write_text("[Unit]\n")
        self.run_role()
        self.assertFalse(self.unit.exists())
        self.assertFalse(self.rule.exists())
        self.assertFalse(self.modules.exists())

    def test_rejects_falling_temperatures(self):
        curve = copy.deepcopy(CURVE)
        curve[2]["temp"] = 40
        output = self.run_role(False, fan_control_chips=chips_with_curve(curve))
        self.assertIn("temperatures must rise", output)
        self.assertFalse(self.rule.exists())

    def test_rejects_falling_duty_cycles(self):
        curve = copy.deepcopy(CURVE)
        curve[3]["pwm"] = 30
        output = self.run_role(False, fan_control_chips=chips_with_curve(curve))
        self.assertIn("duty cycles must not fall", output)

    def test_rejects_a_curve_that_does_not_end_at_full_speed(self):
        curve = copy.deepcopy(CURVE)
        curve[4]["pwm"] = 90
        output = self.run_role(False, fan_control_chips=chips_with_curve(curve))
        self.assertIn("the last point must be 100 %", output)

    def test_rejects_a_channel_listed_twice(self):
        chips = copy.deepcopy(CHIPS)
        chips[0]["channels"][1]["pwm"] = 2
        output = self.run_role(False, fan_control_chips=chips)
        self.assertIn("a pwm channel is listed twice", output)

    def test_live_apply_stops_when_the_chip_is_missing(self):
        self.add_chip(0, "k10temp", points=0)
        output = self.run_role(
            False, fan_control_chips=CHIPS, fan_control_apply_now=True
        )
        self.assertIn("must appear once", output)
        self.assertNotIn("TASK [Write the fan curves]", output)

    def test_live_apply_stops_when_the_chip_appears_twice(self):
        self.add_chip(0, "nct6798")
        self.add_chip(1, "nct6798")
        output = self.run_role(
            False, fan_control_chips=CHIPS, fan_control_apply_now=True
        )
        self.assertIn("must appear once", output)

    def test_live_apply_skips_a_device_without_a_name(self):
        (self.hwmon / "hwmon0").mkdir(parents=True)
        self.add_chip(1, "nct6798", points=7)
        output = self.run_role(
            False, fan_control_chips=CHIPS, fan_control_apply_now=True
        )
        self.assertIn("has 7 curve points", output)

    def test_live_apply_stops_on_a_point_count_mismatch(self):
        self.add_chip(3, "nct6798", points=7)
        output = self.run_role(
            False, fan_control_chips=CHIPS, fan_control_apply_now=True
        )
        self.assertIn("has 7 curve points, the curve lists 5", output)
        self.assertNotIn("TASK [Write the fan curves]", output)


if __name__ == "__main__":
    unittest.main()
