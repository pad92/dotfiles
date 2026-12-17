import json
import re
import unittest
from collections import Counter
from pathlib import Path

import yaml
from ansible_test_environment import load_module

PACKAGE_VARS = Path(__file__).parents[1] / "ansible/roles/packages/vars/archlinux.yml"
DOTFILES_DEFAULTS = (
    Path(__file__).parents[1] / "ansible/roles/dotfiles/defaults/main.yml"
)
MAKO_CONFIG = (
    Path(__file__).parents[1]
    / "ansible/roles/dotfiles/templates/home/.config/mako/config.j2"
)
# Arch package providing the program behind each user unit the dotfiles role
# enables. Adding a unit to the role without listing its package here fails.
GRAPHICAL_UNIT_PACKAGES = {
    "appimage-integrate.path": "7zip",
    "appimage-integrate.service": "7zip",
    "awww.service": "awww",
    "awww_random.timer": "awww",
    "hypridle.service": "hypridle",
    "mako.service": "mako",
    "swayosd-server.service": "swayosd",
    "waybar.service": "waybar",
}
FONT_FAMILY_PACKAGES = {"DejaVu Sans": "ttf-dejavu"}
RECORD_SCRIPT = (
    Path(__file__).parents[1] / "ansible/roles/dotfiles/files/home/.bin/hypr-record.sh"
)
# Arch package providing each command hypr-record.sh needs to record at all.
# Optional helpers (notify-send, wl-copy, xdg-user-dir) are not listed.
RECORD_COMMAND_PACKAGES = {
    "wf-recorder": "wf-recorder",
    "hyprctl": "hyprland",
    "jq": "jq",
    "slurp": "slurp",
}
ZED_TASKS = (
    Path(__file__).parents[1]
    / "ansible/roles/dotfiles/files/home/.config/zed/tasks.json"
)
VAULT_TOGGLE_SCRIPT = (
    Path(__file__).parents[1] / "ansible/roles/dotfiles/files/home/.bin/vault-toggle"
)
# Arch package providing each command vault-toggle runs. 10_sre_devops
# installs them together with zed, which runs the "vault: toggle" task.
VAULT_TOGGLE_COMMAND_PACKAGES = {
    "ansible-vault": "ansible-core",
    "ansible-config": "ansible-core",
    "git": "git",
}
STEAM_OPTIMIZE_SCRIPT = (
    Path(__file__).parents[1] / "ansible/roles/dotfiles/files/home/.bin/steam-optimize"
)
# Package providing each optional runtime of steam-optimize, and the group that
# installs it: the installer imports vdf, --dpi runs razer-cli.
STEAM_OPTIMIZE_RUNTIME_PACKAGES = {
    "import vdf": ("21_steam", "python-vdf"),
    '"razer-cli"': ("25_razer", "razer-cli"),
}
# Package groups whose GPUs the lact role configures.
LACT_GPU_GROUPS = ("08_amd", "09_nvidia_modern")
CACHYOS_VARS = Path(__file__).parents[1] / "ansible/roles/packages/vars/cachyos.yml"
FILTER_PATH = Path(__file__).parents[1] / "ansible/filter_plugins/dotfiles.py"
FILTERS = load_module("dotfiles_filters", FILTER_PATH)
PACKAGE_NAME = re.compile(r"^[a-z0-9@._+-]+$")
ALLOWED_CROSS_GROUP_DUPLICATES = {
    # A host with an AMD and an NVIDIA GPU selects both groups.
    "lact",
    "libva-nvidia-driver",
    "nvidia-container-toolkit",
    "nvidia-prime",
}
# 22_obs is a standalone profile (site.yml --tags obs) that runs without the base
# and Hyprland groups, so it repeats exactly the runtime OBS needs from them.
OBS_PROFILE_SHARED_PACKAGES = {
    "pipewire-pulse",
    "qt6-wayland",
    "wireplumber",
    "xdg-desktop-portal-hyprland",
}
AUTOSTART = DOTFILES_DEFAULTS.parents[1] / "files/home/.config/autostart"
# Command of each XDG autostart entry the dotfiles role deploys.
AUTOSTART_COMMAND_PACKAGES = {"nm-applet": "network-manager-applet"}
PROHIBITED_PACKAGE_NAMES = {
    # Conflicts with power-profiles-daemon (27_power_profiles); make clean
    # reports auto-cpufreq while it is still installed and uninstalls tlp
    # (RETIRED_PACKAGES).
    "auto-cpufreq",
    "hunspell-fr",
    "lib32-libvdpau",
    "libva-vdpau-driver",
    "man",
    "mlocate",
    "p7zip",
    # Its `realtime` group lets every process of the user lower its nice
    # value: Chromium and Electron then raise their threads to -8, the
    # processes they start inherit it, and a CPU-heavy job started from them
    # takes the CPU from a WebRTC call. rtkit gives PipeWire real-time
    # scheduling instead.
    "realtime-privileges",
    "tlp",
    "xf86-video-intel",
}


class ArchPackageGroupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = yaml.safe_load(PACKAGE_VARS.read_text(encoding="utf-8"))[
            "packages_family_groups"
        ]["Archlinux"]

    def test_lists_are_sorted_unique_and_well_formed(self):
        for group_name, packages in self.groups.items():
            with self.subTest(group=group_name):
                self.assertTrue(packages, "package group must not be empty")
                self.assertEqual(packages, sorted(packages))
                self.assertEqual(len(packages), len(set(packages)))
                self.assertTrue(all(PACKAGE_NAME.fullmatch(pkg) for pkg in packages))

    def test_only_hardware_profile_overlaps_are_allowed(self):
        packages = [package for group in self.groups.values() for package in group]
        duplicates = {
            package for package, count in Counter(packages).items() if count > 1
        }

        self.assertEqual(
            duplicates, ALLOWED_CROSS_GROUP_DUPLICATES | OBS_PROFILE_SHARED_PACKAGES
        )

    def test_obs_profile_leaves_the_onnxruntime_provider_free(self):
        # Pinning one provider conflicts with another already installed
        # (onnxruntime-cpu vs onnxruntime-opt-cuda).
        self.assertFalse(
            [name for name in self.groups["22_obs"] if name.startswith("onnxruntime")]
        )

    def test_obs_profile_only_shares_its_declared_runtime(self):
        obs = set(self.groups["22_obs"])
        others = {
            package
            for name, packages in self.groups.items()
            if name != "22_obs"
            for package in packages
        }
        self.assertEqual(obs & others, OBS_PROFILE_SHARED_PACKAGES)
        self.assertTrue(
            {
                "obs-backgroundremoval",
                "obs-studio",
                "simde",
                "ttf-montserrat",
                "v4l2loopback-dkms",
            }.issubset(obs)
        )

    def test_prohibited_package_names_are_not_reintroduced(self):
        packages = {package for group in self.groups.values() for package in group}
        self.assertTrue(PROHIBITED_PACKAGE_NAMES.isdisjoint(packages))

    def test_steam_contains_the_complete_gaming_stack(self):
        steam = set(self.groups["21_steam"])
        self.assertIn("ananicy-cpp", steam)
        self.assertTrue(
            {
                "cachyos-ananicy-rules",
                "cachyos-settings",
                "proton-cachyos-slr",
            }.isdisjoint(steam)
        )
        self.assertNotIn("gamemode", steam)
        for name, packages in self.groups.items():
            if name != "27_power_profiles":
                self.assertNotIn("power-profiles-daemon", packages)

    def test_power_profiles_group_installs_what_gaming_and_cpu_power_need(self):
        power = set(self.groups["27_power_profiles"])
        self.assertEqual(power, {"power-profiles-daemon", "python-gobject"})
        cpu_power = yaml.safe_load(
            (
                Path(__file__).parents[1] / "ansible/roles/cpu_power/defaults/main.yml"
            ).read_text()
        )
        self.assertEqual(cpu_power["cpu_power_ppd_group"], "27_power_profiles")
        workstation = yaml.safe_load(
            (
                Path(__file__).parents[1] / "ansible/group_vars/all/packages.yml"
            ).read_text()
        )["packages_workstation_groups"]
        self.assertIn("27_power_profiles", workstation)
        # gaming checks these packages; every one must come from a group a
        # Steam host selects, or its check could never pass.
        required = yaml.safe_load(
            (
                Path(__file__).parents[1] / "ansible/roles/packages/defaults/main.yml"
            ).read_text()
        )["packages_gaming_required_packages"]
        self.assertTrue(set(required) <= set(self.groups["21_steam"]) | power)

    def default_group_packages(self):
        default_groups = yaml.safe_load(PACKAGE_VARS.read_text(encoding="utf-8"))[
            "packages_default_groups"
        ]
        return {package for group in default_groups for package in self.groups[group]}

    def test_default_groups_install_every_enabled_graphical_unit(self):
        units = yaml.safe_load(DOTFILES_DEFAULTS.read_text(encoding="utf-8"))[
            "dotfiles_systemd_graphical_units"
        ]
        self.assertEqual(set(units), set(GRAPHICAL_UNIT_PACKAGES))
        installed = self.default_group_packages()
        for unit in units:
            with self.subTest(unit=unit):
                self.assertIn(GRAPHICAL_UNIT_PACKAGES[unit], installed)

    # An entry whose command no group installs fails at every session start.
    def test_default_groups_install_every_autostart_command(self):
        commands = {
            re.search(r"^Exec=(\S+)", entry.read_text(), re.MULTILINE).group(1)
            for entry in AUTOSTART.glob("*.desktop")
        }
        self.assertEqual(commands, set(AUTOSTART_COMMAND_PACKAGES))
        installed = self.default_group_packages()
        for command, package in AUTOSTART_COMMAND_PACKAGES.items():
            with self.subTest(command=command):
                self.assertIn(package, installed)

    def test_default_groups_install_every_screen_recording_dependency(self):
        script = RECORD_SCRIPT.read_text(encoding="utf-8")
        required = set(re.findall(r"^\s*require (.+)$", script, re.MULTILINE))
        commands = {
            word.strip('"').replace("$RECORDER", "wf-recorder")
            for line in required
            for word in line.split()
        }
        self.assertEqual(commands, set(RECORD_COMMAND_PACKAGES))
        installed = self.default_group_packages()
        for command, package in RECORD_COMMAND_PACKAGES.items():
            with self.subTest(command=command):
                self.assertIn(package, installed)

    def test_sre_devops_installs_zed_and_the_vault_toggle_runtime(self):
        tasks = json.loads(ZED_TASKS.read_text(encoding="utf-8"))
        commands = {task["command"] for task in tasks}
        self.assertEqual(commands, {"$HOME/.bin/vault-toggle"})
        script = VAULT_TOGGLE_SCRIPT.read_text(encoding="utf-8")
        for command in VAULT_TOGGLE_COMMAND_PACKAGES:
            with self.subTest(command=command):
                self.assertRegex(script, rf"(?m)^[^#\n]*\b{re.escape(command)}\b")
        packages = set(self.groups["10_sre_devops"])
        self.assertIn("zed", packages)
        for command, package in VAULT_TOGGLE_COMMAND_PACKAGES.items():
            with self.subTest(command=command):
                self.assertIn(package, packages)

    def test_default_groups_install_rtkit_with_pipewire(self):
        # Without realtime-privileges, rtkit is the only way PipeWire gets
        # real-time scheduling. It is only an optional dependency of
        # pipewire, so the list must name it.
        installed = self.default_group_packages()
        self.assertIn("pipewire", installed)
        self.assertIn("rtkit", installed)

    def test_apps_install_speech_dispatcher_with_a_voice(self):
        # speech-dispatcher has no voice of its own: every synthesizer is an
        # optional dependency, so the group must name one next to it.
        packages = set(self.groups["20_apps"])
        self.assertIn("speech-dispatcher", packages)
        self.assertIn("espeak-ng", packages)
        self.assertIn("piper-tts", packages)

    def test_onnxruntime_variants_are_chosen_by_the_role_not_the_lists(self):
        # The variants conflict: a group that pinned one would fight the
        # variant the packages role picks from the GPU groups.
        pinned = {
            group: [name for name in packages if "onnxruntime" in name]
            for group, packages in self.groups.items()
        }
        self.assertEqual({group: names for group, names in pinned.items() if names}, {})
        defaults = yaml.safe_load(
            (PACKAGE_VARS.parents[1] / "defaults/main.yml").read_text(encoding="utf-8")
        )
        self.assertIn(defaults["packages_onnxruntime_cuda_group"], self.groups)
        for consumer in defaults["packages_onnxruntime_consumers"]:
            with self.subTest(consumer=consumer):
                self.assertTrue(
                    any(consumer in packages for packages in self.groups.values())
                )
        cuda, cpu = (
            defaults["packages_onnxruntime_variants"][k] for k in ("cuda", "cpu")
        )
        # Each variant replaces both the library and its Python binding.
        self.assertEqual(len(cuda), 2)
        self.assertEqual(len(cpu), 2)
        self.assertFalse(set(cuda) & set(cpu))

    def test_nvidia_dkms_package_is_listed_and_distinct_from_prebuilt_modules(self):
        defaults = yaml.safe_load(
            (PACKAGE_VARS.parents[1] / "defaults/main.yml").read_text(encoding="utf-8")
        )
        dkms = defaults["packages_nvidia_dkms_package"]
        modules = defaults["packages_nvidia_prebuilt_modules"]
        # The swap only acts on a package that a group actually selects.
        self.assertIn(dkms, self.groups["09_nvidia_modern"])
        self.assertNotIn(dkms, modules.values())
        for module in modules.values():
            with self.subTest(module=module):
                self.assertFalse(
                    any(module in packages for packages in self.groups.values())
                )

    def test_default_groups_install_the_notification_font(self):
        font = next(
            line.split("=", 1)[1]
            for line in MAKO_CONFIG.read_text(encoding="utf-8").splitlines()
            if line.startswith("font=")
        )
        family = font.rsplit(" ", 1)[0]
        self.assertIn(family, FONT_FAMILY_PACKAGES)
        self.assertIn(FONT_FAMILY_PACKAGES[family], self.default_group_packages())

    def test_steam_groups_install_the_steam_optimize_runtime(self):
        script = STEAM_OPTIMIZE_SCRIPT.read_text(encoding="utf-8")
        for usage, (group, package) in STEAM_OPTIMIZE_RUNTIME_PACKAGES.items():
            with self.subTest(package=package):
                self.assertIn(usage, script)
                self.assertIn(package, self.groups[group])

    def test_lact_comes_with_the_gpu_groups_its_role_configures(self):
        # The lact role sets profiles for amdgpu and the modern NVIDIA driver,
        # and only on a host where lactd.service is installed.
        for group in LACT_GPU_GROUPS:
            with self.subTest(group=group):
                self.assertIn("lact", self.groups[group])
        for group in ("07_intel_legacy", "08_intel_modern"):
            with self.subTest(group=group):
                self.assertNotIn("lact", self.groups[group])

    def test_cachyos_only_gaming_packages_are_distribution_overrides(self):
        overrides = yaml.safe_load(CACHYOS_VARS.read_text(encoding="utf-8"))[
            "packages_distribution_family_group_overrides"
        ]
        cachyos_steam = overrides["Archlinux"]["21_steam"]

        self.assertTrue(
            {
                "cachyos-ananicy-rules",
                "cachyos-settings",
                "proton-cachyos-slr",
            }.issubset(cachyos_steam)
        )
        self.assertTrue(set(self.groups["21_steam"]).issubset(cachyos_steam))

    def test_sysfs_fallback_does_not_guess_nvidia_generation(self):
        devices = [{"class": "0x030000", "vendor": "0x10de", "device": "0x1b80"}]
        self.assertEqual(FILTERS.detect_sysfs_graphics_groups(devices), [])

    def test_sysfs_fallback_still_selects_unambiguous_amd_group(self):
        devices = [{"class": "0x030000", "vendor": "0x1002", "device": "0x73df"}]
        self.assertEqual(FILTERS.detect_sysfs_graphics_groups(devices), ["08_amd"])

    def test_lspci_fallback_does_not_guess_unknown_nvidia_generation(self):
        pci_device = "VGA compatible controller [0300] [10de:9999]"
        self.assertEqual(FILTERS.detect_graphics_groups(pci_device), [])

    def test_lspci_fallback_recognizes_a_known_modern_nvidia_gpu(self):
        pci_device = "NVIDIA GeForce RTX 4070 [0300] [10de:2786]"
        self.assertEqual(
            FILTERS.detect_graphics_groups(pci_device), ["09_nvidia_modern"]
        )


if __name__ == "__main__":
    unittest.main()
