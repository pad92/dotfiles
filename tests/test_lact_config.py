"""Validate LACT discovery and migration without machine-specific identifiers."""

import os
import shutil
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from typing import ClassVar
from unittest import mock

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
FIXTURES = Path(__file__).parent / "fixtures/lact_pp_power_profile_mode"
GPU = "1002:73BF-1002:0E3A-0000:03:00.0"
# The fallback level of each role profile, for a GPU without the power
# profile modes the role names.
FALLBACKS = {
    "Auto": {"performance_level": "auto"},
    "Adaptive": {"performance_level": "auto"},
    "PreferMaximumPerformance": {"performance_level": "high"},
}


def mode_file(card: str) -> str:
    return (FIXTURES / f"{card}.txt").read_text(encoding="utf-8")


def resolved(existing, card=None, profiles=None):
    """Run the filter for one AMD GPU whose sysfs file is a real snapshot."""
    modes = {} if card is None else {GPU: mode_file(card)}
    return LACT.lact_config(
        existing,
        [GPU],
        [GPU],
        ROLE_PROFILES if profiles is None else profiles,
        amd_power_profile_modes=modes,
    )


def gpu_settings(config):
    return {name: p["gpus"][GPU] for name, p in config["profiles"].items()}


class PowerProfileModeParsingTests(unittest.TestCase):
    """The kernel lists only the modes a GPU supports, with global indexes."""

    def test_real_snapshots_give_mode_names_and_indexes(self):
        common = {
            "BOOTUP_DEFAULT": 0,
            "3D_FULL_SCREEN": 1,
            "POWER_SAVING": 2,
            "VIDEO": 3,
            "VR": 4,
            "COMPUTE": 5,
            "CUSTOM": 6,
        }
        expected = {
            "rx580": common,
            "vega56": common,
            # Padded with NUL bytes and followed by per-clock tables.
            "rx6900xt": common,
            "rx7900xtx": {**common, "WINDOW_3D": 7},
            # The Steam Deck APU has neither BOOTUP_DEFAULT nor POWER_SAVING.
            "vangogh": {
                "3D_FULL_SCREEN": 1,
                "VIDEO": 3,
                "VR": 4,
                "COMPUTE": 5,
                "CUSTOM": 6,
                "CAPPED": 8,
                "UNCAPPED": 9,
            },
        }
        for card, modes in expected.items():
            with self.subTest(card=card):
                self.assertEqual(LACT.lact_power_profile_modes(mode_file(card)), modes)

    def test_unreadable_or_ambiguous_content_gives_no_mode(self):
        for text in [
            "",
            "\x00" * 64,
            "garbage\n",
            " 0 BOOTUP_DEFAULT*:\n 1 BOOTUP_DEFAULT :\n",
        ]:
            with self.subTest(text=text):
                self.assertEqual(LACT.lact_power_profile_modes(text), {})

    def test_pci_slot_comes_from_the_lact_identifier(self):
        self.assertEqual(LACT.lact_pci_slot(GPU), "0000:03:00.0")
        # sysfs names PCI devices in lower case.
        self.assertEqual(
            LACT.lact_pci_slot("1002:73BF-1002:0E3A-0000:0A:1F.0"), "0000:0a:1f.0"
        )
        for gpu in [
            "GPU-Ab",
            "1002:73BF-1002:0E3A-../../etc",
            "",
            None,
            "1002:73BF-1002:0E3A-0000:03:00.8",
        ]:
            with self.subTest(gpu=gpu):
                self.assertEqual(LACT.lact_pci_slot(gpu), "")


