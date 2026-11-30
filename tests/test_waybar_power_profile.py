"""Exercise the Waybar power-profile module against a fake ppd and LACT."""

import json
import runpy
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "ansible/roles/dotfiles/files/home/.config/waybar/modules/power-profile"
API = runpy.run_path(str(MODULE))
POWER_ICONS = API["POWER_ICONS"]
GPU_ICONS = API["GPU_ICONS"]
LINKED = API["LINKED_GPU_PROFILES"]
GPU_PROFILES = ["Default", "Auto", "Adaptive", "PreferMaximumPerformance"]


class FakeSystem:
    """Answers the commands the module runs, and records them."""

    def __init__(
        self,
        ppd_active=True,
        power="balanced",
        offered=("performance", "balanced", "power-saver"),
        lact=True,
        gpu="Auto",
        gpu_profiles=GPU_PROFILES,
        get_fails=False,
        lact_set_fails=False,
    ):
        self.ppd_active = ppd_active
        self.power = power
        self.offered = offered
        self.lact = lact
        self.gpu = gpu
        self.gpu_profiles = gpu_profiles
        self.get_fails = get_fails
        self.lact_set_fails = lact_set_fails
        self.calls = []

    def ppd_listing(self):
        # The layout of `powerprofilesctl list`: a header per profile, `*`
        # on the active one, then indented details.
        return "\n".join(
            f"{'*' if name == self.power else ' '} {name}:\n"
            "    CpuDriver:\tintel_pstate\n"
            for name in self.offered
        )

    def __call__(self, arguments, **kwargs):
        self.calls.append(arguments)
        output = ""
        if arguments[0] == "systemctl":
            service = arguments[2]
            active = self.ppd_active or not service.startswith("power-profiles")
            output = (
                "LoadState=loaded\nActiveState=active\nSubState=running\n"
                if active
                else "LoadState=loaded\nActiveState=inactive\nSubState=dead\n"
            )
        elif arguments[0] == "powerprofilesctl":
            if not self.ppd_active:
                raise AssertionError("powerprofilesctl would start a stopped daemon")
            if arguments[1] == "get":
                if self.get_fails:
                    raise subprocess.TimeoutExpired(arguments, 2)
                output = self.power + "\n"
            elif arguments[1] == "list":
                output = self.ppd_listing()
            elif arguments[1] == "set":
                self.power = arguments[2]
        elif arguments[0] == "lact":
            if not self.lact:
                raise FileNotFoundError("lact")
            if arguments[3] == "list":
                output = "\n".join(self.gpu_profiles) + "\n"
            elif arguments[3] == "get":
                output = self.gpu + "\n"
            elif arguments[3] == "set":
                if self.lact_set_fails:
                    raise subprocess.CalledProcessError(1, arguments, stderr="busy")
                self.gpu = arguments[4]
        return subprocess.CompletedProcess(arguments, 0, output, "")

    def programs(self):
        return {call[0] for call in self.calls}


def run(action, system):
    with patch("subprocess.run", side_effect=system):
        return API[action]()


class PowerProfileStatusTests(unittest.TestCase):
    def test_shows_one_mode_with_both_profiles_in_the_tooltip(self):
        result = run("status", FakeSystem())

        self.assertEqual(result["text"], POWER_ICONS["balanced"])
        self.assertEqual(result["class"], "balanced")
        tooltip = result["tooltip"].splitlines()
        self.assertEqual(tooltip[0], "Power profile: balanced")
        self.assertIn("GPU profile (LACT): Auto", tooltip)
        self.assertIn("power-profiles-daemon: active (running)", tooltip)
        self.assertEqual(tooltip[-1], "click: next power mode")
        self.assertNotIn("right-click", result["tooltip"])

    def test_profile_sets_the_css_class(self):
        for profile in ("power-saver", "performance"):
            with self.subTest(profile=profile):
                result = run("status", FakeSystem(power=profile, gpu=LINKED[profile]))
                self.assertEqual(result["class"], profile)
                self.assertEqual(result["text"], POWER_ICONS[profile])
                self.assertNotIn("linked:", result["tooltip"])

    # A profile set with lact cli or the LACT window breaks the pair.
    def test_a_gpu_profile_changed_elsewhere_is_flagged(self):
        result = run("status", FakeSystem(power="power-saver", gpu="Auto"))

        self.assertIn(
            "GPU profile (LACT): Auto (not linked: power-saver goes with Adaptive)",
            result["tooltip"],
        )

    def test_a_stopped_daemon_is_never_started_by_a_query(self):
        system = FakeSystem(ppd_active=False)
        result = run("status", system)

        self.assertNotIn("powerprofilesctl", system.programs())
        self.assertEqual(result["text"], GPU_ICONS["Auto"])
        self.assertEqual(result["class"], "unavailable")
        self.assertIn("Power profile: unavailable", result["tooltip"])
        self.assertIn("click: next power mode", result["tooltip"])
        self.assertIn("power-profiles-daemon: inactive (dead)", result["tooltip"])

    def test_without_lact_only_the_power_profile_shows(self):
        result = run("status", FakeSystem(lact=False))

        self.assertEqual(result["text"], POWER_ICONS["balanced"])
        self.assertNotIn("GPU profile", result["tooltip"])
        self.assertIn("click: next power mode", result["tooltip"])

    def test_hidden_when_neither_daemon_answers(self):
        self.assertEqual(
            run("status", FakeSystem(ppd_active=False, lact=False)), {"text": ""}
        )

    def test_missing_lact_profiles_are_reported(self):
        result = run("status", FakeSystem(gpu_profiles=["Default", "Auto"]))

        self.assertEqual(result["text"], f"{POWER_ICONS['balanced']} GPU profiles?")
        self.assertIn("Required LACT profiles", result["tooltip"])
        self.assertIn("click: next power mode", result["tooltip"])

    def test_service_errors_are_escaped_without_hiding_the_profiles(self):
        system = FakeSystem()

        def failing(arguments, **kwargs):
            if arguments[0] == "systemctl" and "ananicy" in arguments[2]:
                raise subprocess.CalledProcessError(1, arguments, stderr="<bus error>")
            return system(arguments, **kwargs)

        with patch("subprocess.run", side_effect=failing):
            result = API["status"]()
        self.assertEqual(result["class"], "balanced")
        self.assertIn("&lt;bus error&gt;", result["tooltip"])

    def test_service_states_remain_readable(self):
        for output, expected in [
            ("LoadState=not-found", "not installed"),
            ("LoadState=loaded\nActiveState=failed\nSubState=failed", "failed"),
        ]:
            with patch(
                "subprocess.run",
                return_value=subprocess.CompletedProcess([], 0, output, ""),
            ):
                self.assertIn(expected, API["service_status"]("ananicy-cpp"))


