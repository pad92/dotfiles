import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import (
    load_module,
    ROOT,
    ansible_test_environment,
    run_playbook,
)

FILTER_PATH = ROOT / "ansible/filter_plugins/dotfiles.py"
FILTERS = load_module("dotfiles_filters", FILTER_PATH)


class PackageStateTests(unittest.TestCase):
    def test_package_groups_use_explicit_then_host_then_fact_defaults(self):
        host_groups = ["01_base", "12_containers_docker"]
        defaults = ["01_base", "03_gtk", "09_nvidia_modern"]
        self.assertEqual(
            FILTERS.select_package_groups(None, host_groups, defaults), host_groups
        )
        self.assertEqual(FILTERS.select_package_groups([], host_groups, defaults), [])
        # An empty host list is a choice, not a missing one.
        self.assertEqual(FILTERS.select_package_groups(None, [], defaults), [])
        self.assertEqual(FILTERS.select_package_groups(None, None, defaults), defaults)

    def test_valid_state_is_normalized(self):
        state = FILTERS.parse_package_state_json(
            json.dumps(
                {
                    "version": 1,
                    "selected_groups": ["03_gtk", "01_base", "01_base"],
                    "owned_packages": ["vim", "git", "vim"],
                }
            )
        )
        self.assertEqual(state["selected_groups"], ["01_base", "03_gtk"])
        self.assertEqual(state["owned_packages"], ["git", "vim"])

    def test_invalid_state_fails_closed(self):
        for content in (
            "not json",
            "[]",
            '{"version":2}',
            '{"version":1,"selected_groups":["bad group"],"owned_packages":[]}',
        ):
            with self.subTest(content=content):
                self.assertIsNone(FILTERS.parse_package_state_json(content))

    def test_only_previously_owned_unselected_packages_are_removable(self):
        result = FILTERS.package_removal_candidates(
            ["git", "vim", "old", "linux-custom"],
            ["git"],
            ["git", "vim", "old", "linux-custom"],
        )
        self.assertEqual(result, ["old", "vim"])

    def test_default_protection_keeps_nautilus_out_of_reconciles(self):
        # nautilus left the package lists, but GNOME's portal requires it:
        # as a candidate, pacman refuses the transaction and every removal of
        # the reconcile is skipped.
        defaults = yaml.safe_load(
            (ROOT / "ansible/roles/packages/defaults/main.yml").read_text()
        )
        groups = yaml.safe_load(
            (ROOT / "ansible/roles/packages/vars/archlinux.yml").read_text()
        )["packages_family_groups"]["Archlinux"]
        desired = sorted({name for names in groups.values() for name in names})
        self.assertNotIn("nautilus", desired)
        result = FILTERS.package_removal_candidates(
            ["nautilus", "old"],
            desired,
            ["nautilus", "old"],
            defaults["packages_protected"],
        )
        self.assertEqual(result, ["old"])

    def test_removal_transaction_must_be_safe(self):
        self.assertTrue(FILTERS.safe_removal_preview(["old", "dependency"], ["git"]))
        self.assertFalse(FILTERS.safe_removal_preview(["old", "git"], ["git"]))
        self.assertFalse(FILTERS.safe_removal_preview(["old", "pacman"], []))
        self.assertFalse(FILTERS.safe_removal_preview([], []))