class PowerProfileModeResolutionTests(unittest.TestCase):
    def test_role_defaults_name_modes_with_a_safe_fallback(self):
        self.assertEqual(
            {name: p["power_profile_mode"] for name, p in ROLE_PROFILES.items()},
            {
                "Auto": "BOOTUP_DEFAULT",
                "Adaptive": "POWER_SAVING",
                "PreferMaximumPerformance": "3D_FULL_SCREEN",
            },
        )
        self.assertEqual(
            {name: p["fallback"] for name, p in ROLE_PROFILES.items()}, FALLBACKS
        )

    def test_indexes_come_from_the_gpu_file(self):
        for card in ["rx580", "vega56", "rx6900xt", "rx7900xtx"]:
            with self.subTest(card=card):
                self.assertEqual(
                    gpu_settings(resolved({}, card)),
                    {
                        "Auto": {
                            "performance_level": "manual",
                            "power_profile_mode_index": 0,
                        },
                        "Adaptive": {
                            "performance_level": "manual",
                            "power_profile_mode_index": 2,
                        },
                        "PreferMaximumPerformance": {
                            "performance_level": "manual",
                            "power_profile_mode_index": 1,
                        },
                    },
                )

    def test_index_follows_the_name_not_a_fixed_number(self):
        profiles = {
            "Auto": {"performance_level": "manual", "power_profile_mode": "WINDOW_3D"}
        }
        self.assertEqual(
            resolved({}, "rx7900xtx", profiles)["profiles"]["Auto"]["gpus"][GPU],
            {"performance_level": "manual", "power_profile_mode_index": 7},
        )

    def test_a_missing_mode_switches_every_profile_to_its_fallback(self):
        # vangogh has 3D_FULL_SCREEN, but mixing modes and no modes would leave
        # LACT on the last applied mode, so the whole GPU falls back.
        for card in ["vangogh", None]:
            with self.subTest(card=card):
                self.assertEqual(gpu_settings(resolved({}, card)), FALLBACKS)

    # The warning names the real cause: a file the role could not read is not
    # a GPU without the mode.
    def test_the_fallback_warning_names_its_cause(self):
        for card, expected in [
            (None, "Could not read pp_power_profile_mode"),
            ("vangogh", "does not offer the power profile modes"),
        ]:
            with self.subTest(card=card), mock.patch.object(LACT, "Display") as display:
                resolved({}, card)
                (message,), _ = display.return_value.warning.call_args
                self.assertIn(expected, message)

    def test_fallback_defaults_to_the_automatic_level(self):
        profiles = {
            "Auto": {
                "performance_level": "manual",
                "power_profile_mode": "BOOTUP_DEFAULT",
            }
        }
        self.assertEqual(
            resolved({}, "vangogh", profiles)["profiles"]["Auto"]["gpus"][GPU],
            {"performance_level": "auto"},
        )

    def test_mode_keys_never_reach_the_lact_file(self):
        for card in ["rx6900xt", "vangogh"]:
            for settings in gpu_settings(resolved({}, card)).values():
                self.assertFalse({"power_profile_mode", "fallback"} & set(settings))

    def test_invalid_mode_settings_are_rejected(self):
        for settings in [
            {"power_profile_mode": 1},
            {"power_profile_mode": "VR", "fallback": "auto"},
            {"power_profile_mode": "VR", "fallback": {"power_profile_mode": "VIDEO"}},
        ]:
            with (
                self.subTest(settings=settings),
                self.assertRaises(LACT.AnsibleFilterError),
            ):
                resolved({}, "rx6900xt", {"Auto": settings})
        with self.assertRaises(LACT.AnsibleFilterError):
            LACT.lact_config(
                {}, [GPU], [GPU], ROLE_PROFILES, amd_power_profile_modes=[]
            )


class PowerProfileModeMigrationTests(unittest.TestCase):
    FANS: ClassVar[dict] = {
        "fan_control_enabled": True,
        "fan_control_settings": {"curve": {50: 0.2}},
    }

    def existing(self, entries):
        return {
            "version": 7,
            "profiles": {
                name: {"gpus": {GPU: {**entry, **self.FANS}}}
                for name, entry in entries.items()
            },
            "current_profile": "Auto",
        }

    def test_role_written_values_follow_the_gpu_and_keep_fans(self):
        modes = {
            "Auto": {"performance_level": "manual", "power_profile_mode_index": 0},
            "Adaptive": {"performance_level": "manual", "power_profile_mode_index": 2},
            "PreferMaximumPerformance": {
                "performance_level": "manual",
                "power_profile_mode_index": 1,
            },
        }
        # The resolved modes and the fallback are what the role writes.
        for origin, entries, card, target in [
            ("fallback", FALLBACKS, "rx6900xt", modes),
            ("fallback", FALLBACKS, "vangogh", FALLBACKS),
            ("modes", modes, "rx6900xt", modes),
        ]:
            with self.subTest(origin=origin, card=card):
                result = resolved(self.existing(entries), card)
                self.assertEqual(
                    gpu_settings(result),
                    {name: {**value, **self.FANS} for name, value in target.items()},
                )
                # A second run changes nothing.
                self.assertEqual(resolved(result, card), result)

    def test_user_choices_are_kept(self):
        entries = {
            "Auto": {"performance_level": "low"},
            "Adaptive": {"performance_level": "manual", "power_profile_mode_index": 5},
            "PreferMaximumPerformance": {
                "performance_level": "high",
                "power_profile_mode_index": 1,
            },
        }
        existing = self.existing(entries)
        untouched = deepcopy(existing)
        for card in ["rx6900xt", "vangogh"]:
            with self.subTest(card=card):
                self.assertEqual(resolved(existing, card), untouched)


