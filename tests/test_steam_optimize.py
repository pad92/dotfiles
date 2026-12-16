import importlib.machinery
import json
import os
import shutil
import types
import re
import runpy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

SCRIPT_PATH = (
    Path(__file__).parents[1] / "ansible/roles/dotfiles/files/home/.bin/steam-optimize"
)

WAYBAR_POWER_PROFILE = (
    Path(__file__).parents[1]
    / "ansible/roles/dotfiles/files/home/.config/waybar/modules/power-profile"
)

HYPR_WINDOW_RULES = (
    Path(__file__).parents[1]
    / "ansible/roles/dotfiles/files/home/.config/hypr/conf/windowrules.lua"
)


# hyprctl -j replies modelled on PadsTower: Dell on DP-2, ASUS on DP-3.
MONITORS = [
    {
        "name": "DP-2",
        "description": "Dell Inc. DELL P2423DE 3PJ4CN3",
        "width": 2560,
        "height": 1440,
        "refreshRate": 59.95,
        "activeWorkspace": {"id": 2},
        "hardwareDetails": {"hdr": False, "bt2020": False},
    },
    {
        "name": "DP-3",
        "description": "ASUSTek COMPUTER INC XG32WCS TALMAS012758",
        "width": 3840,
        "height": 2160,
        "refreshRate": 143.9,
        "activeWorkspace": {"id": 5},
        "hardwareDetails": {"hdr": True, "bt2020": True},
    },
]
WORKSPACE_RULES = [
    {"workspaceString": "1", "monitor": "desc:ASUSTek COMPUTER INC XG32WCS"},
    {"workspaceString": "2", "monitor": "desc:Dell Inc. DELL P2423DE"},
]