class GraphicsDetectionTests(unittest.TestCase):
    def test_detects_hybrid_controllers(self):
        pci = """00:02.0 VGA compatible controller [0300]: Intel TigerLake [8086:9a49]
01:00.0 3D controller [0302]: NVIDIA GeForce RTX 3070 [10de:2484]
"""
        self.assertEqual(
            FILTERS.detect_graphics_groups(pci),
            ["08_intel_modern", "09_nvidia_modern"],
        )

    def test_unknown_controller_makes_detection_incomplete(self):
        pci = "00:02.0 VGA compatible controller [0300]: Intel TigerLake [8086:9a49]\n"
        pci += "01:00.0 3D controller [0302]: Unknown GPU [10de:9999]\n"
        self.assertEqual(FILTERS.detect_graphics_groups(pci), [])

    def test_sysfs_fallback_identifies_only_all_amd_controllers(self):
        devices = [
            {"class": "0x030000", "vendor": "0x1002", "device": "0x73bf"},
            {"class": "0x020000", "vendor": "0x8086", "device": "0x1234"},
        ]
        self.assertEqual(FILTERS.detect_sysfs_graphics_groups(devices), ["08_amd"])
        devices.append({"class": "0x030200", "vendor": "0x10de", "device": "0x1234"})
        self.assertEqual(FILTERS.detect_sysfs_graphics_groups(devices), [])