class LactConfigTests(unittest.TestCase):
    def test_nvidia_entries_keep_their_settings(self):
        existing = {
            "version": 7,
            "profiles": {
                "Adaptive": {"gpus": {"GPU-N": {"power_mizer_mode": "Adaptive"}}}
            },
            "current_profile": "Adaptive",
        }
        result = LACT.lact_config(
            existing,
            ["GPU-A", "GPU-N"],
            ["GPU-A"],
            ROLE_PROFILES,
            ["GPU-N"],
            {"Adaptive": {"power_mizer_mode": "Prefer"}},
        )
        self.assertEqual(
            result["profiles"]["Adaptive"]["gpus"]["GPU-N"],
            {"power_mizer_mode": "Adaptive"},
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

    def test_existing_profiles_fans_and_selection_are_kept(self):
        original = {
            "version": 7,
            "daemon": {"admin_group": "custom-group"},
            "gpus": {"GPU-Ab": {"power_cap": 100}},
            "profiles": {
                "Custom": {
                    "gpus": {
                        "GPU-Ab": {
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
        self.assertEqual(result["gpus"]["GPU-Ab"], original["gpus"]["GPU-Ab"])
        self.assertEqual(
            result["profiles"]["Custom"]["gpus"]["GPU-Ab"],
            original["profiles"]["Custom"]["gpus"]["GPU-Ab"],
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

    # A replaced card, or an ID that LACT does not list as written, is refused
    # rather than given to another GPU.
    def test_unknown_gpu_settings_are_not_reassigned(self):
        for gpus in [{"old-device": {}}, {"gpu-ab": {}}]:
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
            with (
                self.subTest(config=config),
                self.assertRaises(LACT.AnsibleFilterError),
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
                "#!/bin/sh\nif [ \"$*\" = 'cli list' ]; then\n"
                f"  echo '0: {GPU} (Test AMD) [Dedicated]'\n"
                f"elif [ \"$*\" = 'cli --gpu-id {GPU} info' ]; then\n"
                "  echo 'Driver Used: amdgpu'\nelse\n  exit 1\nfi\n"
            )
            lact.chmod(0o755)
            config = work / "etc/lact/config.yaml"
            config.parent.mkdir(parents=True)
            original = {
                "version": 7,
                "profiles": {"Auto": {"gpus": {GPU: {"performance_level": "auto"}}}},
                "current_profile": "Auto",
            }
            config.write_text(yaml.safe_dump(original))
            sysfs = work / "sys/bus/pci/devices"
            device = sysfs / LACT.lact_pci_slot(GPU)
            device.mkdir(parents=True)
            (device / "pp_power_profile_mode").write_bytes(
                (FIXTURES / "rx6900xt.txt").read_bytes()
            )
            play = [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "environment": {"PATH": f"{binary}:{os.environ['PATH']}"},
                    "vars": {
                        "lact_config_path": str(config),
                        "lact_sysfs_pci_root": str(sysfs),
                    },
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
            # The index comes from the GPU's sysfs file, read by the role.
            self.assertEqual(
                migrated["profiles"]["Adaptive"]["gpus"][GPU],
                {"performance_level": "manual", "power_profile_mode_index": 2},
            )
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
