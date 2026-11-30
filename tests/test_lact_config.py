"""Validate LACT discovery and migration without machine-specific identifiers."""

import os
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path

import yaml
from ansible_test_environment import load_module, ROOT, run_playbook

LACT = load_module("lact_filters", ROOT / "ansible/filter_plugins/lact.py")
PROFILES = {
    "Auto": {"performance_level": "auto"},
    "Adaptive": {"performance_level": "auto"},
    "PreferMaximumPerformance": {"performance_level": "high"},
}


ROLE_PROFILES = yaml.safe_load(
    (ROOT / "ansible/roles/lact/defaults/main.yml").read_text(encoding="utf-8")
)["lact_profiles"]


class LactConfigTests(unittest.TestCase):
    def test_previous_amd_defaults_move_to_power_profile_modes(self):
        fans = {
            "fan_control_enabled": True,
            "fan_control_settings": {"curve": {50: 0.2}},
        }
        existing = {
            "version": 7,
            "profiles": {
                "Auto": {"gpus": {"GPU-A": {"performance_level": "auto", **fans}}},
                "Adaptive": {"gpus": {"GPU-A": {"performance_level": "auto", **fans}}},
                "PreferMaximumPerformance": {
                    "gpus": {"GPU-A": {"performance_level": "high", **fans}}
                },
            },
            "current_profile": "Auto",
        }
        result = LACT.lact_config(existing, ["GPU-A"], ["GPU-A"], ROLE_PROFILES)
        gpus = {name: p["gpus"]["GPU-A"] for name, p in result["profiles"].items()}
        self.assertEqual(
            gpus["Auto"],
            {"performance_level": "manual", "power_profile_mode_index": 0, **fans},
        )
        self.assertEqual(
            gpus["Adaptive"],
            {"performance_level": "manual", "power_profile_mode_index": 2, **fans},
        )
        self.assertEqual(
            gpus["PreferMaximumPerformance"],
            {"performance_level": "manual", "power_profile_mode_index": 1, **fans},
        )
        # A second run changes nothing.
        self.assertEqual(
            LACT.lact_config(result, ["GPU-A"], ["GPU-A"], ROLE_PROFILES), result
        )

    def test_customized_or_nvidia_entries_keep_their_settings(self):
        existing = {
            "version": 7,
            "profiles": {
                "Adaptive": {
                    "gpus": {
                        "GPU-A": {"performance_level": "low"},
                        "GPU-N": {"power_mizer_mode": "Adaptive"},
                    }
                },
                "PreferMaximumPerformance": {
                    "gpus": {
                        "GPU-A": {
                            "performance_level": "high",
                            "power_profile_mode_index": 5,
                        }
                    }
                },
            },
            "current_profile": "Adaptive",
        }
        untouched = deepcopy(existing)
        result = LACT.lact_config(
            existing,
            ["GPU-A", "GPU-N"],
            ["GPU-A"],
            ROLE_PROFILES,
            ["GPU-N"],
            {"Adaptive": {"power_mizer_mode": "Adaptive"}},
        )
        for name, profile in untouched["profiles"].items():
            for gpu, settings in profile["gpus"].items():
                self.assertEqual(result["profiles"][name]["gpus"][gpu], settings)

    def test_role_defaults_use_amd_power_profile_modes(self):
        # Auto names its mode too: LACT keeps the previous one otherwise.
        self.assertEqual(
            ROLE_PROFILES["Auto"],
            {"performance_level": "manual", "power_profile_mode_index": 0},
        )
        self.assertEqual(
            ROLE_PROFILES["Adaptive"],
            {"performance_level": "manual", "power_profile_mode_index": 2},
        )
        self.assertEqual(
            ROLE_PROFILES["PreferMaximumPerformance"],
            {"performance_level": "manual", "power_profile_mode_index": 1},
        )

    def test_discovery_keeps_exact_case_and_multiple_devices(self):
        self.assertEqual(
            LACT.lact_gpu_ids(
                "0: GPU-Ab (Test AMD) [Dedicated]\n1: GPU-Cd (Other GPU)\n"
            ),
            ["GPU-Ab", "GPU-Cd"],
        )
        for listing in ["unexpected output", "0: gpu-a (Test)\n1: GPU-A (Duplicate)"]:
            with self.assertRaises(LACT.AnsibleFilterError):
                LACT.lact_gpu_ids(listing)

    def test_migration_preserves_profiles_fans_and_selection(self):
        original = {
            "version": 7,
            "daemon": {"admin_group": "custom-group"},
            "gpus": {"gpu-ab": {"power_cap": 100}},
            "profiles": {
                "Custom": {
                    "gpus": {
                        "gpu-ab": {
                            "fan_control_enabled": True,
                            "fan_control_settings": {"curve": {50: 0.2}},
                        }
                    }
                }
            },
            "current_profile": "Custom",
            "auto_switch_profiles": True,
        }
        untouched = deepcopy(original)
        result = LACT.lact_config(original, ["GPU-Ab"], ["GPU-Ab"], PROFILES)
        self.assertEqual(original, untouched)
        self.assertEqual(result["daemon"], original["daemon"])
        self.assertEqual(result["current_profile"], "Custom")
        self.assertTrue(result["auto_switch_profiles"])
        self.assertEqual(result["gpus"]["GPU-Ab"], original["gpus"]["gpu-ab"])
        self.assertEqual(
            result["profiles"]["Custom"]["gpus"]["GPU-Ab"],
            original["profiles"]["Custom"]["gpus"]["gpu-ab"],
        )
        self.assertEqual(
            LACT.lact_config(result, ["GPU-Ab"], ["GPU-Ab"], PROFILES), result
        )

    def test_new_profiles_only_target_supported_gpus_without_fan_overrides(self):
        result = LACT.lact_config({}, ["GPU-Ab", "GPU-Cd"], ["GPU-Ab"], PROFILES)
        self.assertEqual(result["current_profile"], "Auto")
        for name, profile in result["profiles"].items():
            self.assertEqual(profile["gpus"], {"GPU-Ab": PROFILES[name]})

    def test_custom_profile_names_work_on_first_install(self):
        profiles = {"Quiet": {"performance_level": "auto"}}
        result = LACT.lact_config({}, ["GPU-Ab"], ["GPU-Ab"], profiles)
        self.assertEqual(result["current_profile"], "Quiet")

    def test_empty_profile_defaults_keep_default_mode(self):
        result = LACT.lact_config({}, ["GPU-Ab"], ["GPU-Ab"], {})
        self.assertIsNone(result["current_profile"])

    def test_unknown_or_duplicate_gpu_settings_are_not_reassigned(self):
        for gpus in [{"old-device": {}}, {"gpu-ab": {}, "GPU-Ab": {}}]:
            with self.assertRaises(LACT.AnsibleFilterError):
                LACT.lact_config({"gpus": gpus}, ["GPU-Ab"], ["GPU-Ab"], PROFILES)

    def test_invalid_configs_fail_before_writing(self):
        for config in [
            None,
            [],
            {"version": 99},
            {"profiles": []},
            {"gpus": []},
            {"profiles": {"bad": []}},
            {"current_profile": "missing"},
        ]:
            with self.subTest(config=config), self.assertRaises(
                LACT.AnsibleFilterError
            ):
                LACT.lact_config(config, ["GPU-Ab"], ["GPU-Ab"], PROFILES)
        with self.assertRaises(LACT.AnsibleFilterError):
            LACT.lact_config({}, [], [], PROFILES)


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class LactDeploymentTests(unittest.TestCase):
    def test_tag_migrates_with_backup_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            work = Path(temporary)
            role = work / "lact"
            shutil.copytree(ROOT / "ansible/roles/lact", role)
            tasks = yaml.safe_load((role / "tasks/main.yml").read_text())
            tasks[0] = {
                "name": "Provide isolated service facts",
                "ansible.builtin.set_fact": {
                    "ansible_facts": {"services": {"lactd.service": {}}}
                },
            }
            tasks[1]["block"][0] = {
                "name": "Simulate running LACT",
                "ansible.builtin.debug": {"msg": "running"},
            }
            for task in tasks[1]["block"][-1]["block"]:
                for module in ["ansible.builtin.file", "ansible.builtin.copy"]:
                    if module in task:
                        task[module].pop("owner", None)
                        task[module].pop("group", None)
            (role / "tasks/main.yml").write_text(yaml.safe_dump(tasks))
            (role / "handlers/main.yml").write_text(
                yaml.safe_dump(
                    [
                        {
                            "name": "Restart LACT",
                            "ansible.builtin.debug": {"msg": "restart observed"},
                        }
                    ]
                )
            )
            binary = work / "bin"
            binary.mkdir()
            lact = binary / "lact"
            lact.write_text(
                "#!/bin/sh\nif [ \"$*\" = 'cli list' ]; then\n  echo '0: GPU-Ab (Test AMD) [Dedicated]'\nelif [ \"$*\" = 'cli --gpu-id GPU-Ab info' ]; then\n  echo 'Driver Used: amdgpu'\nelse\n  exit 1\nfi\n"
            )
            lact.chmod(0o755)
            config = work / "etc/lact/config.yaml"
            config.parent.mkdir(parents=True)
            original = {
                "version": 7,
                "profiles": {
                    "Balance": {"gpus": {"gpu-ab": {"performance_level": "auto"}}}
                },
                "current_profile": "Balance",
            }
            config.write_text(yaml.safe_dump(original))
            play = [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "environment": {"PATH": f"{binary}:{os.environ['PATH']}"},
                    "vars": {"lact_config_path": str(config)},
                    "tasks": [
                        {
                            "ansible.builtin.import_role": {
                                "name": str(role),
                                "tasks_from": "main",
                            },
                            "tags": ["lact"],
                        }
                    ],
                }
            ]
            playbook = work / "play.yml"
            playbook.write_text(yaml.safe_dump(play))
            # CI may ignore the repository config in a world-writable checkout.
            ansible_config = work / "ansible.cfg"
            ansible_config.write_text("[defaults]\n")

            def run(*arguments, expected_success=True):
                result = run_playbook(
                    playbook,
                    "--tags",
                    "lact",
                    *arguments,
                    cwd=ROOT,
                    env={
                        **os.environ,
                        "ANSIBLE_CONFIG": str(ansible_config),
                        "ANSIBLE_FILTER_PLUGINS": str(ROOT / "ansible/filter_plugins"),
                        "ANSIBLE_LOCAL_TEMP": str(work / "tmp"),
                        "ANSIBLE_DEPRECATION_WARNINGS": "True",
                    },
                )
                # Deep-copying lazy containers rebuilt the templar's plugin
                # loaders, which warned about aliases.
                self.assertNotIn("PluginLoader with aliases", result.stderr)
                if expected_success:
                    self.assertEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                else:
                    self.assertNotEqual(
                        result.returncode, 0, result.stdout + result.stderr
                    )
                return result.stdout + result.stderr

            run("--check")
            self.assertEqual(yaml.safe_load(config.read_text()), original)
            self.assertFalse(list(config.parent.glob("config.yaml.*~")))
            output = run()
            self.assertIn("restart observed", output)
            migrated = yaml.safe_load(config.read_text())
            self.assertIn("GPU-Ab", migrated["profiles"]["Auto"]["gpus"])
            backups = list(config.parent.glob("config.yaml.*~"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(yaml.safe_load(backups[0].read_text()), original)
            output = run()
            self.assertRegex(output, r"changed=0\b")
            self.assertNotIn("restart observed", output)

            # A system configuration managed through a link must not be replaced.
            linked = work / "external-config.yaml"
            config.rename(linked)
            config.symlink_to(linked)
            original_linked = linked.read_bytes()
            output = run(expected_success=False)
            self.assertIn("regular file", output)
            self.assertTrue(config.is_symlink())
            self.assertEqual(linked.read_bytes(), original_linked)