class InstallerTargetTests(unittest.TestCase):
    def test_forwards_arguments_to_ansible_playbook(self):
        with tempfile.TemporaryDirectory() as temporary:
            bin_dir = Path(temporary)
            capture = bin_dir / "arguments"
            mock = bin_dir / "ansible-playbook"
            mock.write_text(
                '#!/bin/sh\nprintf \'%s\\n\' "$ANSIBLE_CONFIG" "$@" > "$CAPTURE"\n'
            )
            mock.chmod(0o755)
            env = os.environ.copy()
            env.update(
                {
                    "PATH": f"{bin_dir}:{env['PATH']}",
                    "CAPTURE": str(capture),
                }
            )
            result = subprocess.run(
                [
                    "make",
                    "--no-print-directory",
                    "install",
                    f"ANSIBLE_PLAYBOOK={mock}",
                    # Ignore a developer's local .vault so the result is stable.
                    f"DOTFILES_VAULT_PASSWORD_FILE={bin_dir / 'missing-vault'}",
                    "ANSIBLE_ARGS=--check -e packages_action=plan",
                    "HOST=PadsP5560",
                ],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            lines = capture.read_text().splitlines()
            self.assertEqual(lines[0], str(ROOT / "ansible.cfg"))
            self.assertEqual(lines[1], str(ROOT / "ansible/site.yml"))
            # The playbook targets one inventory host over SSH.
            self.assertEqual(
                lines[2:],
                ["--limit", "PadsP5560", "--check", "-e", "packages_action=plan"],
            )

    @staticmethod
    def dry_run(*arguments):
        return subprocess.run(
            ["make", "--no-print-directory", "-n", *arguments, "HOST=PadsP5560"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_run_variables_become_playbook_options(self):
        result = self.dry_run(
            "check",
            "TAGS=dotfiles,gpu",
            "SKIP_TAGS=obs",
            "BECOME_PASS=1",
            "ANSIBLE_ARGS=-e x=1",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # ANSIBLE_ARGS comes last so it can add to or override the rest.
        self.assertRegex(
            result.stdout,
            r'ansible/site\.yml" --limit "PadsP5560" --tags "dotfiles,gpu" '
            r'--skip-tags "obs" --ask-become-pass --check -e x=1\s*$',
        )

    def test_targets_add_their_own_option(self):
        for target, option in [
            ("deploy", None),
            ("install", None),
            ("plan", "-e packages_action=plan"),
            ("tags", "--list-tags"),
            ("tasks", "--list-tasks"),
        ]:
            with self.subTest(target=target):
                result = self.dry_run(target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('ansible/site.yml" --limit "PadsP5560"', result.stdout)
                self.assertNotIn("--tags", result.stdout)
                self.assertNotIn("--check", result.stdout)
                if option:
                    self.assertIn(option, result.stdout)

    def test_listing_targets_never_ask_for_the_sudo_password(self):
        for target in ["tags", "tasks"]:
            with self.subTest(target=target):
                result = self.dry_run(target, "TAGS=dotfiles", "BECOME_PASS=1")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--tags "dotfiles"', result.stdout)
                self.assertNotIn("--ask-become-pass", result.stdout)

    # The plan stops at a packages task: a tag selection that skips it would
    # let the following roles, such as dotfiles, change the host.
    def test_plan_refuses_a_tag_selection(self):
        for variable in ["TAGS=dotfiles", "SKIP_TAGS=packages"]:
            with self.subTest(variable=variable):
                result = self.dry_run("plan", variable)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("ansible-playbook", result.stdout)
                self.assertIn("make plan takes no TAGS or SKIP_TAGS", result.stderr)

    def test_install_obs_always_runs_the_obs_profile(self):
        for arguments in [
            ("install-obs",),
            ("install-obs", "TAGS=dotfiles", "SKIP_TAGS=obs_config"),
        ]:
            with self.subTest(arguments=arguments):
                result = self.dry_run(*arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('ansible/site.yml" --limit', result.stdout)
                self.assertIn('--tags "obs"', result.stdout)
                self.assertNotIn("--skip-tags", result.stdout)

    def test_install_obs_runs_after_another_playbook_run(self):
        for first in ["deploy", "install"]:
            with self.subTest(first=first):
                result = self.dry_run(first, "install-obs")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count('ansible/site.yml" --limit'), 2)
                self.assertEqual(result.stdout.count('--tags "obs"'), 1)

    def test_galaxy_installs_pinned_collections_with_or_without_force(self):
        for target, forced in [("galaxy", False), ("galaxy-force", True)]:
            with self.subTest(target=target):
                result = self.dry_run(target)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(
                    f'collection install -r "{ROOT}/ansible/requirements.yml" '
                    f'-p "{ROOT}/.ansible/collections"',
                    result.stdout,
                )
                self.assertEqual("--force" in result.stdout, forced)

    def test_unknown_playbook_is_refused(self):
        result = self.dry_run("deploy", "PLAYBOOK=backup")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("PLAYBOOK=backup is not one of: site", result.stderr)
        # Several playbooks at once would build a path such as "site obs.yml",
        # and % is a wildcard for $(filter), not a playbook name. obs is no
        # longer a playbook: it is the obs tag of site.yml.
        for playbook in ["site obs", "obs", "", "%", "s%"]:
            with self.subTest(playbook=playbook):
                result = self.dry_run("deploy", f"PLAYBOOK={playbook}")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("is not one of: site", result.stderr)
        # Targets that do not run a playbook stay usable.
        self.assertEqual(self.dry_run("help", "PLAYBOOK=backup").returncode, 0)

    # tasks/target.yml compares the short hostname fact with the host name.
    def test_default_host_is_the_short_hostname(self):
        with tempfile.TemporaryDirectory() as temporary:
            bin_dir = Path(temporary)
            uname = bin_dir / "uname"
            uname.write_text("#!/bin/sh\necho PadsTower.example.lan\n")
            uname.chmod(0o755)
            env = os.environ.copy()
            env["PATH"] = f"{bin_dir}:{env['PATH']}"
            result = subprocess.run(
                ["make", "--no-print-directory", "-n", "install"],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--limit "PadsTower"', result.stdout)


class MitogenTargetTests(unittest.TestCase):
    """The Makefile turns Mitogen on only where Ansible can load it."""

    MITOGEN_VARIABLES = (
        "ANSIBLE_STRATEGY_PLUGINS=",
        "ANSIBLE_STRATEGY=mitogen_linear",
        "ANSIBLE_SUDO_EXE=sudo",
    )

    def dry_run(self, *arguments, mitogen_installed):
        with tempfile.TemporaryDirectory() as temporary:
            site = Path(temporary)
            if mitogen_installed:
                strategy = site / "ansible_mitogen/plugins/strategy"
                strategy.mkdir(parents=True)
                (site / "ansible_mitogen/__init__.py").write_text("")
                (strategy / "mitogen_linear.py").write_text("")
            # -S hides the site-packages, where a mitogen package of the
            # developer's machine would be found: only the fake one answers.
            python = site / "python"
            python.write_text(f'#!/bin/sh\nexec "{sys.executable}" -S "$@"\n')
            python.chmod(0o755)
            env = os.environ.copy()
            env["PYTHONPATH"] = str(site)
            result = subprocess.run(
                [
                    "make",
                    "--no-print-directory",
                    "-n",
                    "deploy",
                    "HOST=PadsP5560",
                    f"ANSIBLE_PYTHON={python}",
                    *arguments,
                ],
                cwd=ROOT,
                env=env,
                text=True,
                capture_output=True,
                check=False,
            )
            return result, site

    def test_installed_mitogen_becomes_the_strategy(self):
        result, site = self.dry_run(mitogen_installed=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        strategy = site / "ansible_mitogen/plugins/strategy"
        self.assertIn(f'ANSIBLE_STRATEGY_PLUGINS="{strategy}"', result.stdout)
        self.assertIn("ANSIBLE_STRATEGY=mitogen_linear", result.stdout)
        # Mitogen runs the become executable as a single program name.
        self.assertIn("ANSIBLE_SUDO_EXE=sudo", result.stdout)

    def test_missing_mitogen_keeps_the_stock_strategy(self):
        result, _ = self.dry_run(mitogen_installed=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('ansible/site.yml" --limit "PadsP5560"', result.stdout)
        for variable in self.MITOGEN_VARIABLES:
            self.assertNotIn(variable, result.stdout)

    def test_mitogen_0_disables_an_installed_mitogen(self):
        result, _ = self.dry_run("MITOGEN=0", mitogen_installed=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        for variable in self.MITOGEN_VARIABLES:
            self.assertNotIn(variable, result.stdout)

    def test_mitogen_1_fails_when_mitogen_is_missing(self):
        result, _ = self.dry_run("MITOGEN=1", mitogen_installed=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cannot import ansible_mitogen", result.stderr)
        self.assertNotIn("ansible-playbook", result.stdout)

    def test_unknown_mitogen_value_is_refused(self):
        result, _ = self.dry_run("MITOGEN=yes", mitogen_installed=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("MITOGEN=yes is not auto, 0 or 1", result.stderr)


class RepositorySplitTests(unittest.TestCase):
    """Official packages must reach pacman, not the AUR helper."""

    # `pacman -Sl` lines: repository, name, version, optional [installed].
    LISTING = (
        "core acl 2.4.0-1 [installed]\n"
        "extra onnxruntime-cpu 1.29.0-3\n"
        "extra ttf-montserrat 9.000-1\n"
    )

    def test_missing_packages_are_split_by_repository(self):
        tasks = yaml.safe_load(
            (ROOT / "ansible/roles/packages/tasks/install.yml").read_text()
        )
        wanted = {
            "Extract available Arch repository package names",
            "Split Arch packages by repository source",
        }
        selected = [task for task in tasks if task["name"] in wanted]
        self.assertEqual(len(selected), 2)
        selected.append(
            {
                "name": "Show",
                "ansible.builtin.debug": {
                    "msg": "REPO={{ packages_arch_repository | join(',') }}"
                    " AUR={{ packages_arch_aur | join(',') }}"
                },
            }
        )
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            play = work / "play.yml"
            play.write_text(
                yaml.safe_dump(
                    [
                        {
                            "hosts": "localhost",
                            "connection": "local",
                            "gather_facts": False,
                            "vars": {
                                "ansible_facts": {"os_family": "Archlinux"},
                                "packages_selected_groups": ["22_obs"],
                                "packages_missing": [
                                    "obs-backgroundremoval",
                                    "onnxruntime-cpu",
                                    "ttf-montserrat",
                                ],
                                "packages_arch_repository_listing": {
                                    "stdout": self.LISTING
                                },
                            },
                            "tasks": selected,
                        }
                    ]
                )
            )
            result = run_playbook(play, env=ansible_test_environment(work))
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "REPO=onnxruntime-cpu,ttf-montserrat AUR=obs-backgroundremoval",
            result.stdout,
        )


if __name__ == "__main__":
    unittest.main()