class PowerModeClickTests(unittest.TestCase):
    def test_click_moves_both_profiles_from_the_most_frugal(self):
        for current, expected in [
            ("power-saver", "balanced"),
            ("balanced", "performance"),
            ("performance", "power-saver"),
        ]:
            with self.subTest(current=current):
                system = FakeSystem(power=current, gpu=LINKED[current])
                run("cycle", system)
                self.assertEqual(
                    (system.power, system.gpu), (expected, LINKED[expected])
                )

    def test_click_links_a_gpu_profile_changed_elsewhere_again(self):
        system = FakeSystem(power="power-saver", gpu="PreferMaximumPerformance")
        run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("balanced", "Auto"))

    # Without a platform driver, ppd offers no performance profile.
    def test_click_skips_a_profile_the_daemon_does_not_offer(self):
        system = FakeSystem(power="balanced", offered=("balanced", "power-saver"))
        run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("power-saver", "Adaptive"))

    def test_without_lact_the_click_only_moves_the_power_profile(self):
        system = FakeSystem(lact=False)
        run("cycle", system)
        self.assertEqual(system.power, "performance")

    def test_missing_lact_profiles_leave_the_gpu_alone(self):
        system = FakeSystem(gpu_profiles=["Default", "Auto"])
        run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("performance", "Auto"))
        self.assertNotIn(
            ["lact", "cli", "profile", "set"], [c[:4] for c in system.calls]
        )

    def test_a_stopped_daemon_leaves_the_click_to_lact_alone(self):
        system = FakeSystem(ppd_active=False, gpu="PreferMaximumPerformance")
        run("cycle", system)
        self.assertEqual(system.gpu, "Adaptive")
        self.assertNotIn("powerprofilesctl", system.programs())

    def test_lact_alone_starts_from_unprofiled_settings(self):
        system = FakeSystem(ppd_active=False, gpu="Default")
        run("cycle", system)
        self.assertEqual(system.gpu, "Adaptive")

    # Moving LACT alone while ppd runs would break the pair.
    def test_a_failed_ppd_query_stops_the_click(self):
        system = FakeSystem(get_fails=True)
        with self.assertRaises(subprocess.TimeoutExpired):
            run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("balanced", "Auto"))

    def test_a_single_ppd_profile_leaves_both_alone(self):
        system = FakeSystem(offered=("balanced",))
        with self.assertRaises(ValueError):
            run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("balanced", "Auto"))
        self.assertNotIn(
            "click:", run("status", FakeSystem(offered=("balanced",)))["tooltip"]
        )

    # The power profile has moved; the error reaches the user as a notification
    # from the script's entry point, and the tooltip shows the broken pair.
    def test_a_failed_lact_switch_reports_the_error(self):
        system = FakeSystem(lact_set_fails=True)
        with self.assertRaises(subprocess.CalledProcessError):
            run("cycle", system)
        self.assertEqual((system.power, system.gpu), ("performance", "Auto"))

    def test_the_waybar_signal_matches_the_module_config(self):
        config = json.loads(
            (MODULE.parents[1] / "conf/system.json").read_text(encoding="utf-8")
        )
        self.assertEqual(config["custom/power-profile"]["signal"], API["WAYBAR_SIGNAL"])

    def test_click_fails_when_nothing_can_switch(self):
        with self.assertRaises(ValueError):
            run("cycle", FakeSystem(ppd_active=False, lact=False))


if __name__ == "__main__":
    unittest.main()
