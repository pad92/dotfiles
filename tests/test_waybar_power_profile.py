"""Exercise the Waybar power-profile module against a fake ppd and LACT."""

import fcntl
import json
import runpy
import subprocess
import tempfile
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

    def ppd_properties(self):
        # `busctl --json=short get-property` prints one JSON value per
        # property, in the order asked: ActiveProfile, then Profiles.
        profiles = [
            {
                "Profile": {"type": "s", "data": name},
                "Driver": {"type": "s", "data": "intel_pstate"},
            }
            for name in self.offered
        ]
        return (
            json.dumps({"type": "s", "data": self.power})
            + "\n"
            + json.dumps({"type": "aa{sv}", "data": profiles})
            + "\n"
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
        elif arguments[0] in ("busctl", "powerprofilesctl"):
            if not self.ppd_active:
                raise AssertionError(f"{arguments[0]} would start a stopped daemon")
            if arguments[0] == "busctl":
                if arguments[-5:] != [
                    "org.freedesktop.UPower.PowerProfiles",
                    "/org/freedesktop/UPower/PowerProfiles",
                    "org.freedesktop.UPower.PowerProfiles",
                    "ActiveProfile",
                    "Profiles",
                ]:
                    # net.hadess.PowerProfiles is the legacy name.
                    raise AssertionError(f"unexpected properties: {arguments}")
                if self.get_fails:
                    raise subprocess.TimeoutExpired(arguments, 2)
                output = self.ppd_properties()
            elif arguments[1] == "set":
                self.power = arguments[2]
            else:
                raise AssertionError(f"powerprofilesctl {arguments[1]} is slow")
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
        self.assertEqual(
            tooltip[-2:],
            ["click: next power mode", "scroll up/down: more/less power"],
        )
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

    # The class lets style.css mark the broken pair without opening the tooltip.
    def test_a_broken_pair_adds_the_unlinked_class(self):
        result = run("status", FakeSystem(power="power-saver", gpu="Auto"))

        self.assertEqual(result["class"], ["power-saver", "unlinked"])

    def test_a_linked_pair_has_no_unlinked_class(self):
        for power, gpu in LINKED.items():
            with self.subTest(power=power):
                result = run("status", FakeSystem(power=power, gpu=gpu))
                self.assertEqual(result["class"], power)

    # Without the LACT profiles there is no pair to break.
    def test_missing_gpu_profiles_are_not_reported_as_unlinked(self):
        result = run(
            "status", FakeSystem(power="power-saver", gpu="Auto", gpu_profiles=["Auto"])
        )

        self.assertEqual(result["class"], "power-saver")

    def test_the_stylesheet_styles_the_unlinked_class(self):
        css = (MODULE.parents[1] / "style.css").read_text()

        self.assertRegex(css, r"#custom-power-profile\.unlinked\s*\{[^}]*border")

    def test_a_stopped_daemon_is_never_started_by_a_query(self):
        system = FakeSystem(ppd_active=False)
        result = run("status", system)

        self.assertFalse({"busctl", "powerprofilesctl"} & system.programs())
        self.assertEqual(result["text"], GPU_ICONS["Auto"])
        self.assertEqual(result["class"], "unavailable")
        self.assertIn("Power profile: unavailable", result["tooltip"])
        self.assertIn("click: next power mode", result["tooltip"])
        self.assertIn("power-profiles-daemon: inactive (dead)", result["tooltip"])

    def test_status_asks_each_service_and_the_daemon_once(self):
        # Waybar runs the status on every interval: no duplicate systemctl
        # call and no powerprofilesctl, which starts a Python interpreter.
        system = FakeSystem()
        run("status", system)

        services = [call[2] for call in system.calls if call[0] == "systemctl"]
        self.assertEqual(
            sorted(services), ["ananicy-cpp.service", "power-profiles-daemon.service"]
        )
        self.assertEqual([call[0] for call in system.calls].count("busctl"), 1)
        self.assertNotIn("powerprofilesctl", system.programs())

    def test_an_unexpected_daemon_answer_leaves_the_gpu_profile(self):
        for answer in ("", "not json\n", '{"data": "balanced"}\n{"data": [1]}\n'):
            with self.subTest(answer=answer):
                system = FakeSystem()

                def odd(arguments, system=system, answer=answer, **kwargs):
                    if arguments[0] == "busctl":
                        return subprocess.CompletedProcess(arguments, 0, answer, "")
                    return system(arguments, **kwargs)

                with patch("subprocess.run", side_effect=odd):
                    result = API["status"]()
                self.assertEqual(result["class"], "unavailable")
                self.assertEqual(result["text"], GPU_ICONS["Auto"])
                self.assertIn("Power profile: unavailable", result["tooltip"])
                self.assertIn("GPU profile (LACT): Auto", result["tooltip"])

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

    def test_click_fails_when_nothing_can_switch(self):
        with self.assertRaises(ValueError):
            run("cycle", FakeSystem(ppd_active=False, lact=False))


class PowerModeScrollTests(unittest.TestCase):
    def test_scroll_moves_one_step_and_stops_at_either_end(self):
        for action, current, expected in [
            ("up", "power-saver", "balanced"),
            ("up", "balanced", "performance"),
            ("up", "performance", "performance"),
            ("down", "performance", "balanced"),
            ("down", "balanced", "power-saver"),
            ("down", "power-saver", "power-saver"),
        ]:
            with self.subTest(action=action, current=current):
                system = FakeSystem(power=current, gpu=LINKED[current])
                run(action, system)
                self.assertEqual(
                    (system.power, system.gpu), (expected, LINKED[expected])
                )

    def test_scroll_past_an_end_runs_no_switch(self):
        system = FakeSystem(power="performance", gpu=LINKED["performance"])
        run("up", system)
        self.assertNotIn(
            "set", [call[1] for call in system.calls if call[0] == "powerprofilesctl"]
        )
        self.assertNotIn(
            ["lact", "cli", "profile", "set"], [c[:4] for c in system.calls]
        )

    def test_scroll_moves_lact_alone_without_wrapping(self):
        for action, current, expected in [
            ("up", "PreferMaximumPerformance", "PreferMaximumPerformance"),
            ("down", "Adaptive", "Adaptive"),
            ("up", "Adaptive", "Auto"),
            ("down", "Default", "Adaptive"),
        ]:
            with self.subTest(action=action, current=current):
                system = FakeSystem(ppd_active=False, gpu=current)
                run(action, system)
                self.assertEqual(system.gpu, expected)
                self.assertNotIn("powerprofilesctl", system.programs())

    def test_scroll_skips_a_profile_the_daemon_does_not_offer(self):
        system = FakeSystem(power="power-saver", offered=("balanced", "power-saver"))
        run("up", system)
        run("up", system)
        self.assertEqual((system.power, system.gpu), ("balanced", "Auto"))

    def test_the_tooltip_names_the_scroll_actions(self):
        self.assertIn("scroll up/down", run("status", FakeSystem())["tooltip"])

    def test_the_module_config_scrolls_up_and_down(self):
        config = json.loads(
            (MODULE.parents[1] / "conf/system.json").read_text(encoding="utf-8")
        )["custom/power-profile"]
        self.assertTrue(config["on-scroll-up"].endswith("power-profile up"))
        self.assertTrue(config["on-scroll-down"].endswith("power-profile down"))


class PowerModeConfigTests(unittest.TestCase):
    def test_the_waybar_signal_matches_the_module_config(self):
        config = json.loads(
            (MODULE.parents[1] / "conf/system.json").read_text(encoding="utf-8")
        )
        self.assertEqual(config["custom/power-profile"]["signal"], API["WAYBAR_SIGNAL"])


class ActionLockTests(unittest.TestCase):
    """Quick scroll notches must run one after the other, never together."""

    def test_a_switch_holds_the_lock_while_it_runs(self):
        held = []

        def probe():
            lock = Path(runtime) / "waybar-power-profile.lock"
            with open(lock, "a", encoding="ascii") as other:
                try:
                    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held.append(True)
                else:
                    held.append(False)

        with (
            tempfile.TemporaryDirectory() as runtime,
            patch.dict("os.environ", {"XDG_RUNTIME_DIR": runtime}, clear=True),
            patch.dict(API["ACTIONS"], {"up": probe}),
        ):
            API["run_action"]("up")
        self.assertEqual(held, [True])

    def test_without_a_runtime_dir_the_switch_still_runs(self):
        ran = []
        with (
            patch.dict("os.environ", {}, clear=True),
            patch.dict(API["ACTIONS"], {"down": lambda: ran.append(True)}),
        ):
            API["run_action"]("down")
        self.assertEqual(ran, [True])


class FailureNotificationTests(unittest.TestCase):
    """A burst of failed scroll events must show one notification, not many."""

    def notify(self, runtime, ids):
        calls = []

        def notify_send(arguments, **kwargs):
            calls.append(arguments)
            return subprocess.CompletedProcess(arguments, 0, ids.pop(0) + "\n", "")

        env = {"XDG_RUNTIME_DIR": runtime} if runtime else {}
        with (
            patch.dict("os.environ", env, clear=True),
            patch("subprocess.run", side_effect=notify_send),
        ):
            API["notify_failure"]("boost: Invalid argument")
        return calls[0]

    def test_later_failures_replace_the_first_notification(self):
        with tempfile.TemporaryDirectory() as runtime:
            first = self.notify(runtime, ["17"])
            second = self.notify(runtime, ["17"])
            third = self.notify(runtime, ["17"])
        self.assertFalse(any(a.startswith("--replace-id") for a in first))
        self.assertIn("--replace-id=17", second)
        self.assertIn("--replace-id=17", third)
        self.assertEqual(first[-2:], ["Power mode", "boost: Invalid argument"])

    def test_a_new_id_from_the_server_is_kept(self):
        with tempfile.TemporaryDirectory() as runtime:
            self.notify(runtime, ["17"])
            self.notify(runtime, ["23"])
            third = self.notify(runtime, ["23"])
        self.assertIn("--replace-id=23", third)

    def test_without_a_runtime_dir_the_notification_is_still_shown(self):
        call = self.notify(None, ["5"])
        self.assertEqual(call[-2:], ["Power mode", "boost: Invalid argument"])
        self.assertFalse(any(a.startswith("--replace-id") for a in call))


if __name__ == "__main__":
    unittest.main()
