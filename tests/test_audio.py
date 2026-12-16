"""Audio role: site wiring, the voice effect group and the rendered PipeWire files."""

import configparser
import hashlib
import itertools
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import (
    ROOT,
    ansible_test_environment,
    local_play,
    play_output,
    run_playbook,
    write_playbook,
)

SITE = ROOT / "ansible/site.yml"
ROLE = ROOT / "ansible/roles/audio"
DOTFILES = ROOT / "ansible/roles/dotfiles"
ARCH_GROUPS = yaml.safe_load(
    (ROOT / "ansible/roles/packages/vars/archlinux.yml").read_text()
)["packages_family_groups"]["Archlinux"]
WORKSTATION = yaml.safe_load(
    (ROOT / "ansible/group_vars/all/packages.yml").read_text()
)["packages_workstation_groups"]
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
# Options that libspa-aec-webrtc (PipeWire 1.6) reads; any other key is
# silently ignored, as webrtc.highpass_filter and webrtc.extended_filter were.
WEBRTC_KEYS = {
    "gain_control",
    "high_pass_filter",
    "mobile_mode",
    "noise_suppression",
    "transient_suppression",
    "voice_detection",
}
EFFECTS = {"vader", "chipmunk", "robot", "church", "radio"}
REALTIME = "pipewire/pipewire.conf.d/10-realtime.conf"
REALTIME_SHIPPED = """# Override the arguments of PipeWire's existing realtime module.
module.rt.args = {
    nice.level = -11
    rt.prio    = 88
}
"""