class SteamOptimizeTests(unittest.TestCase):
    def setUp(self):
        self.script = runpy.run_path(str(SCRIPT_PATH), run_name="steam_optimize")

    def test_arch_launch_does_not_require_cachyos_game_performance(self):
        launch = self.script["build_launch_command"](["game", "--fullscreen"], [])

        self.assertEqual(
            launch,
            [
                "systemd-inhibit",
                "--what=idle",
                "--who=steam-optimize",
                "--why=Steam game running",
                "game",
                "--fullscreen",
            ],
        )

    def test_cachyos_launch_uses_game_performance(self):
        launch = self.script["build_launch_command"](
            ["game"], ["/usr/bin/game-performance"]
        )

        self.assertEqual(launch[4:], ["/usr/bin/game-performance", "game"])

    def fake_power_system(self, ppd_active=True, offered=("performance", "balanced")):
        """subprocess.run for systemctl and powerprofilesctl, with its calls."""
        calls = []

        def run(cmd, **kwargs):
            calls.append(cmd)
            if cmd[0] == "systemctl":
                return SimpleNamespace(returncode=0 if ppd_active else 3, stdout="")
            if cmd[0] == "powerprofilesctl":
                # The real layout: the first profile line is indented too.
                listing = "".join(
                    f"{'*' if name == 'balanced' else ' '} {name}:\n"
                    "    CpuDriver:\tintel_pstate\n\n"
                    for name in offered
                )
                return SimpleNamespace(returncode=0, stdout=listing)
            raise AssertionError(f"unexpected command {cmd}")

        return run, calls

    def power_hold(self, game_performance=None, **system):
        run, calls = self.fake_power_system(**system)
        with (
            mock.patch("subprocess.run", side_effect=run),
            mock.patch("shutil.which", return_value="/usr/bin/powerprofilesctl"),
        ):
            hold = self.script["power_profile_hold"](game_performance)
        return hold, calls

    def test_power_profile_is_held_for_the_game_and_released_by_the_daemon(self):
        hold, _ = self.power_hold()

        self.assertEqual(
            hold,
            [
                "powerprofilesctl",
                "launch",
                "--profile",
                "performance",
                "--reason",
                "Steam game running",
                "--appid",
                "steam-optimize",
                "--",
            ],
        )

    # Without the "--", powerprofilesctl would take the game's own options
    # (-p, --appid) as its own. Parsed as powerprofilesctl main() does.
    @unittest.skipUnless(
        shutil.which("powerprofilesctl"), "requires power-profiles-daemon"
    )
    def test_powerprofilesctl_passes_the_game_command_through_untouched(self):
        loader = importlib.machinery.SourceFileLoader(
            "powerprofilesctl", shutil.which("powerprofilesctl")
        )
        ppd = types.ModuleType(loader.name)
        loader.exec_module(ppd)
        hold, _ = self.power_hold()
        game = ["gamescope", "-W", "2560", "-p", "--", "proton", "--appid", "42"]
        argv = hold[1:] + game

        args, unknown = ppd.get_parser().parse_known_args(argv)
        if ppd.check_unknown_args(argv, unknown, args.command):
            args.arguments += unknown
            unknown = []

        self.assertEqual(unknown, [])
        self.assertEqual((args.command, args.profile), ("launch", "performance"))
        self.assertEqual(args.appid, "steam-optimize")
        self.assertEqual(args.arguments, game)

    def test_game_performance_already_holds_the_profile(self):
        hold, _ = self.power_hold("/usr/bin/game-performance")

        self.assertEqual(hold, ["/usr/bin/game-performance"])

    # game-performance only runs the game when the profile is missing, and its
    # own powerprofilesctl call would start a stopped daemon: skip it, so the
    # launch log does not claim a hold that never happens.
    def test_game_performance_is_skipped_without_a_performance_profile(self):
        hold, _ = self.power_hold(
            "/usr/bin/game-performance", offered=("balanced", "power-saver")
        )
        self.assertEqual(hold, [])
        hold, calls = self.power_hold("/usr/bin/game-performance", ppd_active=False)
        self.assertEqual(hold, [])
        self.assertNotIn("powerprofilesctl", [cmd[0] for cmd in calls])

    # Without powerprofilesctl, game-performance falls back to tlpctl.
    def test_game_performance_is_kept_without_powerprofilesctl(self):
        with mock.patch("shutil.which", return_value=None):
            hold = self.script["power_profile_hold"]("/usr/bin/game-performance")
        self.assertEqual(hold, ["/usr/bin/game-performance"])

    # powerprofilesctl would start the daemon through D-Bus activation, and
    # the launch would fail if it could not: the game must start regardless.
    def test_a_stopped_daemon_is_left_alone(self):
        hold, calls = self.power_hold(ppd_active=False)

        self.assertEqual(hold, [])
        self.assertNotIn("powerprofilesctl", [cmd[0] for cmd in calls])

    def test_no_hold_without_a_performance_profile(self):
        hold, _ = self.power_hold(offered=("balanced", "power-saver"))

        self.assertEqual(hold, [])

    def fake_lact(self, current="Adaptive", profiles=None, fail_set=False, power=None):
        """subprocess.run for lact cli, recording the profiles it sets.

        power is the profile power-profiles-daemon reports once the game has
        exited; None means the daemon is stopped.
        """
        state = {
            "profile": current,
            "sets": [],
            "logged": [],
            "ppd_queries": 0,
            "refreshes": 0,
        }
        profiles = profiles or ["Auto", "Adaptive", "PreferMaximumPerformance"]

        def run(cmd, **kwargs):
            if cmd[0] in ("logger", "notify-send"):
                state["logged"].append(cmd[-1])
                return SimpleNamespace(returncode=0, stdout="")
            if cmd[0] == "pkill":
                self.assertEqual(cmd, ["pkill", "-RTMIN+10", "-x", "waybar"])
                state["refreshes"] += 1
                return SimpleNamespace(returncode=0, stdout="")
            if cmd[0] == "systemctl":
                self.assertIn("power-profiles-daemon.service", cmd)
                return SimpleNamespace(returncode=0 if power else 3, stdout="")
            if cmd[0] == "powerprofilesctl":
                self.assertEqual(cmd, ["powerprofilesctl", "get"])
                state["ppd_queries"] += 1
                return SimpleNamespace(returncode=0, stdout=f"{power}\n")
            self.assertEqual(cmd[:3], ["lact", "cli", "profile"])
            if cmd[3] == "list":
                return SimpleNamespace(returncode=0, stdout="\n".join(profiles))
            if cmd[3] == "get":
                return SimpleNamespace(returncode=0, stdout=state["profile"] + "\n")
            state["sets"].append(cmd[4])
            if fail_set:
                return SimpleNamespace(returncode=1, stdout="")
            state["profile"] = cmd[4]
            return SimpleNamespace(returncode=0, stdout="")

        return run, state

    def play_with_lact(self, chosen_while_playing=None, ends=1, **lact):
        """Apply the GPU profile at launch, then end the session."""
        run, state = self.fake_lact(**lact)
        with (
            mock.patch("subprocess.run", side_effect=run),
            mock.patch("shutil.which", return_value="/usr/bin/lact"),
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            self.script["apply_gpu_profile"]()
            during = state["profile"]
            if chosen_while_playing:
                state["profile"] = chosen_while_playing
            for _ in range(ends):
                restored = self.script["hyprland_end"]()
        return during, state, restored

    def test_gpu_profile_is_raised_for_the_game_then_set_back(self):
        during, state, restored = self.play_with_lact(current="Adaptive")

        self.assertEqual(during, "PreferMaximumPerformance")
        self.assertEqual(state["profile"], "Adaptive")
        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Adaptive"])
        self.assertTrue(restored)
        # Waybar polls the power mode once a minute: each change signals it.
        self.assertEqual(state["refreshes"], 2)

    def test_a_failed_gpu_switch_does_not_refresh_waybar(self):
        _, state, _ = self.play_with_lact(current="Adaptive", fail_set=True)

        self.assertEqual(state["sets"], ["PreferMaximumPerformance"])
        self.assertEqual(state["refreshes"], 0)

    def test_the_waybar_signal_matches_the_power_mode_module(self):
        system = WAYBAR_POWER_PROFILE.parents[1] / "conf/system.json"
        settings = json.loads(system.read_text())["custom/power-profile"]
        self.assertEqual(settings["signal"], self.script["WAYBAR_POWER_SIGNAL"])

    # The daemon has released the hold when hyprland_end() runs: the GPU
    # profile follows the power profile it went back to, as the Waybar
    # module pairs them, rather than the one from before the game.
    def test_gpu_profile_restored_is_the_one_linked_to_the_power_profile(self):
        for power, linked in (
            ("power-saver", "Adaptive"),
            ("balanced", "Auto"),
        ):
            with self.subTest(power=power):
                _, state, _ = self.play_with_lact(current="Auto", power=power)
                self.assertEqual(state["sets"], ["PreferMaximumPerformance", linked])

    def test_a_stopped_daemon_restores_the_profile_from_before_the_game(self):
        _, state, _ = self.play_with_lact(current="Adaptive", power=None)

        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Adaptive"])
        # powerprofilesctl would start the daemon through D-Bus activation.
        self.assertEqual(state["ppd_queries"], 0)

    # A profile outside the linked set is a deliberate choice: it comes back.
    def test_a_custom_gpu_profile_is_restored_as_it_was(self):
        _, state, _ = self.play_with_lact(
            current="Silent",
            profiles=["Silent", "Auto", "Adaptive", "PreferMaximumPerformance"],
            power="balanced",
        )

        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Silent"])

    def test_an_unknown_power_profile_restores_the_previous_gpu_profile(self):
        _, state, _ = self.play_with_lact(current="Adaptive", power="turbo")

        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Adaptive"])

    def test_a_missing_linked_gpu_profile_restores_the_previous_one(self):
        _, state, _ = self.play_with_lact(
            current="Auto",
            profiles=["Auto", "PreferMaximumPerformance"],
            power="power-saver",
        )

        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Auto"])

    def test_the_power_gpu_pairs_match_the_waybar_module(self):
        waybar = runpy.run_path(str(WAYBAR_POWER_PROFILE))

        self.assertEqual(
            self.script["LINKED_GPU_PROFILES"], waybar["LINKED_GPU_PROFILES"]
        )
        self.assertEqual(
            self.script["LINKED_GPU_PROFILES"]["performance"],
            self.script["GAME_GPU_PROFILE"],
        )

    def test_an_already_active_gpu_profile_is_left_alone(self):
        _, state, restored = self.play_with_lact(current="PreferMaximumPerformance")

        self.assertEqual(state["sets"], [])
        self.assertTrue(restored)

    def test_gpu_profile_is_unchanged_without_the_lact_profile(self):
        _, state, _ = self.play_with_lact(profiles=["Auto", "Adaptive"])

        self.assertEqual(state["sets"], [])
        self.assertTrue(
            any("PreferMaximumPerformance missing" in m for m in state["logged"])
        )

    # The Waybar click during the game wins over the profile from before it.
    def test_a_gpu_profile_chosen_while_playing_is_kept(self):
        _, state, _ = self.play_with_lact(
            current="Auto", chosen_while_playing="Adaptive"
        )

        self.assertEqual(state["profile"], "Adaptive")
        self.assertEqual(state["sets"], ["PreferMaximumPerformance"])

    # hyprland_end() runs from the finally block and may run again from atexit.
    def test_the_gpu_profile_is_restored_once(self):
        _, state, _ = self.play_with_lact(current="Auto", ends=2)

        self.assertEqual(state["sets"], ["PreferMaximumPerformance", "Auto"])

    # The profile restored here is the one linked to balanced (Auto), not the
    # one from before the game (Adaptive): the summary must name Auto.
    def test_a_failed_gpu_restore_is_reported_apart_from_hyprland(self):
        run, state = self.fake_lact(current="Adaptive", power="balanced")
        fail = {"set": False}

        def failing_restore(cmd, **kwargs):
            if cmd[:4] == ["lact", "cli", "profile", "set"] and fail["set"]:
                return SimpleNamespace(returncode=1, stdout="")
            return run(cmd, **kwargs)

        with (
            mock.patch("subprocess.run", side_effect=failing_restore),
            mock.patch("shutil.which", return_value="/usr/bin/lact"),
            mock.patch.dict(os.environ, {}, clear=True),
        ):
            self.script["apply_gpu_profile"]()
            fail["set"] = True
            self.assertTrue(self.script["hyprland_end"]())
        # runpy returns a copy of the globals; the functions keep the real ones.
        state_now = self.script["hyprland_end"].__globals__
        self.assertEqual(state_now["_gpu_profile_restore_failed"], "Auto")
        self.assertTrue(
            any("Failed to restore the LACT profile Auto" in m for m in state["logged"])
        )

    # LACT lists its unprofiled settings as "Default", which cannot be set back.
    def test_unprofiled_lact_settings_are_left_alone(self):
        _, state, _ = self.play_with_lact(
            current="Default",
            profiles=["Default", "Auto", "Adaptive", "PreferMaximumPerformance"],
        )

        self.assertEqual(state["sets"], [])

    def test_a_failed_gpu_switch_is_not_restored(self):
        _, state, restored = self.play_with_lact(fail_set=True)

        self.assertEqual(state["sets"], ["PreferMaximumPerformance"])
        self.assertTrue(restored)

    def test_active_localconfig_converts_steam_id_to_account_id(self):
        account_id = 1234
        steam_id = 76561197960265728 + account_id

        class FakeVdf:
            @staticmethod
            def load(_file):
                return {
                    "users": {
                        str(steam_id): {"MostRecent": "1"},
                        "76561197960271394": {"MostRecent": "0"},
                    }
                }

        with tempfile.TemporaryDirectory() as temporary_directory:
            steam_root = Path(temporary_directory)
            (steam_root / "config").mkdir()
            (steam_root / "config" / "loginusers.vdf").touch()

            expected = (
                steam_root / "userdata" / str(account_id) / "config" / "localconfig.vdf"
            )
            expected.parent.mkdir(parents=True)
            expected.touch()

            other = steam_root / "userdata" / "9999" / "config" / "localconfig.vdf"
            other.parent.mkdir(parents=True)
            other.touch()

            result = self.script["find_active_localconfig_path"](
                str(steam_root), FakeVdf
            )

        self.assertEqual(result, str(expected))

    def test_active_localconfig_without_loginusers(self):
        for account_ids in [[], ["1234"], ["1234", "9999"]]:
            with (
                self.subTest(account_ids=account_ids),
                tempfile.TemporaryDirectory() as directory,
            ):
                steam_root = Path(directory)
                paths = []
                for account_id in account_ids:
                    path = (
                        steam_root
                        / "userdata"
                        / account_id
                        / "config"
                        / "localconfig.vdf"
                    )
                    path.parent.mkdir(parents=True)
                    path.touch()
                    paths.append(str(path))

                result = self.script["find_active_localconfig_path"](
                    str(steam_root), SimpleNamespace()
                )

                self.assertEqual(result, paths[0] if len(paths) == 1 else None)

    def test_hybrid_gpu_uses_only_nvidia_specific_environment(self):
        original_isdir = os.path.isdir

        def module_isdir(path):
            if path in ("/sys/module/amdgpu", "/sys/module/nvidia"):
                return True
            return original_isdir(path)

        self.script["check_gamescope_supports_output"] = lambda: True
        self.script["log_info"] = lambda _message: None
        self.script["log_warn"] = lambda _message: None

        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("os.path.isdir", side_effect=module_isdir),
        ):
            self.script["setup_global_env"]()
            environment = dict(os.environ)

        self.assertEqual(environment["__NV_PRIME_RENDER_OFFLOAD"], "1")
        self.assertNotIn("AMD_VULKAN_ICD", environment)
        self.assertNotIn("RADV_PERFTEST", environment)

    def test_gta_enhanced_sets_only_the_battleye_runtime_proton_reads(self):
        failed = SimpleNamespace(returncode=1, stdout="")
        with (
            mock.patch.dict(os.environ, {"HOME": "/home/player"}, clear=True),
            mock.patch("subprocess.run", return_value=failed),
            mock.patch("os.path.isdir", return_value=False),
        ):
            name, _cmd, _profile = self.script["apply_game_overrides"](
                "3240220", ["game"]
            )
            battleye_variables = {
                key: value
                for key, value in os.environ.items()
                if key.startswith("PROTON_BATTLEYE")
            }

        self.assertEqual(name, "Grand Theft Auto V Enhanced")
        self.assertEqual(
            battleye_variables,
            {
                "PROTON_BATTLEYE_RUNTIME": "/home/player/.local/share/Steam"
                "/steamapps/common/Proton BattlEye Runtime"
            },
        )

    def test_hyprland_keeps_valid_inherited_session(self):
        expected_path = "/run/user/1000/hypr/current-session"

        def isdir(path):
            return path in ("/run/user/1000/hypr", expected_path)

        with (
            mock.patch.dict(
                os.environ,
                {"HYPRLAND_INSTANCE_SIGNATURE": "current-session"},
                clear=True,
            ),
            mock.patch("os.getuid", return_value=1000),
            mock.patch("os.path.isdir", side_effect=isdir),
            mock.patch("os.listdir", side_effect=AssertionError("must not rescan")),
        ):
            self.script["setup_hyprland_env"]()
            selected_session = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")

        self.assertEqual(selected_session, "current-session")

    def gamescope_args_with(self, workspaces, **kwargs):
        replies = {
            "monitors": MONITORS,
            "workspaces": workspaces,
            "workspacerules": WORKSPACE_RULES,
        }

        def run(command, **_kwargs):
            return SimpleNamespace(returncode=0, stdout=json.dumps(replies[command[1]]))

        self.script["log_warn"] = lambda _message: None
        with (
            mock.patch.dict(
                os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "session"}, clear=True
            ),
            mock.patch("subprocess.run", side_effect=run),
        ):
            return self.script["get_gamescope_args"]("workspace:1", True, **kwargs)

    def test_workspace_selector_uses_rule_monitor_when_workspace_is_hidden(self):
        # Workspace 1 does not exist and the ASUS shows workspace 5: the rule
        # still places workspace 1, and the game window, on the ASUS.
        args = self.gamescope_args_with(
            [{"id": 2, "monitor": "DP-2"}, {"id": 5, "monitor": "DP-3"}]
        )

        self.assertEqual(args[:4], ["-W", "3840", "-H", "2160"])
        self.assertEqual(args[-4:], ["-r", "144", "-O", "DP-3"])

    def test_gamescope_does_not_force_the_cursor_grab_by_default(self):
        # Forcing the grab trapped the pointer in menus and windowed mode;
        # Hyprland confines it only while the game window is fullscreen.
        args = self.gamescope_args_with([{"id": 1, "monitor": "DP-2"}])

        self.assertIn("-f", args)
        self.assertNotIn("--force-grab-cursor", args)

    def test_profile_can_force_the_gamescope_cursor_grab(self):
        args = self.gamescope_args_with(
            [{"id": 1, "monitor": "DP-2"}], grab_cursor=True
        )

        self.assertIn("--force-grab-cursor", args)

    def test_profile_flag_handles_missing_profiles_and_keys(self):
        profile_flag = self.script["profile_flag"]

        self.assertIs(profile_flag(None, "force_grab_cursor"), False)
        self.assertIs(profile_flag({}, "force_grab_cursor"), False)
        self.assertIs(
            profile_flag({"force_grab_cursor": True}, "force_grab_cursor"), True
        )

    def test_hdr_is_enabled_only_on_an_hdr_monitor(self):
        hdr_args = self.gamescope_args_with([{"id": 1, "monitor": "DP-3"}], hdr=True)
        sdr_args = self.gamescope_args_with([{"id": 1, "monitor": "DP-2"}], hdr=True)

        self.assertIn("--hdr-enabled", hdr_args)
        self.assertNotIn("--hdr-enabled", sdr_args)

    def test_hdr_stays_off_when_not_requested(self):
        args = self.gamescope_args_with([{"id": 1, "monitor": "DP-3"}])

        self.assertNotIn("--hdr-enabled", args)

    def test_hdr_monitor_is_kept_for_the_early_hdr_switch(self):
        get_args = self.script["get_gamescope_args"]
        self.gamescope_args_with([{"id": 1, "monitor": "DP-3"}], hdr=True)
        self.assertEqual(get_args.__globals__["_hdr_monitor"]["name"], "DP-3")

        self.gamescope_args_with([{"id": 1, "monitor": "DP-2"}], hdr=True)
        self.assertIsNone(get_args.__globals__["_hdr_monitor"])

    def test_monitor_hdr_lua_keeps_the_current_mode_and_position(self):
        monitor = dict(MONITORS[1], x=2560, y=0, scale=1.0, transform=0)

        lua = self.script["monitor_hdr_lua"](monitor)

        self.assertEqual(
            lua,
            'hl.monitor({output="DP-3", mode="3840x2160@143.9", '
            'position="2560x0", scale=1, transform=0, bitdepth=10, cm="hdr", '
            "sdr_max_luminance=250})",
        )
        self.assertNotIn("vrr", lua)

    def test_monitor_hdr_lua_keeps_a_fractional_scale_exact(self):
        monitor = dict(MONITORS[1], x=0, y=0, scale=4 / 3, transform=0)

        lua = self.script["monitor_hdr_lua"](monitor)

        self.assertIn(f"scale={4 / 3!r},", lua)

    def test_monitor_hdr_lua_omits_an_unknown_refresh_rate(self):
        monitor = dict(MONITORS[1], refreshRate=0)

        lua = self.script["monitor_hdr_lua"](monitor)

        self.assertIn('mode="3840x2160",', lua)

    def test_hdr_needs_the_monitor_size(self):
        monitors = [dict(MONITORS[1], width=None, height=None)]
        replies = {"monitors": monitors, "workspaces": [], "workspacerules": []}

        def query(*args):
            return replies[args[0]]

        with (
            mock.patch.dict(os.environ, {"HYPRLAND_INSTANCE_SIGNATURE": "x"}),
            mock.patch.dict(
                self.script["get_gamescope_args"].__globals__,
                {"query_hyprctl_json": query},
            ),
        ):
            args = self.script["get_gamescope_args"]("DP-3", True, hdr=True)

        self.assertNotIn("--hdr-enabled", args)

    def test_enable_monitor_hdr_runs_hyprctl_eval(self):
        monitor = dict(MONITORS[1], x=0, y=0, scale=1, transform=0)
        result = SimpleNamespace(returncode=0)

        with mock.patch("subprocess.run", return_value=result) as run:
            self.assertTrue(self.script["enable_monitor_hdr"](monitor))

        command = run.call_args_list[0].args[0]
        self.assertEqual(command[:2], ["hyprctl", "eval"])
        self.assertIn('cm="hdr"', command[2])

    def test_monitor_without_hardware_details_is_not_hdr(self):
        supports_hdr = self.script["monitor_supports_hdr"]

        self.assertIs(supports_hdr({"name": "DP-1"}), False)
        self.assertIs(supports_hdr({"hardwareDetails": None}), False)
        self.assertIs(supports_hdr({"hardwareDetails": {"hdr": "yes"}}), False)

    def test_hdr_env_keeps_values_set_by_the_launcher(self):
        with mock.patch.dict(os.environ, {"DXVK_HDR": "0"}, clear=True):
            self.script["apply_hdr_env"]()
            env = dict(os.environ)

        self.assertEqual(env["DXVK_HDR"], "0")
        self.assertEqual(env["ENABLE_GAMESCOPE_WSI"], "1")
        self.assertEqual(env["PROTON_ENABLE_HDR"], "1")

    def test_workspace_selector_follows_an_existing_workspace(self):
        args = self.gamescope_args_with(
            [{"id": 1, "monitor": "DP-2"}, {"id": 5, "monitor": "DP-3"}]
        )

        self.assertEqual(args[-2:], ["-O", "DP-2"])

    def test_mouse_dpi_ignores_numbers_in_diagnostic_text(self):
        output = "Device Razer Viper 8K has no DPI setter\n1600\n"
        result = SimpleNamespace(returncode=0, stdout=output)

        with mock.patch("subprocess.run", return_value=result):
            dpi = self.script["get_current_mouse_dpi"]()

        self.assertEqual(dpi, 1600)

    def parse_args_with(self, *args):
        with (
            mock.patch("sys.argv", ["steam-optimize", *args]),
            mock.patch("subprocess.run") as run,
        ):
            parsed = self.script["parse_args"]()
        return parsed, run

    def test_dpi_option_is_parsed_for_the_launch(self):
        parsed, _run = self.parse_args_with("--dpi", "800", "--", "game")

        self.assertEqual(parsed[-2:], (800, ["game"]))

    def test_no_hdr_option_is_parsed(self):
        parsed, _run = self.parse_args_with("--no-hdr", "--", "game")
        default, _run = self.parse_args_with("--", "game")

        self.assertIs(parsed[4], True)
        self.assertIs(default[4], False)
        self.assertEqual(parsed[-1], ["game"])

    def test_invalid_dpi_is_ignored_without_blocking_the_game(self):
        for value in ("abc", "0", "999999"):
            with self.subTest(value=value):
                parsed, _run = self.parse_args_with("--dpi", value, "--", "game")

                self.assertEqual(parsed[-2:], (None, ["game"]))

    def test_missing_dpi_value_keeps_the_game_command(self):
        parsed, _run = self.parse_args_with("--dpi", "--", "game", "-flag")

        self.assertEqual(parsed[-2:], (None, ["game", "-flag"]))

    def test_mouse_dpi_is_skipped_when_razer_cli_is_missing(self):
        with (
            mock.patch("shutil.which", return_value=None),
            mock.patch("subprocess.run") as run,
        ):
            self.script["apply_mouse_dpi"](800)

        razer_calls = [
            call for call in run.call_args_list if call.args[0][0] == "razer-cli"
        ]
        self.assertEqual(razer_calls, [])
        self.assertFalse(self.script["apply_mouse_dpi"].__globals__["_dpi_changed"])

    def test_game_profiles_never_change_the_mouse_dpi(self):
        failed = SimpleNamespace(returncode=1, stdout="")
        with (
            mock.patch.dict(os.environ, {"HOME": "/home/player"}, clear=True),
            mock.patch("subprocess.run", return_value=failed) as run,
            mock.patch("os.path.isdir", return_value=False),
        ):
            for appid in self.script["GAME_PROFILES"]:
                self.script["apply_game_overrides"](appid, ["game"])

        commands = [call.args[0][0] for call in run.call_args_list]
        self.assertNotIn("razer-cli", commands)

    def test_managed_launch_option_round_trips(self):
        launch_cls = self.script["ManagedLaunch"]
        build = self.script["build_managed_option"]
        parse = self.script["parse_managed_option"]
        script_path = "/home/player/.bin/steam-optimize"

        for launch in (
            launch_cls(),
            launch_cls(mangohud=True),
            launch_cls(dpi=800),
            launch_cls(mangohud=True, dpi=1600),
        ):
            with self.subTest(launch=launch):
                self.assertEqual(parse(build(script_path, launch), script_path), launch)

        self.assertEqual(
            build(script_path, launch_cls(mangohud=True)),
            f"{script_path} --mangohud -- %command%",
        )

    def test_custom_launch_options_are_not_managed(self):
        parse = self.script["parse_managed_option"]
        script_path = "/home/player/.bin/steam-optimize"

        for option in (
            "gamemoderun %command%",
            f"{script_path} --monitor DP-1 -- %command%",
            f"{script_path} --dpi 5 -- %command%",
            f"{script_path} --dpi 800 --dpi 900 -- %command%",
            f"{script_path} --dpi -- %command%",
            f"{script_path} -- %command% -novid",
        ):
            with self.subTest(option=option):
                self.assertIsNone(parse(option, script_path))

    def test_toggle_keeps_the_dpi_until_disabled(self):
        launch_cls = self.script["ManagedLaunch"]
        toggle = self.script["next_toggle_state"]

        enabled = toggle(launch_cls(dpi=800))

        self.assertEqual(enabled, launch_cls(mangohud=True, dpi=800))
        self.assertIsNone(toggle(enabled))
        self.assertEqual(toggle(None), launch_cls())

    def test_disable_all_leaves_custom_launch_options(self):
        config = {
            "UserLocalConfigStore": {
                "Software": {
                    "Valve": {
                        "Steam": {
                            "apps": {
                                "1": {"LaunchOptions": "managed"},
                                "2": {"LaunchOptions": "custom"},
                            }
                        }
                    }
                }
            }
        }
        set_launch_option = self.script["set_launch_option"]

        for appid in ("1", "2"):
            set_launch_option([config], appid, None, lambda o: o == "managed")

        apps = config["UserLocalConfigStore"]["Software"]["Valve"]["Steam"]["apps"]
        self.assertEqual(apps, {"1": {}, "2": {"LaunchOptions": "custom"}})


class GameWindowRuleTests(unittest.TestCase):
    def test_pointer_is_confined_only_to_fullscreen_game_windows(self):
        rules = re.findall(
            r"hl\.window_rule\(\{.*?\}\)",
            HYPR_WINDOW_RULES.read_text(encoding="utf-8"),
            re.DOTALL,
        )
        confining = [rule for rule in rules if "confine_pointer" in rule]

        self.assertEqual(len(confining), 1)
        self.assertIn("gamescope|steam_app_", confining[0])
        self.assertRegex(confining[0], r"match\s*=\s*\{[^}]*fullscreen\s*=\s*true")


if __name__ == "__main__":
    unittest.main()
