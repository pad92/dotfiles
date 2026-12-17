"""Run package selection and unit deployment with isolated target state."""

import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import ROOT, run_playbook

ROLES = ROOT / "ansible/roles"


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class AnsibleRegressionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def run_play(self, plays, inventory="localhost,", *arguments):
        playbook = self.directory / "play.yml"
        playbook.write_text(yaml.safe_dump(plays))
        result = run_playbook(
            playbook,
            *arguments,
            cwd=ROOT,
            env={
                **os.environ,
                "ANSIBLE_LOCAL_TEMP": str(self.directory / "ansible"),
                # Ansible ignores ansible.cfg in a world-writable directory,
                # such as the CI checkout, so the filters are named here.
                "ANSIBLE_FILTER_PLUGINS": str(ROOT / "ansible/filter_plugins"),
            },
            inventory=inventory,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_family_and_distribution_variables_produce_default_groups(self):
        selection = yaml.safe_load((ROLES / "packages/tasks/select.yml").read_text())
        default_task = next(
            task
            for task in selection
            if task["name"] == "Build default package group selection"
        )
        cases = [
            ("Archlinux", "Archlinux", "rolling", "rolling"),
            ("Archlinux", "CachyOS", "rolling", "rolling"),
        ]
        plays = []
        for index, (family, distribution, version, major) in enumerate(cases):
            checks = [
                "packages_group_defaults == expected_groups",
                (
                    "('cachyos-settings' in packages_family_groups.Archlinux['21_steam']) "
                    "== (ansible_facts.distribution == 'CachyOS')"
                ),
            ]
            plays.append(
                {
                    "hosts": f"case{index}",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_facts": {
                            "os_family": family,
                            "distribution": distribution,
                            "distribution_version": version,
                            "distribution_major_version": major,
                        },
                        "packages_detected_graphics_groups": ["08_amd"],
                        "expected_groups": [
                            "01_base",
                            "03_gtk",
                            "08_amd",
                            "11_hyprland",
                        ],
                    },
                    "tasks": [
                        {
                            "ansible.builtin.include_role": {
                                "name": str(ROLES / "packages"),
                                "tasks_from": "load_platform_vars",
                                "public": True,
                            }
                        },
                        default_task,
                        {"ansible.builtin.assert": {"that": checks}},
                    ],
                }
            )
        self.run_play(plays, ",".join(f"case{i}" for i in range(len(cases))) + ",")

    def test_changed_units_use_try_restart_including_dropins(self):
        source = self.directory / "source/.config/systemd/user"
        source.mkdir(parents=True)
        for unit in [
            "awww.service",
            "awww_random.timer",
            "proton-pass-ssh-agent.service",
        ]:
            (source / unit).write_text("[Unit]\nDescription=Initial\n")
        for unit in ["mako.service", "hypridle.service"]:
            dropin = source / f"{unit}.d"
            dropin.mkdir()
            (dropin / "10-test.conf").write_text("[Service]\nEnvironment=TEST=before\n")
        (source / "default.target.wants").mkdir()
        links = {
            "pulseaudio.service": "/dev/null",
            "pipewire-session-manager.service": "/usr/lib/systemd/user/wireplumber.service",
            "default.target.wants/proton-pass-ssh-agent.service": "../proton-pass-ssh-agent.service",
            "default.target.wants/missing.service": "/nonexistent/dotfiles-test.service",
        }
        for name, destination in links.items():
            (source / name).symlink_to(destination)
        binary = self.directory / "bin"
        binary.mkdir()
        log = self.directory / "systemctl.jsonl"
        systemctl = binary / "systemctl"
        systemctl.write_text("""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
args = sys.argv[1:]
with Path(os.environ['SYSTEMCTL_TEST_LOG']).open('a') as stream:
    stream.write(json.dumps(args) + '\\n')
if 'show' in args:
    active = 'inactive' if args[-1] == 'hypridle.service' else 'active'
    print(f'LoadState=loaded\\nActiveState={active}\\nCanReload=yes\\nNeedDaemonReload=no')
""")
        systemctl.chmod(0o755)
        plays = [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "environment": {
                    "PATH": f"{binary}:{os.environ['PATH']}",
                    "SYSTEMCTL_TEST_LOG": str(log),
                },
                "vars": {
                    "dotfiles_source_root": str(self.directory / "source"),
                    "dotfiles_home": str(self.directory / "target"),
                    "dotfiles_systemd_graphical_units": [],
                },
                "tasks": [
                    {
                        "ansible.builtin.include_role": {
                            "name": str(ROLES / "dotfiles"),
                            "tasks_from": "user_systemd",
                        }
                    }
                ],
            }
        ]
        initial = self.run_play(plays)
        self.assertNotIn('"atime":', initial.stdout)
        target = self.directory / "target/.config/systemd/user"
        for name, destination in links.items():
            self.assertTrue((target / name).is_symlink(), name)
            self.assertEqual(str((target / name).readlink()), destination)
        log.write_text("")
        (source / "awww_random.timer").write_text("[Unit]\nDescription=Updated\n")
        for unit in ["mako.service", "hypridle.service"]:
            (source / f"{unit}.d/10-test.conf").write_text(
                "[Service]\nEnvironment=TEST=after\n"
            )
        self.run_play(plays)
        calls = [json.loads(line) for line in log.read_text().splitlines()]
        actions = [args for args in calls if "show" not in args]
        self.assertEqual(actions[0], ["--user", "daemon-reload"])
        self.assertEqual(len(actions), 2)
        self.assertEqual(actions[1][:3], ["--user", "--no-block", "try-restart"])
        self.assertCountEqual(
            actions[1][3:],
            ["awww_random.timer", "mako.service", "hypridle.service"],
        )
        # Changing only an alias must reload the manager, without restarting units.
        log.write_text("")
        alias = "pipewire-session-manager.service"
        (source / alias).unlink()
        (source / alias).symlink_to("/nonexistent/alternate-session-manager.service")
        self.run_play(plays)
        self.assertEqual((target / alias).readlink(), (source / alias).readlink())
        self.assertEqual(
            [json.loads(line) for line in log.read_text().splitlines()],
            [["--user", "daemon-reload"]],
        )
        log.write_text("")
        result = self.run_play(plays)
        self.assertRegex(result.stdout, r"changed=0\b")
        self.assertEqual(log.read_text(), "")
        # A real file at a link destination must survive a failed deployment.
        mask = target / "pulseaudio.service"
        mask.unlink()
        mask.write_text("Existing local configuration\n")
        with self.assertRaisesRegex(AssertionError, "Refusing to replace"):
            self.run_play(plays)
        self.assertEqual(mask.read_text(), "Existing local configuration\n")
        self.assertEqual(log.read_text(), "")

    def test_tracker_unit_links_are_not_shipped(self):
        user_units = ROLES / "dotfiles/files/home/.config/systemd/user"
        shipped = [
            path.relative_to(user_units)
            for path in user_units.rglob("*")
            if path.is_symlink() and "tracker-miner" in str(path.readlink())
        ]
        self.assertEqual(shipped, [])

    def test_openrazer_is_enabled_only_for_the_razer_group(self):
        user_units = ROLES / "dotfiles/files/home/.config/systemd/user"
        # A shipped link would enable the daemon on every host.
        self.assertFalse(
            (user_units / "default.target.wants/openrazer-daemon.service").is_symlink()
        )
        (self.directory / "source/.config/systemd/user").mkdir(parents=True)
        unit = self.directory / "openrazer-daemon.service"
        binary = self.directory / "bin"
        binary.mkdir()
        log = self.directory / "systemctl.jsonl"
        systemctl = binary / "systemctl"
        systemctl.write_text("""#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path
args = sys.argv[1:]
with Path(os.environ['SYSTEMCTL_TEST_LOG']).open('a') as stream:
    stream.write(json.dumps(args) + '\\n')
if 'show' in args:
    print('LoadState=loaded\\nActiveState=inactive\\nUnitFileState=disabled')
if 'is-enabled' in args:
    print('disabled')
    sys.exit(1)
""")
        systemctl.chmod(0o755)
        cases = {
            "razer group and installed unit": (["21_steam", "25_razer"], True, True),
            "gaming without a Razer device": (["21_steam"], True, False),
            "razer group before the package": (["21_steam", "25_razer"], False, False),
        }
        for label, (groups, installed, enabled) in cases.items():
            with self.subTest(label):
                log.write_text("")
                unit.unlink(missing_ok=True)
                if installed:
                    unit.write_text("[Unit]\nDescription=OpenRazer\n")
                plays = [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": False,
                        "environment": {
                            "PATH": f"{binary}:{os.environ['PATH']}",
                            "SYSTEMCTL_TEST_LOG": str(log),
                        },
                        "vars": {
                            "dotfiles_source_root": str(self.directory / "source"),
                            "dotfiles_home": str(self.directory / "target"),
                            "dotfiles_systemd_graphical_units": [],
                            "dotfiles_openrazer_unit": str(unit),
                            "packages_selected_groups": groups,
                        },
                        "tasks": [
                            {
                                "ansible.builtin.include_role": {
                                    "name": str(ROLES / "dotfiles"),
                                    "tasks_from": "user_systemd",
                                }
                            }
                        ],
                    }
                ]
                self.run_play(plays)
                calls = [
                    json.loads(line)
                    for line in log.read_text().splitlines()
                    if "openrazer-daemon.service" in line
                ]
                enables = [call for call in calls if "enable" in call]
                self.assertEqual(bool(enables), enabled, calls)
                if enabled:
                    self.assertIn("--user", enables[0])
                # Starting it before the plugdev login would only fail.
                self.assertFalse(
                    [call for call in calls if {"start", "restart"} & set(call)],
                    calls,
                )

    def test_razer_group_installs_the_dkms_driver_and_joins_plugdev(self):
        groups = yaml.safe_load((ROLES / "packages/vars/archlinux.yml").read_text())
        razer = groups["packages_family_groups"]["Archlinux"]["25_razer"]
        # dkms_kernel_headers reads only the desired list, not dependencies.
        self.assertIn("openrazer-driver-dkms", razer)
        self.assertIn("python-openrazer", razer)
        services = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        by_group = services["package_services_user_groups_by_group"]["Archlinux"]
        self.assertEqual(by_group["25_razer"], ["plugdev"])
        defaults = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
        self.assertEqual(defaults["packages_razer_usb_vendor_id"], "1532")

    def fake_pacman_play(self, script, tasks, variables):
        """Run tasks against a fake pacman that logs its arguments."""
        bin_dir = self.directory / "bin"
        bin_dir.mkdir()
        log = self.directory / "pacman.log"
        log.touch()
        pacman = bin_dir / "pacman"
        pacman.write_text(f'#!/bin/sh\necho "$*" >> "{log}"\n{script}')
        pacman.chmod(0o755)
        defaults = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
        play = [
            {
                "hosts": "localhost",
                "connection": "local",
                "gather_facts": False,
                "vars": {
                    "ansible_facts": {"os_family": "Archlinux"},
                    "packages_selected_groups": ["09_nvidia_modern"],
                    "packages_nvidia_dkms_package": defaults[
                        "packages_nvidia_dkms_package"
                    ],
                    "packages_nvidia_prebuilt_modules": defaults[
                        "packages_nvidia_prebuilt_modules"
                    ],
                    **variables,
                },
                "environment": {"PATH": f"{bin_dir}:{os.environ['PATH']}"},
                "tasks": tasks,
            }
        ]
        playbook = self.directory / "play.yml"
        playbook.write_text(yaml.safe_dump(play))
        result = run_playbook(
            playbook,
            cwd=ROOT,
            env={
                **os.environ,
                "ANSIBLE_LOCAL_TEMP": str(self.directory / "ansible"),
                "ANSIBLE_FILTER_PLUGINS": str(ROOT / "ansible/filter_plugins"),
            },
        )
        return result, log.read_text().splitlines()

    @staticmethod
    def tasks_from(name, first, count):
        tasks = yaml.safe_load((ROLES / f"packages/tasks/{name}").read_text())
        start = [task["name"] for task in tasks].index(first)
        return tasks[start : start + count]

    def run_swap(self, swap, script="exit 0\n"):
        return self.fake_pacman_play(
            script,
            self.tasks_from("apply.yml", "Swap the NVIDIA kernel module packages", 1),
            {"packages_nvidia_swap": swap},
        )

    def test_nvidia_swap_downloads_then_removes_then_installs(self):
        result, calls = self.run_swap(
            {
                "remove": ["nvidia-open-dkms"],
                "install": ["nvidia-open", "nvidia-open-lts"],
            }
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            calls,
            [
                "-Sw --noconfirm -- nvidia-open nvidia-open-lts",
                "-R --noconfirm -- nvidia-open-dkms",
                "-S --noconfirm --needed -- nvidia-open nvidia-open-lts",
            ],
        )

    def test_failed_nvidia_swap_puts_the_removed_packages_back(self):
        # The install of nvidia-open-dkms fails; the prebuilt modules return.
        script = '[ "$1 $5" = "-S nvidia-open-dkms" ] && exit 1\nexit 0\n'
        result, calls = self.run_swap(
            {
                "remove": ["nvidia-open", "nvidia-open-lts"],
                "install": ["nvidia-open-dkms"],
            },
            script,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(
            calls[-1], "-S --noconfirm --needed -- nvidia-open nvidia-open-lts"
        )
        self.assertIn("The removed packages are installed again", result.stdout)

    def test_unrecoverable_nvidia_swap_says_to_reinstall_by_hand(self):
        # An AUR provider cannot come back from the repositories.
        script = '[ "$1" = -S ] && exit 1\nexit 0\n'
        result, calls = self.run_swap(
            {"remove": ["nvidia-open-dkms-git"], "install": ["nvidia-open-lts"]}, script
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-1], "-S --noconfirm --needed -- nvidia-open-dkms-git")
        self.assertIn("install them by hand", result.stdout)

    def test_nvidia_swap_plan_reads_what_pacman_reports(self):
        tasks = self.tasks_from(
            "install.yml",
            "Find the installed package that provides the NVIDIA DKMS module",
            3,
        )
        # pacman -Qq resolves provides, as the real pacman does.
        dkms_installed = (
            'case "$3" in nvidia-open-dkms|nvidia-open) echo nvidia-open-dkms; exit 0;; esac\n'
            "exit 1\n"
        )
        prebuilt_installed = (
            '[ "$3" = nvidia-open-dkms ] && exit 1\n'
            "echo nvidia-open; echo nvidia-open-lts; exit 0\n"
        )
        aur_installed = (
            'case "$3" in nvidia-open-dkms|nvidia-open) echo nvidia-open-dkms-git; exit 0;; esac\n'
            "exit 1\n"
        )
        cases = [
            (
                dkms_installed,
                ["nvidia-open", "nvidia-open-lts"],
                {
                    "remove": ["nvidia-open-dkms"],
                    "install": ["nvidia-open", "nvidia-open-lts"],
                },
            ),
            (
                prebuilt_installed,
                ["nvidia-open-dkms"],
                {
                    "remove": ["nvidia-open", "nvidia-open-lts"],
                    "install": ["nvidia-open-dkms"],
                },
            ),
            (
                aur_installed,
                ["nvidia-open-lts"],
                {"remove": ["nvidia-open-dkms-git"], "install": ["nvidia-open-lts"]},
            ),
            (dkms_installed, ["nvidia-open-dkms"], {}),
        ]
        for script, desired, expected in cases:
            with self.subTest(desired=desired, expected=expected):
                self.setUp()
                result, _ = self.fake_pacman_play(
                    script,
                    tasks
                    + [
                        {
                            "ansible.builtin.assert": {
                                "that": ["packages_nvidia_swap == expected"]
                            }
                        }
                    ],
                    {"packages_desired": desired, "expected": expected},
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_nvidia_swap_runs_before_the_generic_install(self):
        # The generic install would hit the pacman conflict under --noconfirm.
        names = [
            task["name"]
            for task in yaml.safe_load((ROLES / "packages/tasks/apply.yml").read_text())
        ]
        self.assertLess(
            names.index("Swap the NVIDIA kernel module packages"),
            names.index("Install selected packages from Arch repositories"),
        )

    def test_prebuilt_nvidia_modules_need_every_kernel_mapped(self):
        task = self.tasks_from(
            "select.yml",
            "Use prebuilt NVIDIA modules when every installed kernel has one",
            1,
        )[0]
        defaults = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
        desired = ["nvidia-open-dkms", "nvidia-utils", "v4l2loopback-dkms"]
        prebuilt = [
            "nvidia-open",
            "nvidia-open-lts",
            "nvidia-utils",
            "v4l2loopback-dkms",
        ]
        # (owner lookup rc, owners, installed prebuilt modules, expected)
        cases = [
            (0, ["linux-lts", "linux", "linux"], [], prebuilt),
            (
                0,
                ["linux-lts", "linux-zen"],
                ["nvidia-open", "nvidia-open-lts"],
                desired,
            ),
            (1, ["linux-lts"], [], desired),
            # An unowned kernel image leaves the installed modules alone.
            (1, ["linux-lts"], ["nvidia-open", "nvidia-open-lts"], prebuilt),
        ]
        plays = []
        for index, (rc, owners, installed, expected) in enumerate(cases):
            plays.append(
                {
                    "hosts": f"case{index}",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "ansible_facts": {"os_family": "Archlinux"},
                        "packages_nvidia_dkms_package": defaults[
                            "packages_nvidia_dkms_package"
                        ],
                        "packages_nvidia_prebuilt_modules": defaults[
                            "packages_nvidia_prebuilt_modules"
                        ],
                        "packages_desired": desired,
                        "packages_kernel_packages": {"rc": rc, "stdout_lines": owners},
                        "packages_nvidia_prebuilt_installed": {
                            "stdout_lines": installed
                        },
                        "expected": expected,
                    },
                    "tasks": [
                        task,
                        {
                            "ansible.builtin.assert": {
                                "that": ["packages_desired == expected"]
                            }
                        },
                    ],
                }
            )
        self.run_play(plays, ",".join(f"case{i}" for i in range(len(cases))) + ",")

    def test_swayosd_libinput_backend_is_enabled_with_hyprland(self):
        services = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        by_group = services["package_services_by_group"]["Archlinux"]
        self.assertIn("swayosd-libinput-backend.service", by_group["11_hyprland"])

    def test_razer_group_name_is_the_same_in_every_role(self):
        # The roles name the group separately; a rename that misses one would
        # silently skip plugdev or the daemon without failing any other test.
        packages = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
        group = packages["packages_razer_group"]
        required = packages["packages_razer_required_group"]
        family = yaml.safe_load((ROLES / "packages/vars/archlinux.yml").read_text())
        groups = family["packages_family_groups"]["Archlinux"]
        self.assertIn(group, groups)
        self.assertIn(required, groups)
        labels = yaml.safe_load((ROLES / "packages/vars/main.yml").read_text())
        self.assertIn(group, labels["packages_family_group_labels"])
        services = yaml.safe_load(
            (ROLES / "package_services/defaults/main.yml").read_text()
        )
        self.assertIn(
            group, services["package_services_user_groups_by_group"]["Archlinux"]
        )
        dotfiles = yaml.safe_load((ROLES / "dotfiles/defaults/main.yml").read_text())
        self.assertEqual(dotfiles["dotfiles_openrazer_group"], group)

    def test_razer_detection_reads_sysfs_and_keeps_a_recorded_group(self):
        selection = yaml.safe_load((ROLES / "packages/tasks/select.yml").read_text())
        names = [
            "Read USB vendor identifiers from sysfs",
            "Record whether a Razer device is connected",
            "Report a Razer detection that could not run",
            "Add the Razer group to a gaming selection",
        ]
        tasks = [next(t for t in selection if t["name"] == name) for name in names]
        defaults = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
        razer_defaults = {k: v for k, v in defaults.items() if "razer" in k}

        def sysfs(name, vendors):
            root = self.directory / name
            for index, vendor in enumerate(vendors):
                device = root / f"1-{index}"
                device.mkdir(parents=True)
                (device / "idVendor").write_text(vendor + "\n")
            # Interfaces have no idVendor and must not break the listing.
            (root / "1-0:1.0").mkdir(parents=True)
            return root

        gaming = ["01_base", "21_steam"]
        with_razer = [*gaming, "25_razer"]
        recorded = {"version": 1, "selected_groups": with_razer, "owned_packages": []}
        cases = {
            "razer plugged in": (sysfs("plugged", ["1d6b", "1532"]), {}, with_razer),
            "no razer, nothing recorded": (
                sysfs("absent", ["1d6b", "046d"]),
                {},
                gaming,
            ),
            "no razer, group recorded": (
                sysfs("recorded", ["1d6b"]),
                {"packages_state_data": recorded},
                with_razer,
            ),
            "no usb bus": (self.directory / "none", {}, gaming),
            "explicit selection": (
                sysfs("explicit", ["1532"]),
                {"packages_group_selection": gaming},
                gaming,
            ),
            "detection disabled": (
                sysfs("disabled", ["1532"]),
                {"packages_razer_detection": False, "packages_state_data": recorded},
                gaming,
            ),
            "not a gaming host": (sysfs("office", ["1532"]), {}, ["01_base"]),
        }
        if os.geteuid() != 0:
            # Root reads a mode 000 file, so this case needs a regular user.
            unreadable = sysfs("unreadable", ["1d6b", "1532"])
            (unreadable / "1-1/idVendor").chmod(0)
            self.addCleanup((unreadable / "1-1/idVendor").chmod, 0o644)
            cases["razer unreadable"] = (unreadable, {}, gaming)
        plays = []
        for index, (label, (root, extra, expected)) in enumerate(cases.items()):
            selected = ["01_base"] if label == "not a gaming host" else gaming
            checks = ["packages_selected_groups == expected_groups"]
            if label in ("explicit selection", "detection disabled"):
                checks.append("packages_usb_vendors is skipped")
            if label in ("no usb bus", "razer unreadable"):
                checks.append("packages_razer_present is not defined")
            plays.append(
                {
                    "name": label,
                    "hosts": f"case{index}",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        **razer_defaults,
                        "ansible_facts": {"os_family": "Archlinux"},
                        "packages_usb_sysfs_devices": str(root),
                        "packages_selected_groups": selected,
                        "expected_groups": expected,
                        **extra,
                    },
                    "tasks": [*tasks, {"ansible.builtin.assert": {"that": checks}}],
                }
            )
        self.run_play(plays, ",".join(f"case{i}" for i in range(len(cases))) + ",")