class AudioWiringTests(unittest.TestCase):
    def test_role_runs_with_the_dotfiles_and_skips_plans(self):
        entry = next(
            role
            for role in yaml.safe_load(SITE.read_text())[0]["roles"]
            if role["role"] == "audio"
        )
        self.assertEqual(entry["tags"], ["dotfiles", "audio"])
        self.assertFalse(entry["become"])
        self.assertIn("!= 'plan'", entry["when"])

    def test_dotfiles_role_no_longer_ships_the_audio_files(self):
        defaults = yaml.safe_load((DOTFILES / "defaults/main.yml").read_text())
        for directory in (".config/pipewire", ".config/wireplumber"):
            self.assertNotIn(directory, defaults["dotfiles_directories"])
            self.assertNotIn(directory, defaults["dotfiles_directory_handlers"])
            self.assertFalse((DOTFILES / "files/home" / directory).exists())
        handlers = yaml.safe_load((DOTFILES / "handlers/main.yml").read_text())
        self.assertNotIn(
            "Apply changed user audio configuration",
            [handler["name"] for handler in handlers],
        )

    def test_voice_effect_group_holds_the_ladspa_plugins_and_is_default(self):
        self.assertEqual(ARCH_GROUPS["26_voice_effects"], ["swh-plugins"])
        self.assertNotIn("swh-plugins", ARCH_GROUPS["01_base"])
        self.assertIn("noise-suppression-for-voice", ARCH_GROUPS["01_base"])
        self.assertIn("26_voice_effects", WORKSTATION)
        self.assertEqual(DEFAULTS["audio_voice_effects_group"], "26_voice_effects")

    def test_echo_cancel_options_are_read_by_the_webrtc_module(self):
        self.assertLessEqual(set(DEFAULTS["audio_echo_cancel_args"]), WEBRTC_KEYS)

    def test_quantum_is_a_power_of_two_holding_a_webrtc_frame(self):
        # PipeWire rounds a requested quantum down to a power of two, so 480
        # (one WebRTC frame) ran the graph at 256, under one frame per cycle.
        quantum = DEFAULTS["audio_quantum"]
        self.assertEqual(quantum & (quantum - 1), 0, quantum)
        self.assertGreaterEqual(quantum, DEFAULTS["audio_rate"] // 100)

    def test_kept_effects_and_unique_node_names(self):
        effects = DEFAULTS["audio_voice_effects"]
        self.assertEqual({effect["name"] for effect in effects}, EFFECTS)
        for effect in effects:
            names = [node["name"] for node in effect["nodes"]]
            self.assertEqual(len(names), len(set(names)), effect["name"])

    def test_obsolete_checksum_matches_the_shipped_realtime_file(self):
        shipped = hashlib.sha1(REALTIME_SHIPPED.encode(), usedforsecurity=False)
        self.assertEqual(
            DEFAULTS["audio_obsolete_files"], {REALTIME: shipped.hexdigest()}
        )


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class PulseClientRestartTests(unittest.TestCase):
    """The audio handler restarts pipewire-pulse; SwayOSD must follow it."""

    UNITS = DOTFILES / "files/home/.config/systemd/user"

    def test_swayosd_server_restarts_with_pipewire_pulse(self):
        unit = configparser.ConfigParser(strict=False, interpolation=None)
        unit.read(self.UNITS / "swayosd-server.service")
        self.assertIn("pipewire-pulse.service", unit["Unit"]["PartOf"].split())
        self.assertIn("pipewire-pulse.service", unit["Unit"]["After"].split())
        self.assertEqual(unit["Service"]["ExecStart"], "/usr/bin/swayosd-server")
        link = self.UNITS / "graphical-session.target.wants/swayosd-server.service"
        self.assertEqual(os.readlink(link), "../swayosd-server.service")

    def test_hyprland_no_longer_launches_its_own_swayosd_server(self):
        config = (DOTFILES / "files/home/.config/hypr/config.lua").read_text()
        self.assertNotIn('"/usr/bin/swayosd-server"', config)


class AudioRoleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.config = self.work / "home/.config"
        self.pipewire = self.config / "pipewire/pipewire.conf.d"
        self.wireplumber = self.config / "wireplumber/wireplumber.conf.d"
        self.data = self.work / "home/.local/share"
        self.script = self.data / "wireplumber/scripts/dotfiles-voice-sources.lua"
        binary = self.work / "bin"
        binary.mkdir()
        self.log = self.work / "systemctl.log"
        systemctl = binary / "systemctl"
        systemctl.write_text(f'#!/bin/sh\necho "$*" >> "{self.log}"\n')
        systemctl.chmod(0o755)
        self.environment = ansible_test_environment(self.work)
        self.environment["ANSIBLE_ROLES_PATH"] = str(ROOT / "ansible/roles")
        self.path = f"{binary}:{os.environ['PATH']}"

    def run_role(self, groups=("26_voice_effects",), succeed=True, **extra):
        playbook = write_playbook(
            self.work / "play.yml",
            [
                local_play(
                    environment={"PATH": self.path},
                    vars={
                        "packages_selected_groups": list(groups),
                        "audio_config_home": str(self.config),
                        "audio_data_home": str(self.data),
                        **extra,
                    },
                    pre_tasks=[
                        {
                            "name": "Provide isolated facts",
                            "ansible.builtin.set_fact": {
                                "ansible_facts": {"os_family": "Archlinux"}
                            },
                        }
                    ],
                    roles=["audio"],
                )
            ],
        )
        result = run_playbook(playbook, cwd=self.work, env=self.environment)
        play_output(self, result, succeed)
        return result.stdout

    def assert_smart_filter_chain(self, text, chain):
        """chain lists the filters from the applications to the microphone."""
        # The wiring must come from the smart filter chain alone: a stage that
        # targets another one, or a priority that makes a stage the default
        # source, lets the chain record itself.
        for wiring in ("target.object", "priority.session", "node.dont-fallback"):
            self.assertNotIn(wiring, text)
        names = re.findall(r'filter\.smart\.name\s*= "([^"]+)"', text)
        self.assertEqual(sorted(names), sorted(chain))
        self.assertEqual(len(re.findall(r"filter\.smart\s*= true", text)), len(chain))
        self.assertEqual(
            len(re.findall(r"filter\.smart\.targetable\s*= true", text)), len(chain)
        )
        for nearer, farther in itertools.pairwise(chain):
            self.assertRegex(
                text, rf'filter\.smart\.before\s*= \[ "{re.escape(farther)}" \]'
            )
            self.assertRegex(
                text, rf'filter\.smart\.after\s*= \[ "{re.escape(nearer)}" \]'
            )
        if len(chain) == 1:
            self.assertNotRegex(text, r"filter\.smart\.(before|after)\s*=")

    @unittest.skipUnless(shutil.which("spa-json-dump"), "requires spa-json-dump")
    def test_rendered_files_are_valid_spa_json(self):
        quoted = {
            "name": "quoted",
            "description": 'Voix "test" \\ fin',
            "nodes": [
                {
                    "type": "builtin",
                    "name": "gain",
                    "label": "bq_highshelf",
                    "control": {"Freq": 1000.0, "Q": 0.707, "Gain": 1.0},
                }
            ],
        }
        for rnnoise in (True, False):
            with self.subTest(rnnoise=rnnoise):
                self.run_role(
                    audio_rnnoise_enabled=rnnoise,
                    audio_voice_effects=[*DEFAULTS["audio_voice_effects"], quoted],
                )
                for path in [*self.pipewire.iterdir(), *self.wireplumber.iterdir()]:
                    result = subprocess.run(
                        ["spa-json-dump", str(path)],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode, 0, f"{path}: {result.stderr}")

    def test_arch_host_gets_rnnoise_and_every_effect(self):
        output = self.run_role()
        echo = (self.pipewire / "20-echo-cancel.conf").read_text()
        effects = (self.pipewire / "30-voice-effects.conf").read_text()

        # The module turns an unlisted option on, so every one is written.
        self.assertEqual(
            set(re.findall(r"webrtc\.(\w+)", echo)), WEBRTC_KEYS - {"mobile_mode"}
        )
        # RNNoise removes the noise and the keyboard clicks; PipeWire never
        # reads the voice detection result.
        self.assertIn("webrtc.noise_suppression = false", echo)
        self.assertIn("webrtc.transient_suppression = false", echo)
        self.assertIn("webrtc.voice_detection = false", echo)
        self.assertIn("audio.channels = 1", echo)
        self.assertIn("audio.position = [ MONO ]", echo)
        latency = f'"{DEFAULTS["audio_quantum"]}/{DEFAULTS["audio_rate"]}"'
        self.assertRegex(echo, r"node\.latency\s*= " + re.escape(latency))
        self.assertIn("label = noise_suppressor_mono", echo)
        self.assert_smart_filter_chain(echo, ["voice.clean", "voice.echo-cancel"])
        self.assertIn('node.name    = "voice.echo-cancel.monitor"', echo)
        self.assert_input_streams_are_passive(echo)
        self.assertEqual(echo.count("flags = [ nofail ]"), 2)
        self.assertEqual(
            set(re.findall(r'node\.name\s*= "([^"]+)"', echo)),
            {
                "voice.clean",
                "voice.clean.capture",
                "voice.echo-cancel",
                "voice.echo-cancel.capture",
                "voice.echo-cancel.monitor",
            },
        )

        sources = set(re.findall(r'node\.name = "voice\.(\w+)"  media', effects))
        self.assertEqual(sources, EFFECTS)
        for effect in EFFECTS:
            self.assertIn(f'node.name = "voice.{effect}.capture"', effects)
        self.assertNotIn("Microphone (", effects)
        self.assertEqual(effects.count('target.object = "voice.clean"'), len(EFFECTS))
        self.assertEqual(effects.count("flags = [ nofail ]"), len(EFFECTS))
        self.assertNotIn("/usr/lib/ladspa", effects)
        self.assertIn('{ output = "presence:Out"  input = "limit:Input 1" }', effects)
        self.assertIn('outputs = [ "limit:Output 1" ]', effects)
        self.assertIn('outputs = [ "reverb:Left output" ]', effects)

        bluez = (self.wireplumber / "50-bluez-config.conf").read_text()
        self.assertNotRegex(bluez, r"(?m)^\s*bluez5\.codecs")
        self.assertNotIn("ldac.quality", bluez)
        self.assertTrue((self.wireplumber / "50-disable-suspend.conf").is_file())

        self.assertIn("RUNNING HANDLER [audio : Apply changed user audio", output)
        self.assertEqual(
            self.log.read_text(),
            "--user --no-block try-reload-or-restart pipewire.service "
            "pipewire-pulse.service wireplumber.service\n",
        )
        self.log.unlink()
        self.assertIn("changed=0", self.run_role())
        self.assertFalse(self.log.exists())

    def assert_input_streams_are_passive(self, echo):
        # An active stream on the speaker monitor runs the whole microphone
        # chain whenever a sound plays, even with nothing recording.
        streams = re.findall(
            r'node\.name\s*= "([^"]+\.(?:capture|monitor))"\s*\n'
            r"\s*node\.passive\s*= (\w+)",
            echo,
        )
        names = set(re.findall(r'node\.name\s*= "([^"]+\.(?:capture|monitor))"', echo))
        self.assertEqual({name for name, _ in streams}, names)
        self.assertEqual({passive for _, passive in streams}, {"true"})

    def test_without_rnnoise_the_echo_canceller_is_the_clean_source(self):
        self.run_role(audio_rnnoise_enabled=False)
        echo = (self.pipewire / "20-echo-cancel.conf").read_text()
        self.assert_input_streams_are_passive(echo)
        self.assertNotIn("filter-chain", echo)
        self.assert_smart_filter_chain(echo, ["voice.clean"])
        self.assertEqual(
            set(re.findall(r'node\.name\s*= "([^"]+)"', echo)),
            {"voice.clean", "voice.clean.capture", "voice.clean.monitor"},
        )
        self.assertIn("webrtc.noise_suppression = true", echo)
        self.assertIn("webrtc.transient_suppression = true", echo)
        self.assertIn("webrtc.voice_detection = false", echo)

    def test_host_settings_remove_the_effects_and_the_suspend_policy(self):
        self.run_role()
        self.run_role(groups=(), audio_disable_suspend=False)
        self.assertFalse((self.pipewire / "30-voice-effects.conf").exists())
        self.assertFalse((self.wireplumber / "50-disable-suspend.conf").exists())
        self.assertTrue((self.pipewire / "20-echo-cancel.conf").is_file())

    def test_shipped_realtime_file_is_deleted_and_an_edited_one_kept(self):
        realtime = self.config / REALTIME
        realtime.parent.mkdir(parents=True)
        realtime.write_text(REALTIME_SHIPPED)
        self.run_role()
        self.assertFalse(realtime.exists())

        realtime.write_text(REALTIME_SHIPPED.replace("88", "90"))
        output = self.run_role()
        self.assertTrue(realtime.exists())
        self.assertIn("was changed by hand, so it is kept.", output)

    def test_linked_realtime_file_is_kept_and_reported(self):
        realtime = self.config / REALTIME
        realtime.parent.mkdir(parents=True)
        shipped = self.work / "shipped.conf"
        shipped.write_text(REALTIME_SHIPPED)
        realtime.symlink_to(shipped)
        output = self.run_role()
        self.assertTrue(realtime.is_symlink())
        self.assertIn("is not a regular file, so it is kept.", output)

    def test_quantum_override_under_a_frame_or_not_a_power_of_two_is_refused(self):
        # 480 is one frame but PipeWire runs it at 256; 512 holds a 48 kHz
        # frame but not a 96 kHz one (960 samples).
        for quantum, rate in ((480, 48000), (512, 96000)):
            with self.subTest(quantum=quantum, rate=rate):
                output = self.run_role(
                    succeed=False, audio_quantum=quantum, audio_rate=rate
                )
                self.assertIn("Check the echo canceller quantum", output)
                self.assertFalse(self.pipewire.exists())

    def test_linked_configuration_directory_is_refused(self):
        clone = self.work / "clone/pipewire"
        clone.mkdir(parents=True)
        self.config.mkdir(parents=True)
        (self.config / "pipewire").symlink_to(clone)
        output = self.run_role(succeed=False)
        self.assertIn(
            "Refuse to write through a linked configuration directory", output
        )
        self.assertEqual(list(clone.iterdir()), [])
        self.assertFalse(self.log.exists())

    def test_strings_are_escaped_for_spa_json(self):
        effect = {
            "name": "quoted",
            "description": 'Voix "test"',
            "nodes": [{"type": "builtin", "name": "gain", "label": "bq_highshelf"}],
        }
        self.run_role(audio_voice_effects=[effect])
        effects = (self.pipewire / "30-voice-effects.conf").read_text()
        self.assertIn('node.description = "Voix \\"test\\""', effects)
        self.assertIn('node.name = "voice.quoted.capture"', effects)

    def test_voice_sources_script_is_written_and_wanted(self):
        self.run_role()
        script = self.script.read_text()
        self.assertIn('local PREFIX = "voice."', script)
        conf = (self.wireplumber / "60-voice-sources.conf").read_text()
        self.assertIn('name = "dotfiles-voice-sources.lua", type = script/lua', conf)
        # Nothing loads an optional feature that no component wants, and a
        # required script that fails stops WirePlumber: a required virtual
        # component wants the script instead.
        self.assertNotRegex(conf, r"custom\.dotfiles-voice-sources = required")
        self.assertIn("wants = [ custom.dotfiles-voice-sources ]", conf)
        self.assertIn("custom.dotfiles-voice-sources.wanted = required", conf)
        if shutil.which("luac"):
            result = subprocess.run(
                ["luac", "-p", str(self.script)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_node_prefix_outside_the_lua_safe_set_is_refused(self):
        output = self.run_role(succeed=False, audio_node_prefix='voice" ..')
        self.assertIn("Check the node prefix", output)
        self.assertFalse(self.script.exists())


# Runs the rendered WirePlumber script under plain Lua with stand-ins for the
# WirePlumber API, then feeds its hooks the events WirePlumber would send.
LUA_HARNESS = r"""
local hooks = {}
local smart_groups = { ["ec-group"] = true, ["rn-group"] = true }
Log = { open_topic = function ()
  return { info = function () end, debug = function () end }
end }
function Constraint (t) return t end
function EventInterest (t) return t end
function SimpleEventHook (spec)
  return { register = function () hooks [spec.name] = spec end }
end
local modules = {
  ["node-utils"] = {
    get_node_ranking = function (p)
      return { priority = tonumber (p ["priority.session"]) or 0, route_priority = 0 }
    end,
    compare_nodes = function (a, b) return a.priority > b.priority end,
  },
  ["filter-utils"] = {
    is_filter_smart = function (_, group) return smart_groups [group] == true end,
  },
  ["linking-utils"] = {
    unwrap_select_target_event = function (_, event)
      return nil, nil, event.si, event.si.properties, event.flags, event.data.target
    end,
  },
}
function require (name) return modules [name] end

local function event (data, extra)
  local e = extra or {}
  e.data = data
  e.get_data = function (self, key) return self.data [key] end
  e.set_data = function (self, key, value) self.data [key] = value end
  return e
end
local function json (list)
  return { parse = function () return list end }
end
local function linkable (name, group)
  local props = { ["node.name"] = name, ["node.link-group"] = group }
  return { properties = props,
           get_associated_proxy = function () return { properties = props } end }
end

dofile (arg [1])

local available = json {
  { ["node.name"] = "voice.clean", ["media.class"] = "Audio/Source", ["node.link-group"] = "rn-group" },
  { ["node.name"] = "voice.vader", ["media.class"] = "Audio/Source", ["node.link-group"] = "fx-group" },
  { ["node.name"] = "alsa_input.mic", ["media.class"] = "Audio/Source", ["priority.session"] = "2000" },
  { ["node.name"] = "alsa_output.speakers", ["media.class"] = "Audio/Sink", ["priority.session"] = "3000" },
}
local only_voice = json {
  { ["node.name"] = "voice.vader", ["media.class"] = "Audio/Source", ["node.link-group"] = "fx-group" },
}
local default = hooks ["dotfiles/voice-default-source"].execute
local cases = {
  { "voice.clean", available }, { "voice.vader", only_voice },
  { "alsa_input.mic", available }, { nil, available },
}
for _, case in ipairs (cases) do
  local e = event { ["selected-node"] = case [1], ["available-nodes"] = case [2] }
  default (e)
  print ("default", tostring (case [1]), tostring (e.data ["selected-node"]))
end

local targets = hooks ["dotfiles/voice-effect-targets"].execute
local stream = { properties = { ["node.name"] = "voice.echo-cancel.capture" } }
local link_cases = {
  { linkable ("voice.radio", "fx-group"), false },
  { linkable ("voice.radio", "fx-group"), true },
  { linkable ("voice.echo-cancel", "ec-group"), false },
  { linkable ("alsa_input.mic", nil), false },
}
for _, case in ipairs (link_cases) do
  local e = event ({ target = case [1] },
      { si = stream, flags = { has_defined_target = case [2] } })
  targets (e)
  print ("target", case [1].properties ["node.name"], tostring (case [2]),
      e.data.target and e.data.target.properties ["node.name"] or "nil")
end
"""


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
@unittest.skipUnless(shutil.which("lua"), "requires lua")
class VoiceSourcesHookTests(unittest.TestCase):
    """The WirePlumber hooks keep the chain from recording itself."""

    # The same isolated role run, without inheriting the role tests.
    setUp = AudioRoleTests.setUp
    run_role = AudioRoleTests.run_role

    def run_hooks(self):
        self.run_role()
        harness = self.work / "harness.lua"
        harness.write_text(LUA_HARNESS)
        result = subprocess.run(
            ["lua", str(harness), str(self.script)],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return [line.split("\t") for line in result.stdout.splitlines()]

    def test_a_voice_source_never_stays_the_default_source(self):
        defaults = [line[1:] for line in self.run_hooks() if line[0] == "default"]
        self.assertEqual(
            defaults,
            [
                # The stored choice voice.clean gives way to the real microphone,
                # not to the sink, the smart filter or an effect.
                ["voice.clean", "alsa_input.mic"],
                # Without a microphone there is no default source at all.
                ["voice.vader", "nil"],
                ["alsa_input.mic", "alsa_input.mic"],
                ["nil", "nil"],
            ],
        )

    def test_only_an_explicit_target_links_a_stream_to_a_voice_effect(self):
        targets = [line[1:] for line in self.run_hooks() if line[0] == "target"]
        self.assertEqual(
            targets,
            [
                ["voice.radio", "false", "nil"],
                ["voice.radio", "true", "voice.radio"],
                ["voice.echo-cancel", "false", "voice.echo-cancel"],
                ["alsa_input.mic", "false", "alsa_input.mic"],
            ],
        )


if __name__ == "__main__":
    unittest.main()
