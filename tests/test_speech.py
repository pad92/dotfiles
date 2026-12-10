"""Speech section: Piper packages, onnxruntime variant and the speech role."""

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import (
    COLLECTIONS,
    ROOT,
    ansible_test_environment,
    local_play,
    play_output,
    run_playbook,
    write_playbook,
)

SITE = ROOT / "ansible/site.yml"
ROLES = ROOT / "ansible/roles"
SPEECH_DEFAULTS = yaml.safe_load((ROLES / "speech/defaults/main.yml").read_text())
PACKAGES_DEFAULTS = yaml.safe_load((ROLES / "packages/defaults/main.yml").read_text())
SELECT_TASKS = yaml.safe_load((ROLES / "packages/tasks/select.yml").read_text())
VARIANT_TASK = "Add the onnxruntime variant of the selected GPU groups"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def directives(text):
    """Active lines of a speech-dispatcher file: a commented line does nothing."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]


class SpeechWiringTests(unittest.TestCase):
    def test_role_runs_with_the_home_roles_for_20_apps(self):
        entry = next(
            role
            for role in yaml.safe_load(SITE.read_text())[0]["roles"]
            if role["role"] == "speech"
        )
        self.assertEqual(entry["tags"], ["dotfiles", "speech"])
        self.assertIs(entry["become"], False)
        self.assertIn("!= 'plan'", entry["when"][0])
        self.assertIn("'20_apps' in", entry["when"][1])

    def test_default_voices_cover_french_and_english_from_a_pinned_revision(self):
        self.assertRegex(SPEECH_DEFAULTS["speech_voice_revision"], r"^[0-9a-f]{40}$")
        self.assertIn(
            "{{ speech_voice_revision }}", SPEECH_DEFAULTS["speech_voice_base_url"]
        )
        voices = SPEECH_DEFAULTS["speech_voices"]
        self.assertEqual([voice["language"] for voice in voices], ["fr", "en"])
        for voice in voices:
            with self.subTest(voice=voice["name"]):
                # The voice file name is the last part of its repository path.
                language, region, speaker, quality = voice["path"].split("/")
                self.assertEqual(voice["name"], f"{region}-{speaker}-{quality}")
                self.assertTrue(region.startswith(f"{language}_"))
                self.assertEqual(voice["language"], language)


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
@unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
class OnnxruntimeVariantTaskTests(unittest.TestCase):
    """The select.yml task itself, with the packages role defaults."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.environment = ansible_test_environment(self.work)

    def desired(self, packages, groups):
        task = next(task for task in SELECT_TASKS if task["name"] == VARIANT_TASK)
        defaults = {
            name: value
            for name, value in PACKAGES_DEFAULTS.items()
            if name.startswith("packages_onnxruntime_")
        }
        playbook = write_playbook(
            self.work / "play.yml",
            [
                local_play(
                    vars={
                        **defaults,
                        "packages_desired": packages,
                        "packages_selected_groups": groups,
                    },
                    tasks=[
                        task,
                        {
                            "ansible.builtin.debug": {
                                "msg": "DESIRED {{ packages_desired | to_json }}"
                            }
                        },
                    ],
                )
            ],
        )
        result = run_playbook(playbook, cwd=self.work, env=self.environment)
        output = play_output(self, result)
        match = re.search(r'"DESIRED (\[.*?\])"', output)
        assert match is not None, output
        return json.loads(match.group(1).replace('\\"', '"'))

    def test_nvidia_host_gets_the_cuda_variant(self):
        self.assertEqual(
            self.desired(["piper-tts", "vlc"], ["08_intel_modern", "09_nvidia_modern"]),
            ["onnxruntime-opt-cuda", "piper-tts", "python-onnxruntime-opt-cuda", "vlc"],
        )

    def test_intel_or_radeon_host_gets_the_cpu_variant(self):
        for gpu in ("08_intel_modern", "08_amd"):
            with self.subTest(gpu=gpu):
                self.assertEqual(
                    self.desired(["piper-tts"], ["01_base", gpu]),
                    ["onnxruntime-cpu", "piper-tts", "python-onnxruntime-cpu"],
                )

    def test_no_variant_without_piper(self):
        self.assertEqual(self.desired(["vlc"], ["09_nvidia_modern"]), ["vlc"])


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
@unittest.skipUnless(COLLECTIONS.is_dir(), "requires pinned Ansible collections")
class SpeechRoleTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.work = Path(temporary.name)
        self.home = self.work / "home"
        self.hub = self.work / "hub"
        self.config = self.home / ".config/speech-dispatcher"
        self.voices = self.home / ".local/share/piper-voices"
        self.stops = self.work / "stops"
        self.environment = ansible_test_environment(self.work)
        self.environment["ANSIBLE_ROLES_PATH"] = str(ROLES)
        self.catalog = [
            self.publish("fr", "fr_FR-test-medium", "fr/fr_FR/test/medium"),
            self.publish("en", "en_US-test-medium", "en/en_US/test/medium"),
        ]

    def publish(self, language, name, path, sample_rate=22050):
        folder = self.hub / path
        folder.mkdir(parents=True, exist_ok=True)
        model = f"model of {name}".encode()
        config = json.dumps({"audio": {"sample_rate": sample_rate}}).encode()
        (folder / f"{name}.onnx").write_bytes(model)
        (folder / f"{name}.onnx.json").write_bytes(config)
        return {
            "language": language,
            "name": name,
            "path": path,
            "model_sha256": sha256(model),
            "config_sha256": sha256(config),
        }

    def run_role(self, expect_success=True, **overrides):
        variables = {
            "speech_config_dir": str(self.config),
            "speech_voice_dir": str(self.voices),
            "speech_voice_base_url": self.hub.as_uri(),
            "speech_voices": self.catalog,
            "speech_stop_command": ["sh", "-c", f"echo stop >> {self.stops}"],
            **overrides,
        }
        playbook = write_playbook(
            self.work / "play.yml",
            [
                local_play(
                    vars=variables,
                    pre_tasks=[
                        {
                            "name": "Provide isolated facts",
                            "ansible.builtin.set_fact": {
                                "ansible_facts": {
                                    "env": {},
                                    "user_dir": str(self.home),
                                    "user_id": "tester",
                                }
                            },
                        }
                    ],
                    roles=["speech"],
                )
            ],
        )
        result = run_playbook(playbook, cwd=self.work, env=self.environment)
        if expect_success:
            return play_output(self, result)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def stop_count(self):
        return len(self.stops.read_text().splitlines()) if self.stops.exists() else 0

    def test_voices_and_routing_are_installed_once(self):
        self.run_role()
        for voice in self.catalog:
            with self.subTest(voice=voice["name"]):
                model = self.voices / f"{voice['name']}.onnx"
                self.assertEqual(
                    model.read_bytes(), f"model of {voice['name']}".encode()
                )
                self.assertEqual(model.stat().st_mode & 0o777, 0o644)
                self.assertTrue((self.voices / f"{voice['name']}.onnx.json").is_file())

        speechd = directives((self.config / "speechd.conf").read_text())
        # One AddModule line turns off module detection: espeak-ng must stay
        # declared, as the default for every other language.
        self.assertEqual(
            [line for line in speechd if "Module" in line],
            [
                'AddModule "piper-generic" "sd_generic" "piper-generic.conf"',
                'AddModule "espeak-ng" "sd_espeak-ng" "espeak-ng.conf"',
                "DefaultModule espeak-ng",
                'LanguageDefaultModule "fr" "piper-generic"',
                'LanguageDefaultModule "en" "piper-generic"',
            ],
        )

        module = directives((self.config / "modules/piper-generic.conf").read_text())
        # speech-dispatcher rewrites parts of the command beyond its own
        # variables, so the command only passes them to piper-speak.
        command = next(line for line in module if "piper-speak" in line)
        self.assertEqual(
            command,
            f"\"printf %s \\'$DATA\\' | {self.config}/piper-speak"
            " \\'$VOICE\\' \\'$RATE\\'\"",
        )
        self.assertEqual((self.config / "piper-speak").stat().st_mode & 0o777, 0o755)
        self.assertEqual(
            [line for line in module if line.startswith(("AddVoice", "DefaultVoice"))],
            [
                'AddVoice "fr" "FEMALE1" "fr_FR-test-medium"',
                'AddVoice "en" "FEMALE1" "en_US-test-medium"',
                'DefaultVoice "fr_FR-test-medium"',
            ],
        )
        self.assertEqual(self.stop_count(), 1)

        # Nothing changed: no download, no rewrite, the running daemon stays.
        output = self.run_role()
        self.assertIn("changed=0", output)
        self.assertEqual(self.stop_count(), 1)

    def fake_player(self):
        """piper-tts and pw-play stand-ins that record their arguments and input."""
        bin_dir = self.work / "bin"
        bin_dir.mkdir(exist_ok=True)
        for name in ("piper-tts", "pw-play"):
            script = bin_dir / name
            script.write_text(
                "#!/bin/sh\n"
                f'printf "%s\\n" "$*" > "{self.work}/{name}.args"\n'
                f'cat > "{self.work}/{name}.stdin"\n'
                "printf pcm\n"
            )
            script.chmod(0o755)
        return {**self.environment, "PATH": f"{bin_dir}:/usr/bin:/bin"}

    def speak(self, env, *arguments, text="Bonjour"):
        return subprocess.run(
            [str(self.config / "piper-speak"), *arguments],
            input=text,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def recorded(self, name):
        path = self.work / f"{name}.args"
        return path.read_text().split() if path.exists() else None

    def test_script_turns_the_speech_rate_into_a_length_scale(self):
        self.run_role()
        env = self.fake_player()
        # speech-dispatcher passes RATE = rate + 100, from 0 to 200, written
        # with two decimals: its module log showed "100.00", and integer-only
        # shell arithmetic crashed the module on the dot.
        cases = {
            "100.00": "1.00",
            "200.00": "0.50",
            "50.00": "2.00",
            "150.50": "0.66",
            "0.00": "4.00",
            "100": "1.00",
            "fast": "1.00",
        }
        for rate, scale in cases.items():
            with self.subTest(rate=rate):
                result = self.speak(env, "fr_FR-test-medium", rate)
                self.assertEqual(result.returncode, 0, result.stderr)
                piper = self.recorded("piper-tts")
                self.assertEqual(piper[piper.index("--length-scale") + 1], scale)

        self.assertEqual(
            self.recorded("piper-tts")[:2],
            ["--model", f"{self.voices}/fr_FR-test-medium.onnx"],
        )
        self.assertIn("--output-raw", self.recorded("piper-tts"))
        self.assertEqual((self.work / "piper-tts.stdin").read_text(), "Bonjour")
        # Piper writes raw PCM, which pw-play rejects without --raw.
        self.assertEqual(
            self.recorded("pw-play"),
            ["--raw", "--rate", "22050", "--channels", "1", "--format", "s16", "-"],
        )
        self.assertEqual((self.work / "pw-play.stdin").read_text(), "pcm")

    def test_script_refuses_a_voice_outside_the_voice_directory(self):
        self.run_role()
        env = self.fake_player()
        for voice in ("", "../secret", "fr FR", ".hidden"):
            with self.subTest(voice=voice):
                result = self.speak(env, voice, "100.00")
                self.assertEqual(result.returncode, 2)
                self.assertIn("invalid voice", result.stderr)
                self.assertIsNone(self.recorded("piper-tts"))

    def test_module_command_speaks_like_speech_dispatcher_runs_it(self):
        self.run_role()
        env = self.fake_player()
        module = (self.config / "modules/piper-generic.conf").read_text()
        command = re.search(r'^"(printf %s .*piper-speak.*)"$', module, re.MULTILINE)
        assert command is not None, module
        # speech-dispatcher unescapes \' and replaces its variables; the text
        # comes already quoted for the single quotes around it.
        shell = (
            command.group(1)
            .replace("\\'", "'")
            .replace("$DATA", "Hello there")
            .replace("$VOICE", "en_US-test-medium")
            .replace("$RATE", "150.00")
        )
        result = subprocess.run(
            ["sh", "-c", shell], env=env, capture_output=True, text=True, check=False
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        piper = self.recorded("piper-tts")
        self.assertEqual(piper[1], f"{self.voices}/en_US-test-medium.onnx")
        self.assertEqual(piper[piper.index("--length-scale") + 1], "0.66")
        self.assertEqual((self.work / "piper-tts.stdin").read_text(), "Hello there")

    def test_checksum_mismatch_fails_without_keeping_the_file(self):
        voice = {**self.catalog[0], "model_sha256": "0" * 64}
        output = self.run_role(expect_success=False, speech_voices=[voice])
        self.assertIn("checksum", output.lower())
        self.assertFalse((self.voices / f"{voice['name']}.onnx").exists())
        self.assertFalse((self.config / "speechd.conf").exists())

    def test_other_sample_rate_stops_before_the_configuration(self):
        voice = self.publish("de", "de_DE-test-low", "de/de_DE/test/low", 16000)
        output = self.run_role(
            expect_success=False, speech_voices=[*self.catalog, voice]
        )
        self.assertIn("de_DE-test-low plays at 16000 Hz", output)
        self.assertFalse((self.config / "speechd.conf").exists())

    def test_branch_revision_and_duplicate_language_are_refused(self):
        output = self.run_role(expect_success=False, speech_voice_revision="main")
        self.assertIn("full commit hash", output)
        duplicate = {**self.catalog[1], "language": "fr"}
        output = self.run_role(
            expect_success=False, speech_voices=[self.catalog[0], duplicate]
        )
        self.assertIn("one voice per language", output)
        self.assertFalse(self.voices.exists())


if __name__ == "__main__":
    unittest.main()
