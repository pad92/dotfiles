"""Regression tests for defects found while reviewing the Ansible project."""

import getpass
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import jinja2
import yaml
from ansible_test_environment import (
    COLLECTIONS,
    ROOT,
    ansible_test_environment,
    run_playbook,
    write_playbook,
)

ROLES = ROOT / "ansible/roles"
MARKER = "dotfiles-play-continued"


def arch_facts(hostname="fixture"):
    return {
        "os_family": "Archlinux",
        "distribution": "Archlinux",
        "distribution_version": "rolling",
        "distribution_major_version": "rolling",
        "hostname": hostname,
    }


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class AnsibleReviewRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)

    def run_play(self, plays, *arguments, expect_success=True, env=None):
        result = run_playbook(
            write_playbook(self.work / "play.yml", plays),
            *arguments,
            env={
                **ansible_test_environment(self.work),
                **(env or {}),
            },
        )
        output = result.stdout + result.stderr
        if expect_success:
            self.assertEqual(result.returncode, 0, output)
        return output

    def package_role_play(self, **extra_vars):
        return [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {
                    "ansible_facts": arch_facts(),
                    "packages_group_selection": [],
                    "packages_state_directory": str(self.work / "state"),
                    **extra_vars,
                },
                "roles": [{"role": str(ROLES / "packages")}],
                "tasks": [{"ansible.builtin.debug": {"msg": MARKER}}],
            }
        ]

    # Check mode must simulate every role, not stop after the package plan.
    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_check_mode_continues_after_package_plan(self):
        output = self.run_play(self.package_role_play(), "--check")
        self.assertIn("Show package plan", output)
        self.assertIn(MARKER, output)

    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_plan_action_still_stops_after_package_plan(self):
        output = self.run_play(self.package_role_play(packages_action="plan"))
        self.assertIn("Show package plan", output)
        self.assertNotIn(MARKER, output)

    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_plan_action_skips_package_changes_when_stop_tag_is_skipped(self):
        output = self.run_play(
            self.package_role_play(packages_action="plan"), "--skip-tags", "yay"
        )
        self.assertIn(MARKER, output)
        self.assertIn("skipped=", output)
        self.assertFalse((self.work / "state").exists())

    def test_site_rejects_tagged_package_plans(self):
        site = yaml.safe_load((ROOT / "ansible/site.yml").read_text())
        guard = next(
            task
            for task in site[0]["pre_tasks"]
            if task.get("name") == "Refuse tagged package plans"
        )
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars": {"packages_action": "plan"},
                    "tasks": [guard],
                }
            ],
            "--tags",
            "dotfiles",
            expect_success=False,
            env={"ANSIBLE_RUN_TAGS": "dotfiles"},
        )
        self.assertIn("cannot run with tag selection", output)

    # Only Arch Linux and CachyOS have package lists: another distribution
    # stops before any role instead of running the few roles that would act.
    def test_site_only_accepts_the_arch_family(self):
        site = yaml.safe_load((ROOT / "ansible/site.yml").read_text())
        guard = next(
            task
            for task in site[0]["pre_tasks"]
            if task.get("name") == "Require a supported Linux distribution family"
        )
        for family, distribution, supported in [
            ("Archlinux", "Archlinux", True),
            ("Archlinux", "CachyOS", True),
            ("Debian", "Debian", False),
            ("Debian", "Ubuntu", False),
            ("RedHat", "Fedora", False),
        ]:
            with self.subTest(distribution=distribution):
                output = self.run_play(
                    [
                        {
                            "hosts": "localhost",
                            "gather_facts": False,
                            "vars": {
                                "ansible_facts": {
                                    "system": "Linux",
                                    "os_family": family,
                                    "distribution": distribution,
                                }
                            },
                            "tasks": [guard],
                        }
                    ],
                    expect_success=supported,
                )
                self.assertEqual(
                    "only supports Arch Linux and CachyOS" in output, not supported
                )

    def test_make_plan_rejects_extra_arguments(self):
        for arguments in ["--tags dotfiles", "-e packages_action=install"]:
            with self.subTest(arguments=arguments):
                result = subprocess.run(
                    ["make", "-n", "plan", f"ANSIBLE_ARGS={arguments}"],
                    check=False,
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("make plan takes no ANSIBLE_ARGS", result.stderr)

    # pacman is a stand-in that previews the transaction it is asked for and
    # records every call: nothing here may reach the packages of the host.
    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_reconcile_never_removes_configured_protected_packages(self):
        # Up to the removal itself; the state file that follows is not at stake.
        tasks = yaml.safe_load((ROLES / "packages/tasks/reconcile.yml").read_text())
        last = "Remove obsolete managed packages on Arch Linux"
        tasks = tasks[: [task["name"] for task in tasks].index(last) + 1]
        fake_bin = self.work / "bin"
        fake_bin.mkdir()
        calls = self.work / "pacman.calls"
        pacman = fake_bin / "pacman"
        pacman.write_text(
            "#!/bin/sh\n"
            f'echo "$*" >> "{calls}"\n'
            'case "$1" in -Rs) shift 4; printf "%s\\n" "$@";; esac\n'
        )
        pacman.chmod(0o755)
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_facts": {"os_family": "Archlinux"},
                        "packages_action": "reconcile",
                        "packages_state_valid": True,
                        "packages_missing_after": [],
                        "packages_selected_groups": ["01_base"],
                        "packages_family_groups": {"Archlinux": {"01_base": ["jq"]}},
                        "packages_desired": ["jq"],
                        "packages_installed_after": ["jq", "kept-tool", "old-tool"],
                        "packages_owned_after": ["kept-tool", "old-tool"],
                        "packages_protected": ["kept-tool"],
                    },
                    "tasks": [
                        *tasks,
                        {
                            "ansible.builtin.assert": {
                                "that": [
                                    "packages_removal_candidates == ['old-tool']",
                                    "packages_removal_preview_safe",
                                ]
                            }
                        },
                    ],
                }
            ],
            env={"PATH": f"{fake_bin}:{os.environ['PATH']}"},
        )
        self.assertIn("All assertions passed", output)
        # The preview is the only call: without REMOVE typed, nothing is removed.
        self.assertEqual(
            calls.read_text().splitlines(),
            ["-Rs --print --print-format %n -- old-tool"],
        )

    # A fresh clone has no .vault file and must still run.
    def test_repository_config_does_not_require_a_vault_password_file(self):
        config = self.work / "ansible.cfg"
        shutil.copy(ROOT / "ansible.cfg", config)
        playbook = write_playbook(
            self.work / "noop.yml",
            [{"hosts": "localhost", "gather_facts": False, "tasks": []}],
        )
        result = run_playbook(
            playbook,
            cwd=self.work,
            env={**os.environ, "ANSIBLE_CONFIG": str(config)},
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_make_passes_the_vault_password_file_only_when_present(self):
        shutil.copy(ROOT / "Makefile", self.work / "Makefile")

        def dry_run(target):
            return subprocess.run(
                ["make", "-n", target],
                cwd=self.work,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            ).stdout

        for target in ["deploy", "check", "clean"]:
            self.assertNotIn("ANSIBLE_VAULT_PASSWORD_FILE", dry_run(target))
        (self.work / ".vault").write_text("secret\n")
        for target in ["deploy", "check", "clean"]:
            self.assertIn(
                f'ANSIBLE_VAULT_PASSWORD_FILE="{self.work}/.vault"', dry_run(target)
            )

    def render_hardening(self, groups, ipv6_enabled=True, **variables):
        template = ROLES / "hardening/templates/hardening.conf.j2"
        output = self.work / "hardening.conf"
        self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_facts": {"hostname": "fixture"},
                        "hardening_ipv6_enabled": ipv6_enabled,
                        "hardening_optional_sysctls": {
                            "results": [{"stat": {"exists": False}}] * 4
                        },
                        "packages_selected_groups": groups,
                        **variables,
                    },
                    "tasks": [
                        {
                            "ansible.builtin.template": {
                                "src": str(template),
                                "dest": str(output),
                                "mode": "0644",
                            }
                        }
                    ],
                }
            ]
        )
        return output.read_text()

    def test_ipv4_forwarding_follows_container_groups(self):
        for groups, expected in [
            (["01_base"], "net.ipv4.ip_forward = 0"),
            (["01_base", "12_containers_docker"], "net.ipv4.ip_forward = 1"),
            (["13_containers_podman"], "net.ipv4.ip_forward = 1"),
        ]:
            with self.subTest(groups=groups):
                self.assertIn(expected, self.render_hardening(groups))

    # A one-run selection installs other groups; it must not turn off what
    # the groups of the host need, such as the forwarding of a running Docker.
    def test_one_run_selection_keeps_the_settings_of_the_host_groups(self):
        host = ["01_base", "12_containers_docker", "21_steam"]
        policy = self.render_hardening(
            ["03_gtk"], packages_group_selection=["03_gtk"], packages_host_groups=host
        )
        self.assertIn("net.ipv4.ip_forward = 1", policy)
        self.assertIn("vm.dirty_ratio = 10", policy)
        self.assertIn("vm.max_map_count", policy)

    def test_one_run_selection_adds_its_own_settings(self):
        policy = self.render_hardening(
            ["13_containers_podman"],
            packages_group_selection=["13_containers_podman"],
            packages_host_groups=["01_base"],
        )
        self.assertIn("net.ipv4.ip_forward = 1", policy)
        self.assertNotIn("vm.dirty_ratio", policy)

    def test_ipv6_follows_the_host_switch(self):
        for enabled, expected in [(True, "0"), (False, "1")]:
            with self.subTest(enabled=enabled):
                policy = self.render_hardening(["01_base"], ipv6_enabled=enabled)
                self.assertIn(f"net.ipv6.conf.all.disable_ipv6 = {expected}", policy)
                self.assertIn(
                    f"net.ipv6.conf.default.disable_ipv6 = {expected}", policy
                )

    def test_dirty_writeback_limits_follow_the_steam_group(self):
        limits = ["vm.dirty_ratio = 10", "vm.dirty_background_ratio = 5"]
        steam = self.render_hardening(["01_base", "21_steam"])
        base = self.render_hardening(["01_base"])
        for line in limits:
            with self.subTest(line=line):
                self.assertIn(line, steam)
                self.assertNotIn(line.split(" = ")[0], base)

    # The former hostname map must fail loudly instead of selecting its keys.
    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_package_role_rejects_a_hostname_map_of_groups(self):
        hostname_map = {"PadsTower": ["01_base"]}
        # site.yml runs the selection entry point first, which has no argument
        # spec: its assert must name the fix.
        selection = self.package_role_play(packages_host_groups=hostname_map)
        selection[0]["roles"] = []
        selection[0]["tasks"].insert(
            0,
            {
                "ansible.builtin.include_role": {
                    "name": str(ROLES / "packages"),
                    "tasks_from": "selection",
                }
            },
        )
        output = self.run_play(selection, "--check", expect_success=False)
        self.assertIn("packages_host_groups takes a list of package groups", output)
        self.assertNotIn(MARKER, output)
        # Run on its own, the role refuses the map in its argument spec.
        output = self.run_play(
            self.package_role_play(packages_host_groups=hostname_map),
            "--check",
            expect_success=False,
        )
        self.assertIn("Validation of arguments failed", output)
        self.assertIn("packages_host_groups", output)
        self.assertNotIn(MARKER, output)

    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_system_tags_load_the_package_group_selection(self):
        environment = {
            **os.environ,
            "ANSIBLE_CONFIG": str(ROOT / "ansible.cfg"),
            "ANSIBLE_LOCAL_TEMP": str(self.work / "ansible-local"),
        }
        for tag in ["system", "kernel_hardening", "dns", "gpu", "obs"]:
            with self.subTest(tag=tag):
                result = run_playbook(
                    Path("ansible/site.yml"),
                    "--list-tasks",
                    "--tags",
                    tag,
                    env=environment,
                    inventory=None,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                # The selection is an include, so --list-tasks shows its entry.
                self.assertIn("Select the package groups of this host", result.stdout)

    # gaming.yml uses community.general.pacman, resolved even when skipped.
    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_gaming_check_mode_reports_missing_packages_instead_of_failing(self):
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "packages_gaming_required_packages": [
                            "dotfiles-test-package-that-does-not-exist"
                        ],
                        "cpu_power_managers": [],
                    },
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                ROLES / "gaming/tasks/main.yml"
                            )
                        },
                        {"ansible.builtin.debug": {"msg": MARKER}},
                    ],
                }
            ],
            "--check",
        )
        self.assertIn("dotfiles-test-package-that-does-not-exist", output)
        self.assertIn(MARKER, output)

    @unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
    def test_gaming_still_requires_packages_outside_check_mode(self):
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "packages_gaming_required_packages": [
                            "dotfiles-test-package-that-does-not-exist"
                        ],
                    },
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                ROLES / "gaming/tasks/main.yml"
                            )
                        }
                    ],
                }
            ],
            expect_success=False,
        )
        self.assertIn("Install the complete 21_steam and 27_power_profiles", output)

    def run_amd_persistence(self, **extra_vars):
        destination = self.work / "tmpfiles.d/dotfiles-amd-cpu.conf"
        destination.parent.mkdir(exist_ok=True)
        tasks = yaml.safe_load(
            (ROLES / "cpu_power/tasks/amd_persistence.yml").read_text()
        )
        for task in tasks:
            for module in ("ansible.builtin.template", "ansible.builtin.file"):
                if module in task:
                    task[module].pop("owner", None)
                    task[module].pop("group", None)
                    if module == "ansible.builtin.template":
                        task[module]["src"] = str(
                            ROLES / "cpu_power/templates" / task[module]["src"]
                        )
        self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "cpu_power_amd_tmpfiles_path": str(destination),
                        "cpu_power_amd_pstate_epp": "balance_performance",
                        "cpu_power_amd_x3d_mode": None,
                        **extra_vars,
                    },
                    "tasks": tasks,
                }
            ]
        )
        return destination

    def test_amd_controls_are_persisted_in_governor_then_epp_order(self):
        destination = self.run_amd_persistence(
            cpu_power_amd_epp_files={"files": [{"path": "/sys/policy0/epp"}]},
            cpu_power_amd_x3d_mode="cache",
            cpu_power_amd_x3d_controls={"files": [{"path": "/sys/x3d/amd_x3d_mode"}]},
        )
        lines = [
            line
            for line in destination.read_text().splitlines()
            if line.startswith("w ")
        ]
        self.assertEqual(
            lines,
            [
                "w /sys/devices/system/cpu/cpufreq/policy*/scaling_governor"
                " - - - - powersave",
                "w /sys/devices/system/cpu/cpufreq/policy*/"
                "energy_performance_preference - - - - balance_performance",
                "w /sys/bus/platform/drivers/amd_x3d_vcache/*/amd_x3d_mode"
                " - - - - cache",
            ],
        )

    def test_amd_persistence_is_removed_when_nothing_is_managed(self):
        destination = self.run_amd_persistence(
            cpu_power_amd_epp_files={"files": [{"path": "/sys/policy0/epp"}]}
        )
        self.assertTrue(destination.exists())
        # A power manager now owns EPP, so discovery is skipped.
        destination = self.run_amd_persistence(
            cpu_power_amd_epp_files={"skipped": True}
        )
        self.assertFalse(destination.exists())

    def test_missing_arch_packages_honour_provides(self):
        tasks = yaml.safe_load((ROLES / "packages/tasks/install.yml").read_text())
        names = [
            "Find desired packages unsatisfied on Arch Linux",
            "Find missing desired packages",
        ]
        selected = [task for task in tasks if task["name"] in names]
        self.assertEqual(len(selected), 2)
        binary = self.work / "bin"
        binary.mkdir()
        pacman = binary / "pacman"
        # Simulate pacman -T: foo is provided by an installed foo-git package.
        pacman.write_text(
            "#!/bin/sh\n"
            'test "$1" = -T || exit 2\n'
            "shift\n"
            'test "$1" = -- && shift\n'
            "status=0\n"
            'for name in "$@"; do\n'
            '  if [ "$name" != foo ]; then echo "$name"; status=127; fi\n'
            "done\n"
            "exit $status\n"
        )
        pacman.chmod(0o755)
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "environment": {
                        "PATH": f"{binary}:{os.environ['PATH']}",
                    },
                    "vars": {
                        "ansible_facts": {"os_family": "Archlinux"},
                        "packages_selected_groups": ["01_base"],
                        "packages_desired": ["bar", "foo"],
                        "packages_installed_before": ["foo-git"],
                    },
                    "tasks": selected
                    + [
                        {
                            "ansible.builtin.assert": {
                                "that": "packages_missing == ['bar']"
                            }
                        }
                    ],
                }
            ],
            "--check",
        )
        self.assertIn("All assertions passed", output)

    def test_conflicting_symlinks_are_backed_up_not_deleted(self):
        role = self.work / "dotfiles"
        shutil.copytree(ROLES / "dotfiles", role, symlinks=True)
        handlers = yaml.safe_load((role / "handlers/main.yml").read_text())
        (role / "handlers/main.yml").write_text(
            yaml.safe_dump(
                [
                    {"name": h["name"], "ansible.builtin.debug": {"msg": h["name"]}}
                    for h in handlers
                ]
            )
        )
        home = self.work / "home"
        home.mkdir()
        elsewhere = self.work / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "gitconfig").write_text("local\n")
        (home / ".gitconfig").symlink_to(elsewhere / "gitconfig")
        (home / ".vim").symlink_to(elsewhere)
        # A Waybar config linked to another file is a conflict like any other.
        waybar = home / ".config/waybar"
        waybar.mkdir(parents=True)
        (waybar / "config.PadsTower").write_text("{}\n")
        (waybar / "config").symlink_to(waybar / "config.PadsTower")
        play = [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {
                    # Facts of the SSH user, as tasks/target.yml gathers them.
                    "ansible_facts": {
                        "user_id": getpass.getuser(),
                        "user_gid": os.getgid(),
                    },
                    "dotfiles_home": str(home),
                    "dotfiles_source_repository": str(ROOT),
                    # The trees are copied with what Git tracks, so they
                    # come from the repository rather than the role copy.
                    "dotfiles_source_root": str(ROLES / "dotfiles/files/home"),
                    "dotfiles_directories": [],
                    "dotfiles_files": [".gitconfig"],
                    "dotfiles_trees": [{"src": ".vim", "dest": ".vim"}],
                    "dotfiles_vim_pack_plugins": [],
                    "dotfiles_zsh_plugins": [],
                    "dotfiles_templates": [
                        {
                            "src": "home/.config/waybar/config.j2",
                            "dest": ".config/waybar/config",
                        }
                    ],
                    "dotfiles_systemd_graphical_units": [],
                    "dotfiles_systemd_directory": ".config/test-systemd",
                },
                "tasks": [
                    {
                        "ansible.builtin.import_role": {
                            "name": str(role),
                            "tasks_from": "deploy",
                        },
                        "tags": ["dotfiles_deploy"],
                    }
                ],
            }
        ]
        (role / "files/home/.config/test-systemd/user").mkdir(parents=True)
        self.run_play(play, "--tags", "dotfiles_deploy")
        self.assertEqual(
            os.readlink(home / ".gitconfig.bak"), str(elsewhere / "gitconfig")
        )
        self.assertFalse((home / ".gitconfig").is_symlink())
        self.assertEqual(
            (home / ".gitconfig").read_text(),
            (role / "files/home/.gitconfig").read_text(),
        )
        # A link elsewhere than the old clone is someone's own: backed up.
        self.assertEqual(os.readlink(home / ".vim.bak"), str(elsewhere))
        self.assertFalse((home / ".vim").is_symlink())
        self.assertEqual(
            (home / ".vim/config/plugins.vim").read_text(),
            (ROLES / "dotfiles/files/home/.vim/config/plugins.vim").read_text(),
        )
        self.assertEqual((elsewhere / "gitconfig").read_text(), "local\n")
        self.assertFalse((waybar / "config").is_symlink())
        self.assertIn(
            "custom/recording",
            json.loads((waybar / "config").read_text())["modules-right"],
        )
        self.assertEqual(
            os.readlink(waybar / "config.bak"), str(waybar / "config.PadsTower")
        )
        self.assertEqual((waybar / "config.PadsTower").read_text(), "{}\n")

    def waybar_deploy_play(self, home, *arguments, expect_success=True):
        """Deploy only the Waybar config template into home with a stub role."""
        role = self.work / "dotfiles"
        if not role.exists():
            shutil.copytree(ROLES / "dotfiles", role, symlinks=True)
            (role / "handlers/main.yml").write_text(
                yaml.safe_dump(
                    [
                        {"name": h["name"], "ansible.builtin.debug": {"msg": h["name"]}}
                        for h in yaml.safe_load(
                            (role / "handlers/main.yml").read_text()
                        )
                    ]
                )
            )
            (role / "files/home/.config/test-systemd/user").mkdir(parents=True)
        play = [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {
                    "ansible_facts": {
                        "user_id": getpass.getuser(),
                        "user_gid": os.getgid(),
                    },
                    "dotfiles_home": str(home),
                    "dotfiles_source_repository": str(ROOT),
                    "dotfiles_directories": [],
                    "dotfiles_files": [".gitconfig"],
                    "dotfiles_trees": [],
                    "dotfiles_vim_pack_plugins": [],
                    "dotfiles_zsh_plugins": [],
                    "dotfiles_templates": [
                        {
                            "src": "home/.config/waybar/config.j2",
                            "dest": ".config/waybar/config",
                        }
                    ],
                    "dotfiles_systemd_graphical_units": [],
                    "dotfiles_systemd_directory": ".config/test-systemd",
                },
                "tasks": [
                    {
                        "ansible.builtin.import_role": {
                            "name": str(role),
                            "tasks_from": "deploy",
                        },
                        "tags": ["dotfiles_deploy"],
                    }
                ],
            }
        ]
        return self.run_play(
            play,
            "--tags",
            "dotfiles_deploy",
            *arguments,
            expect_success=expect_success,
        )

    # Check mode must list the backups that the real run makes.
    def test_check_mode_reports_a_waybar_link_backup(self):
        home = self.work / "home"
        waybar = home / ".config/waybar"
        waybar.mkdir(parents=True)
        (waybar / "custom.json").write_text("{}\n")
        (waybar / "config").symlink_to(waybar / "custom.json")
        output = self.waybar_deploy_play(home, "--check")
        self.assertIn(
            f"{home}/.config/waybar/config -> .config/waybar/config.bak", output
        )
        self.waybar_deploy_play(home)
        self.assertEqual(
            os.readlink(waybar / "config.bak"), str(waybar / "custom.json")
        )
        self.assertFalse((waybar / "config").is_symlink())

    # Skipping these reads in check mode silently dropped vm.mmap_rnd_bits.
    def test_sysctl_reads_run_in_check_mode(self):
        tasks = [
            task
            for task in yaml.safe_load(
                (ROLES / "hardening/tasks/kernel_hardening.yml").read_text()
            )
            if task["name"].startswith("Read the active")
        ]
        self.assertEqual(len(tasks), 2)
        binary = self.work / "bin"
        binary.mkdir()
        sysctl = binary / "sysctl"
        sysctl.write_text("#!/bin/sh\necho 32\n")
        sysctl.chmod(0o755)
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "environment": {"PATH": f"{binary}:{os.environ['PATH']}"},
                    "vars": {
                        "hardening_optional_sysctls": {
                            "results": [{"stat": {"exists": True}}] * 4
                        }
                    },
                    "tasks": tasks
                    + [
                        {
                            "ansible.builtin.assert": {
                                "that": [
                                    "hardening_mmap_rnd_bits.stdout == '32'",
                                    "hardening_unprivileged_bpf_disabled.stdout == '32'",
                                ]
                            }
                        }
                    ],
                }
            ],
            "--check",
        )
        self.assertIn("All assertions passed", output)

    def stub_handlers(self, handlers_file):
        """Replace real handlers with debug tasks that print their own name."""
        handlers = yaml.safe_load(handlers_file.read_text())
        return [
            {
                "name": handler["name"],
                "ansible.builtin.debug": {"msg": f"HANDLER {handler['name']}"},
            }
            for handler in handlers
        ]

    def test_config_changes_notify_the_matching_reload_handlers(self):
        role = self.work / "dotfiles"
        shutil.copytree(ROLES / "dotfiles", role, symlinks=True)
        (role / "handlers/main.yml").write_text(
            yaml.safe_dump(self.stub_handlers(role / "handlers/main.yml"))
        )
        source = self.work / "source"
        for name in [
            ".config/hypr/hypridle.conf",
            ".config/hypr/config.lua",
            ".config/xdg-desktop-portal/hyprland-portals.conf",
            ".config/uwsm/env",
        ]:
            (source / name).parent.mkdir(parents=True, exist_ok=True)
            (source / name).write_text("one\n")
        play = [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {
                    "dotfiles_home": str(self.work / "home"),
                    "dotfiles_source_root": str(source),
                },
                "tasks": [
                    {
                        "ansible.builtin.include_tasks": {
                            "file": str(role / "tasks/copy-directory.yml"),
                        },
                        "loop": [
                            {"src": path, "dest": path}
                            for path in [
                                ".config/hypr",
                                ".config/xdg-desktop-portal",
                                ".config/uwsm",
                            ]
                        ],
                        "loop_control": {"loop_var": "dotfiles_copy"},
                    }
                ],
                "handlers": yaml.safe_load((role / "handlers/main.yml").read_text()),
            }
        ]
        play[0]["vars"].update(yaml.safe_load((role / "defaults/main.yml").read_text()))
        play[0]["vars"]["dotfiles_home"] = str(self.work / "home")
        play[0]["vars"]["dotfiles_source_root"] = str(source)
        # Each handler prints "HANDLER <name>" once when it runs.
        first = self.run_play(play)
        for handler in [
            "Restart hypridle",
            "Restart XDG desktop portal",
            "Report session restart required",
        ]:
            self.assertIn(f"HANDLER {handler}", first)
        # .config/hypr has no directory handler: an edited config.lua runs
        # none, and the unchanged files notify nothing.
        (source / ".config/hypr/config.lua").write_text("two\n")
        output = self.run_play(play)
        self.assertEqual(output.count("RUNNING HANDLER"), 0, output)
        # Only the edited file's handler runs.
        (source / ".config/uwsm/env").write_text("two\n")
        output = self.run_play(play)
        self.assertIn("HANDLER Report session restart required", output)
        self.assertEqual(output.count("RUNNING HANDLER"), 1, output)
        (source / ".config/hypr/hypridle.conf").write_text("two\n")
        self.assertIn("HANDLER Restart hypridle", self.run_play(play))

    def test_runtime_pm_rule_changes_reload_udev(self):
        tasks = [
            task
            for task in yaml.safe_load((ROLES / "gpu/tasks/runtime_pm.yml").read_text())
            if "80-dotfiles-nvidia-runtime-pm.rules" in yaml.safe_dump(task)
        ]
        self.assertEqual(len(tasks), 2)
        rule = self.work / "80-dotfiles-nvidia-runtime-pm.rules"
        for task in tasks:
            for module in ("ansible.builtin.copy", "ansible.builtin.file"):
                if module in task:
                    task[module].pop("owner", None)
                    task[module].pop("group", None)
                    task[module]["dest" if module.endswith("copy") else "path"] = str(
                        rule
                    )
                    if module.endswith("copy"):
                        task[module]["src"] = str(
                            ROLES / "gpu/files" / task[module]["src"]
                        )

        def run(detection):
            return self.run_play(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "packages_selected_groups": ["09_nvidia_modern"],
                            "gpu_hybrid_laptop_detection": {"stdout": detection},
                        },
                        "tasks": tasks,
                        "handlers": self.stub_handlers(ROLES / "gpu/handlers/main.yml"),
                    }
                ]
            )

        installed = run("true")
        self.assertTrue(rule.exists())
        self.assertIn("HANDLER Reload udev rules", installed)
        self.assertIn("HANDLER Apply NVIDIA runtime PM udev rule", installed)
        self.assertNotIn("HANDLER ", run("true"))
        removed = run("false")
        self.assertFalse(rule.exists())
        self.assertIn("HANDLER Reload udev rules", removed)
        self.assertIn("HANDLER Report NVIDIA runtime PM kept until reboot", removed)

    def run_package_services(
        self, groups, units, devices=("hci0",), expect_success=True, **extra_vars
    ):
        unit_directory = self.work / "units"
        unit_directory.mkdir(exist_ok=True)
        for unit in units:
            (unit_directory / unit).write_text("[Unit]\n")
        # Stand-in for /sys/class/bluetooth, where controllers are symlinks.
        device_directory = self.work / "bluetooth"
        device_directory.mkdir(exist_ok=True)
        for device in devices:
            (device_directory / device).symlink_to(self.work)
        tasks = yaml.safe_load((ROLES / "package_services/tasks/main.yml").read_text())
        # Stop before systemd and account changes; only the selection is tested.
        stop = next(
            index
            for index, task in enumerate(tasks)
            if "ansible.builtin.systemd_service" in task
        )
        tasks = tasks[:stop]
        defaults = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        return self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_facts": {"os_family": "Archlinux"},
                        "package_services_by_group": defaults[
                            "package_services_by_group"
                        ],
                        "package_services_disabled_by_group": defaults[
                            "package_services_disabled_by_group"
                        ],
                        "package_services_kept_enabled": defaults[
                            "package_services_kept_enabled"
                        ],
                        "package_services_unit_directory": str(unit_directory),
                        "package_services_device_requirements": {
                            unit: {**requirement, "path": str(device_directory)}
                            for unit, requirement in defaults[
                                "package_services_device_requirements"
                            ].items()
                        },
                        "packages_selected_groups": groups,
                        **extra_vars,
                    },
                    "tasks": tasks
                    + [
                        {
                            "ansible.builtin.debug": {
                                "msg": "ENABLE {{ package_services_to_enable }}"
                            }
                        },
                        {
                            "ansible.builtin.debug": {
                                "msg": "DISABLE {{ package_services_to_disable }}"
                            }
                        },
                    ],
                }
            ],
            expect_success=expect_success,
        )

    def test_selected_groups_enable_their_installed_services(self):
        output = self.run_package_services(
            ["01_base", "04_printers", "12_containers_docker"],
            [
                "bluetooth.service",
                "cups.socket",
                "docker.socket",
                "fstrim.timer",
                "linux-modules-cleanup.service",
                "paccache.timer",
            ],
        )
        self.assertIn(
            "ENABLE ['bluetooth.service', 'cups.socket', 'docker.socket',"
            " 'fstrim.timer', 'linux-modules-cleanup.service',"
            " 'paccache.timer']",
            output,
        )
        self.assertNotIn("fwupd-refresh.timer", output)

    def test_boot_only_units_are_enabled_without_being_started(self):
        # A oneshot unit is inactive once it has run: `state: started` would
        # run linux-modules-cleanup.service again on every deploy.
        tasks = yaml.safe_load((ROLES / "package_services/tasks/main.yml").read_text())
        enable = next(
            task
            for task in tasks
            if task["name"] == "Enable and start services for the selected packages"
        )
        defaults = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        self.assertIn(
            "linux-modules-cleanup.service", defaults["package_services_boot_only"]
        )
        state = enable["ansible.builtin.systemd_service"]["state"]
        env = jinja2.Environment()
        for item, expected in (
            ("linux-modules-cleanup.service", "OMIT"),
            ("fstrim.timer", "started"),
        ):
            rendered = env.from_string(state).render(
                item=item,
                omit="OMIT",
                package_services_boot_only=defaults["package_services_boot_only"],
            )
            self.assertEqual(rendered, expected, item)

    def test_bluetooth_is_not_enabled_without_a_controller(self):
        units = ["bluetooth.service", "cups.socket"]
        # The bluetooth module alone creates the class directory, not hciN.
        output = self.run_package_services(
            ["01_base", "04_printers"], units, devices=["not-a-controller"]
        )
        self.assertIn("ENABLE ['cups.socket']", output)
        self.assertIn("no matching device was found: bluetooth.service", output)

    def test_bluetooth_is_not_enabled_without_bluetooth_sysfs(self):
        output = self.run_package_services(
            ["01_base"],
            ["bluetooth.service"],
            devices=[],
            package_services_device_requirements={
                "bluetooth.service": {
                    "path": str(self.work / "absent"),
                    "patterns": ["hci*"],
                }
            },
        )
        self.assertIn("ENABLE []", output)
        self.assertIn("no matching device was found: bluetooth.service", output)

    def test_services_without_unit_files_are_reported_not_enabled(self):
        output = self.run_package_services(
            ["12_containers_docker", "04_printers"], ["cups.socket"]
        )
        self.assertIn("ENABLE ['cups.socket']", output)
        self.assertRegex(output, r"unit file is missing: .*docker\.socket")

    UNITS_WITH_SOCKETS = [
        "cups.path",
        "cups.service",
        "cups.socket",
        "docker.service",
        "docker.socket",
        "fwupd-refresh.timer",
    ]

    def test_units_replaced_by_a_socket_are_disabled(self):
        # The socket starts cupsd or dockerd on demand: the service only kept
        # the daemon loaded from boot. cups.path stays, so jobs that wait
        # through a reboot still print.
        output = self.run_package_services(
            ["04_printers", "12_containers_docker", "20_apps"],
            self.UNITS_WITH_SOCKETS,
        )
        self.assertIn("ENABLE ['cups.path', 'cups.socket', 'docker.socket']", output)
        self.assertIn(
            "DISABLE ['cups.service', 'docker.service', 'fwupd-refresh.timer']",
            output,
        )

    def test_kept_units_are_not_disabled(self):
        # A host whose containers must start at boot keeps docker.service.
        output = self.run_package_services(
            ["04_printers", "12_containers_docker"],
            self.UNITS_WITH_SOCKETS,
            package_services_kept_enabled=["docker.service"],
        )
        self.assertIn("DISABLE ['cups.service']", output)

    def test_units_to_disable_are_skipped_when_not_installed(self):
        output = self.run_package_services(["04_printers"], ["cups.socket"])
        self.assertIn("DISABLE []", output)

    def test_units_are_disabled_before_the_sockets_are_enabled(self):
        # cups.service lists cups.socket in Also=: disabling it after the
        # enable task would leave the socket disabled until the next deploy.
        tasks = yaml.safe_load((ROLES / "package_services/tasks/main.yml").read_text())
        names = [task["name"] for task in tasks]
        self.assertLess(
            names.index("Disable the units that keep a daemon resident"),
            names.index("Enable and start services for the selected packages"),
        )
        defaults = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        disabled = defaults["package_services_disabled_by_group"]["Archlinux"]
        enabled = defaults["package_services_by_group"]["Archlinux"]
        for group, units in disabled.items():
            self.assertFalse(set(units) & set(enabled.get(group, [])), group)

    def test_conflicting_power_managers_are_removed_only_when_accepted(self):
        tasks = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon.yml").read_text()
        )
        decide = next(t for t in tasks if t["name"].startswith("Decide whether"))
        conflict = ["auto-cpufreq.service"]

        def decision(action, answer=None, conflicts=conflict, check=False):
            facts = {
                "cpu_power_conflicting_managers": conflicts,
                "cpu_power_ppd_conflict_action": action,
            }
            if answer is not None:
                facts["cpu_power_manager_prompt"] = {"user_input": answer}
            output = self.run_play(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": facts,
                        "tasks": [
                            decide,
                            {
                                "ansible.builtin.debug": {
                                    "msg": "REMOVE={{ cpu_power_remove_managers"
                                    " | bool }}"
                                },
                                "check_mode": False,
                            },
                        ],
                    }
                ],
                *(["--check"] if check else []),
            )
            return "REMOVE=True" in output

        cases = [
            (("ask", " Yes "), True),
            (("ask", "y"), True),
            (("ask", ""), False),
            (("ask", "n"), False),
            (("ask",), False),
            (("remove",), True),
            (("fail", "y"), False),
        ]
        for arguments, expected in cases:
            with self.subTest(arguments=arguments):
                self.assertEqual(decision(*arguments), expected)
        self.assertFalse(decision("remove", conflicts=[]))
        self.assertFalse(decision("remove", check=True))

    def test_power_profiles_daemon_is_selected_only_by_its_package_group(self):
        tasks = yaml.safe_load((ROLES / "cpu_power/tasks/main.yml").read_text())
        task = next(t for t in tasks if "power-profiles-daemon" in t["name"])
        defaults = yaml.safe_load((ROLES / "cpu_power/defaults/main.yml").read_text())

        def selected(groups):
            facts = {"cpu_power_ppd_group": defaults["cpu_power_ppd_group"]}
            if groups is not None:
                facts["packages_selected_groups"] = groups
            output = self.run_play(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": facts,
                        "tasks": [
                            {
                                "when": task["when"],
                                "ansible.builtin.debug": {"msg": "PPD SELECTED"},
                            }
                        ],
                    }
                ]
            )
            return "PPD SELECTED" in output

        self.assertTrue(selected(["01_base", "27_power_profiles"]))
        self.assertFalse(selected(["01_base", "21_steam"]))
        self.assertFalse(selected(None))

    def run_ppd_group_tasks(self, services, check=False):
        """power_profiles_daemon_group.yml with the services given as facts."""
        tasks = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon_group.yml").read_text()
        )
        tasks = [t for t in tasks if "ansible.builtin.service_facts" not in t]
        include = next(t for t in tasks if "ansible.builtin.include_tasks" in t)
        include.pop("ansible.builtin.include_tasks")
        include["ansible.builtin.debug"] = {"msg": "PPD CONFIGURED"}
        return self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "cpu_power_ppd_group": "27_power_profiles",
                        "ansible_facts": {"services": services},
                    },
                    "tasks": tasks,
                }
            ],
            *(["--check"] if check else []),
            expect_success=check or bool(services),
        )

    def test_power_profiles_daemon_must_be_installed_before_it_is_selected(self):
        installed = {"power-profiles-daemon.service": {"status": "disabled"}}

        self.assertIn("PPD CONFIGURED", self.run_ppd_group_tasks(installed))
        missing = self.run_ppd_group_tasks({})
        self.assertIn("power-profiles-daemon is not installed", missing)
        self.assertNotIn("PPD CONFIGURED", missing)
        simulated = self.run_ppd_group_tasks({}, check=True)
        self.assertIn("not simulated", simulated)
        self.assertNotIn("PPD CONFIGURED", simulated)

    def test_another_enabled_power_manager_fails_the_ppd_selection(self):
        tasks = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon.yml").read_text()
        )
        require = next(t for t in tasks if t["name"].startswith("Require a single"))
        defaults = yaml.safe_load((ROLES / "cpu_power/defaults/main.yml").read_text())

        def run(active, expect_success):
            return self.run_play(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "cpu_power_managers": defaults["cpu_power_managers"],
                            "cpu_power_active_managers": active,
                        },
                        "tasks": [require],
                    }
                ],
                expect_success=expect_success,
            )

        run(["power-profiles-daemon.service"], expect_success=True)
        output = run(
            ["power-profiles-daemon.service", "auto-cpufreq.service"],
            expect_success=False,
        )
        self.assertIn("auto-cpufreq.service is active or enabled", output)

    def run_ppd_tasks(self, active, check=False, **extra_vars):
        """power_profiles_daemon.yml with systemctl and pacman stood in.

        The unit files of the managers in `active` are under /usr/lib, except
        tlp.service, a local unit that no package owns.
        """

        def stand_in(task):
            name = task.get("name", "")
            if "ansible.builtin.import_tasks" in task:
                after = name.endswith("after removal")
                return {
                    "name": name,
                    "ansible.builtin.set_fact": {
                        "cpu_power_active_managers": (
                            ["power-profiles-daemon.service"] if after else active
                        )
                    },
                }
            # Covered by test_cpu_power_ppd_block; its relative path only
            # resolves inside the role.
            if "ansible.builtin.include_tasks" in task:
                return {
                    "name": name,
                    "ansible.builtin.debug": {"msg": "AMD BLOCK " + name},
                }
            if name.startswith("Find the unit files"):
                task["ansible.builtin.command"]["argv"] = [
                    "sh",
                    "-c",
                    (
                        'case "$1" in tlp.service) d=/etc;; *) d=/usr/lib;; esac;'
                        ' printf "%s/systemd/system/%s" "$d" "$1"'
                    ),
                    "sh",
                    "{{ item }}",
                ]
            elif name.startswith("Find the packages"):
                task["ansible.builtin.command"]["argv"] = [
                    "sh",
                    "-c",
                    'case "$1" in /usr/*) basename "$1" .service;; *) exit 1;; esac',
                    "sh",
                    "{{ item }}",
                ]
            elif "ansible.builtin.systemd_service" in task:
                del task["ansible.builtin.systemd_service"]
                task["ansible.builtin.debug"] = {
                    "msg": "SYSTEMD " + name + " {{ item | default('') }}"
                }
            elif "community.general.pacman" in task:
                del task["community.general.pacman"]
                task["ansible.builtin.debug"] = {
                    "msg": "UNINSTALL {{ cpu_power_manager_packages | sort }}"
                }
            for key in ("block", "rescue", "always"):
                if key in task:
                    task[key] = [stand_in(child) for child in task[key]]
            return task

        tasks = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon.yml").read_text()
        )
        defaults = yaml.safe_load((ROLES / "cpu_power/defaults/main.yml").read_text())
        return self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "cpu_power_managers": defaults["cpu_power_managers"],
                        "cpu_power_ppd_conflict_action": "remove",
                        "ansible_facts": {"os_family": "Archlinux"},
                        **extra_vars,
                    },
                    "tasks": [stand_in(task) for task in tasks],
                }
            ],
            *(["--check"] if check else []),
        )

    # service_facts takes about two seconds. power_profiles_daemon_group.yml
    # has just read the services, so the first read of power_profiles_daemon.yml
    # is skipped, but the read after a removal must happen. This runs the real
    # include and imports: an include parameter outranks the vars of an import
    # inside it, which a check of the YAML alone does not show.
    def test_services_are_read_again_after_a_removal(self):
        tasks_directory = self.work / "tasks"
        tasks_directory.mkdir()
        facts = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_manager_facts.yml").read_text()
        )
        read = next(t for t in facts if "ansible.builtin.service_facts" in t)
        # A read counts itself; once a read happened after the removal, the
        # removed manager is gone from the services.
        stand_in_facts = [
            {
                "name": read["name"],
                "when": read["when"],
                "ansible.builtin.set_fact": {
                    "test_reads": "{{ test_reads | default(0) | int + 1 }}"
                },
            },
            {
                "name": "Record the CPU power managers",
                "ansible.builtin.set_fact": {
                    "cpu_power_active_managers": (
                        "{{ ['power-profiles-daemon.service']"
                        " + ([] if test_reads | default(0) | int > 0"
                        " else ['tlp.service']) }}"
                    )
                },
            },
        ]
        (tasks_directory / "power_manager_facts.yml").write_text(
            yaml.safe_dump(stand_in_facts)
        )

        def stand_in(task):
            name = task.get("name", "")
            if "ansible.builtin.include_tasks" in task:
                return {"name": name, "ansible.builtin.debug": {"msg": name}}
            if name.startswith("Find the unit files"):
                task["ansible.builtin.command"]["argv"] = [
                    "printf",
                    "/usr/lib/systemd/system/%s",
                    "{{ item }}",
                ]
            elif name.startswith("Find the packages"):
                task["ansible.builtin.command"]["argv"] = ["echo", "tlp"]
            for module in (
                "ansible.builtin.systemd_service",
                "community.general.pacman",
            ):
                if module in task:
                    del task[module]
                    task["ansible.builtin.debug"] = {"msg": "STAND-IN " + name}
            for key in ("block", "rescue", "always"):
                if key in task:
                    task[key] = [stand_in(child) for child in task[key]]
            return task

        ppd = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon.yml").read_text()
        )
        (tasks_directory / "power_profiles_daemon.yml").write_text(
            yaml.safe_dump([stand_in(task) for task in ppd])
        )
        group = yaml.safe_load(
            (ROLES / "cpu_power/tasks/power_profiles_daemon_group.yml").read_text()
        )
        include = next(t for t in group if "ansible.builtin.include_tasks" in t)
        defaults = yaml.safe_load((ROLES / "cpu_power/defaults/main.yml").read_text())
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "cpu_power_managers": defaults["cpu_power_managers"],
                        "cpu_power_ppd_conflict_action": "remove",
                        "ansible_facts": {"os_family": "Archlinux"},
                    },
                    "tasks": [
                        {
                            "name": include["name"],
                            "ansible.builtin.include_tasks": str(
                                tasks_directory / "power_profiles_daemon.yml"
                            ),
                            "vars": include["vars"],
                        },
                        {"ansible.builtin.debug": {"msg": "READS={{ test_reads }}"}},
                    ],
                }
            ]
        )
        self.assertIn("STAND-IN Stop and disable conflicting CPU power", output)
        # Skipped once (just read), then read after the removal.
        self.assertIn("READS=1", output)

    # A oneshot unit is inactive once it has run: started on every deployment,
    # it would run each time and the task would never be idempotent.
    def test_oneshot_graphical_units_are_enabled_but_not_started(self):
        tasks = yaml.safe_load((ROLES / "dotfiles/tasks/user_systemd.yml").read_text())
        task = next(
            t for t in tasks if t["name"] == "Enable and start graphical session units"
        )
        state = task.pop("ansible.builtin.systemd_service")["state"]
        task["ansible.builtin.debug"] = {"msg": "{{ item }} STATE=" + state}
        task.pop("when", None)
        defaults = yaml.safe_load((ROLES / "dotfiles/defaults/main.yml").read_text())
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "dotfiles_systemd_graphical_units": [
                            "appimage-integrate.service",
                            "waybar.service",
                        ],
                        "dotfiles_systemd_oneshot_units": defaults[
                            "dotfiles_systemd_oneshot_units"
                        ],
                    },
                    "tasks": [task],
                }
            ]
        )
        self.assertIn("waybar.service STATE=started", output)
        # omit renders empty, or as its placeholder in older Ansible releases.
        self.assertRegex(
            output, r'"appimage-integrate\.service STATE=(__omit_place_holder__\w*)?"'
        )

    # Every shipped oneshot unit of the list is declared, so none is started.
    def test_oneshot_unit_list_matches_the_shipped_units(self):
        defaults = yaml.safe_load((ROLES / "dotfiles/defaults/main.yml").read_text())
        units = ROLES / "dotfiles/files/home/.config/systemd/user"
        oneshot = [
            name
            for name in defaults["dotfiles_systemd_graphical_units"]
            if (units / name).is_file()
            and "Type=oneshot" in (units / name).read_text().splitlines()
        ]
        self.assertEqual(oneshot, defaults["dotfiles_systemd_oneshot_units"])

    def test_removal_stops_every_conflict_and_uninstalls_only_unwanted_owners(self):
        output = self.run_ppd_tasks(
            [
                "power-profiles-daemon.service",
                "auto-cpufreq.service",
                "cpupower.service",
                "tlp.service",
            ],
            # cpupower is listed by a selected group: removing it would only
            # be undone by the next packages run.
            packages_desired=["cpupower"],
        )
        # A local unit without a package is stopped and disabled all the same.
        for unit in ("auto-cpufreq.service", "cpupower.service", "tlp.service"):
            self.assertIn(
                f"SYSTEMD Stop and disable conflicting CPU power managers {unit}",
                output,
            )
        self.assertNotIn(
            "SYSTEMD Stop and disable conflicting CPU power managers"
            " power-profiles-daemon",
            output,
        )
        self.assertIn("UNINSTALL ['auto-cpufreq']", output)
        self.assertIn("SYSTEMD Enable power-profiles-daemon", output)
        # The AMD block restarts the daemon, so it runs once the daemon is
        # unmasked and started.
        block = "AMD BLOCK Keep power-profiles-daemon when the firmware refuses"
        self.assertIn(block, output)
        self.assertLess(
            output.index("SYSTEMD Enable power-profiles-daemon"), output.index(block)
        )

    def test_check_mode_reports_a_conflict_instead_of_failing(self):
        output = self.run_ppd_tasks(
            ["auto-cpufreq.service"],
            check=True,
            cpu_power_ppd_conflict_action="ask",
        )
        self.assertIn("auto-cpufreq.service would control CPU power alongside", output)
        self.assertIn("A real run would ask before removing them", output)
        self.assertNotIn("UNINSTALL", output)
        self.assertNotIn("SYSTEMD Stop and disable conflicting", output)

    # The gaming role names its own setting; a rename on either side would
    # silently fall back to the cpu_power default (ask).
    def test_gaming_passes_its_conflict_action_to_cpu_power(self):
        tasks = yaml.safe_load((ROLES / "gaming/tasks/main.yml").read_text())
        block = next(task for task in tasks if "block" in task)["block"]
        include = next(t for t in block if "ansible.builtin.include_role" in t)
        self.assertEqual(
            include["ansible.builtin.include_role"],
            {"name": "cpu_power", "tasks_from": "power_profiles_daemon"},
        )
        self.assertEqual(
            include["vars"]["cpu_power_ppd_conflict_action"],
            "{{ gaming_power_manager_conflict_action }}",
        )
        spec = yaml.safe_load((ROLES / "cpu_power/meta/argument_specs.yml").read_text())
        self.assertIn(
            "cpu_power_ppd_conflict_action", spec["argument_specs"]["main"]["options"]
        )

    def test_ananicy_restarts_only_when_its_rules_package_changed(self):
        tasks = yaml.safe_load((ROLES / "gaming/tasks/main.yml").read_text())
        block = next(task for task in tasks if "block" in task)["block"]
        task = next(t for t in block if t["name"].startswith("Restart ananicy-cpp"))
        task = {
            "name": task["name"],
            "when": task["when"],
            "ansible.builtin.debug": {"msg": "ANANICY RESTART"},
        }
        defaults = yaml.safe_load((ROLES / "gaming/defaults/main.yml").read_text())

        def run(changed):
            return self.run_play(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "vars": {
                            "packages_changed_this_run": changed,
                            "gaming_ananicy_rule_packages": defaults[
                                "gaming_ananicy_rule_packages"
                            ],
                        },
                        "tasks": [task],
                    }
                ]
            )

        self.assertIn("ANANICY RESTART", run(["cachyos-ananicy-rules"]))
        self.assertNotIn("ANANICY RESTART", run(["jq"]))

    # Handlers share one namespace per play: a notify reaches only the last
    # role's handler of that name, so another role's message would be shown.
    def test_handler_names_are_unique_across_roles(self):
        seen = {}
        for path in sorted(ROLES.glob("*/handlers/main.yml")):
            for handler in yaml.safe_load(path.read_text()) or []:
                listen = handler.get("listen", [])
                topics = [listen] if isinstance(listen, str) else listen
                for name in [handler["name"], *topics]:
                    role = path.parts[-3]
                    if name in seen:
                        self.fail(f"{name!r} is in {seen[name]} and {role}")
                    seen[name] = role

    def test_sched_ext_units_are_stopped_only_when_installed(self):
        tasks = yaml.safe_load((ROLES / "gaming/tasks/main.yml").read_text())
        block = next(task for task in tasks if "block" in task)["block"]
        task = next(t for t in block if t["name"].startswith("Stop the sched-ext"))
        self.assertEqual(
            {
                key: task["ansible.builtin.systemd_service"][key]
                for key in ("state", "enabled", "masked")
            },
            {"state": "stopped", "enabled": False, "masked": True},
        )
        defaults = yaml.safe_load((ROLES / "gaming/defaults/main.yml").read_text())
        output = self.run_play(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "gaming_sched_ext_units": defaults["gaming_sched_ext_units"],
                        "ansible_facts": {
                            "services": {
                                "scx_loader.service": {"status": "enabled"},
                                "ananicy-cpp.service": {"status": "enabled"},
                            }
                        },
                    },
                    "tasks": [
                        {
                            "name": task["name"],
                            "loop": task["loop"],
                            "ansible.builtin.debug": {"msg": "STOP {{ item }}"},
                        }
                    ],
                }
            ]
        )
        self.assertIn("STOP scx_loader.service", output)
        self.assertNotIn("STOP scx.service", output)
        self.assertNotIn("STOP ananicy", output)

    # Without a before snapshot nothing may count as changed, or every run
    # would restart services that react to package changes.
    def test_package_changes_need_a_before_snapshot(self):
        task = next(
            task
            for task in yaml.safe_load((ROLES / "packages/tasks/apply.yml").read_text())
            if task["name"] == "Snapshot installed packages after installation"
        )
        task.pop("when", None)
        task.pop("tags", None)
        packages = {"jq": [{"version": "1.7", "release": "1", "arch": "x86_64"}]}
        play = {
            "hosts": "localhost",
            "connection": "local",
            "gather_facts": False,
            "vars": {"ansible_facts": {"packages": packages}},
            "tasks": [
                task,
                {
                    "ansible.builtin.assert": {
                        "that": "packages_changed_this_run == expected"
                    }
                },
            ],
        }
        self.run_play([{**play, "vars": {**play["vars"], "expected": []}}])
        self.run_play(
            [
                {
                    **play,
                    "vars": {
                        **play["vars"],
                        "packages_facts_before": {},
                        "expected": ["jq"],
                    },
                }
            ]
        )


if __name__ == "__main__":
    unittest.main()
