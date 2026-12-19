"""Tests for the otelcol role: the collector configuration and the skip rules."""

import base64
import itertools
import shutil
import tempfile
import unittest
from pathlib import Path

import yaml
from ansible_test_environment import ROOT, ansible_test_environment, run_playbook

ROLE = ROOT / "ansible/roles/otelcol"
SOURCES = (
    "otelcol_journald_enabled",
    "otelcol_file_logs_enabled",
    "otelcol_docker_logs_enabled",
    "otelcol_host_metrics_enabled",
    "otelcol_process_metrics_enabled",
    "otelcol_systemd_metrics_enabled",
)
COMPONENT_KINDS = ("receivers", "processors", "exporters", "connectors")


def defaults():
    return yaml.safe_load((ROLE / "defaults/main.yml").read_text())


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class OtelcolConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)

    def run_play(
        self, tasks, variables, *arguments, gather_facts=False, expect_success=True
    ):
        playbook = self.work / "play.yml"
        playbook.write_text(
            yaml.safe_dump(
                [
                    {
                        "hosts": "localhost",
                        "connection": "local",
                        "gather_facts": gather_facts,
                        "vars": variables,
                        "tasks": tasks,
                    }
                ]
            )
        )
        result = run_playbook(
            playbook, *arguments, env=ansible_test_environment(self.work)
        )
        if expect_success:
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def render_all(self, combinations):
        """Render config.yaml.j2 once per combination of source switches."""
        tasks = [
            {
                "name": f"Render combination {index}",
                "ansible.builtin.template": {
                    "src": str(ROLE / "templates/config.yaml.j2"),
                    "dest": str(self.work / f"config-{index}.yaml"),
                    "mode": "0600",
                },
                "vars": dict(zip(SOURCES, switches)),
            }
            for index, switches in enumerate(combinations)
        ]
        variables = defaults() | {
            "otelcol_logs_endpoint": "https://logs.example.test",
            "otelcol_metrics_endpoint": "https://metrics.example.test/opentelemetry",
            "otelcol_host_name": "padstower.example.test",
        }
        for name in SOURCES:
            variables.pop(name)
        self.run_play(tasks, variables)
        return [
            yaml.safe_load((self.work / f"config-{index}.yaml").read_text())
            for index in range(len(combinations))
        ]

    def assert_consistent(self, config, switches):
        """Every pipeline names defined components, and each one is used."""
        enabled = dict(zip(SOURCES, switches))
        defined = {
            kind: set((config.get(kind) or {}).keys()) for kind in COMPONENT_KINDS
        }
        pipelines = config["service"].get("pipelines") or {}
        used = {kind: set() for kind in COMPONENT_KINDS}
        for name, pipeline in pipelines.items():
            for receiver in pipeline["receivers"]:
                kind = (
                    "connectors" if receiver in defined["connectors"] else "receivers"
                )
                self.assertIn(receiver, defined[kind], name)
                used[kind].add(receiver)
            for processor in pipeline.get("processors", []):
                self.assertIn(processor, defined["processors"], name)
                used["processors"].add(processor)
            for exporter in pipeline["exporters"]:
                kind = (
                    "connectors" if exporter in defined["connectors"] else "exporters"
                )
                self.assertIn(exporter, defined[kind], name)
                used[kind].add(exporter)
        for kind in COMPONENT_KINDS:
            self.assertEqual(defined[kind], used[kind], kind)

        self.assertEqual(
            "journald" in defined["receivers"], enabled["otelcol_journald_enabled"]
        )
        self.assertEqual(
            "file_log/docker" in defined["receivers"],
            enabled["otelcol_docker_logs_enabled"],
        )
        metrics = any(
            enabled[name]
            for name in (
                "otelcol_host_metrics_enabled",
                "otelcol_process_metrics_enabled",
                "otelcol_systemd_metrics_enabled",
            )
        )
        self.assertEqual("metrics" in pipelines, metrics)

    def test_every_source_combination_is_consistent(self):
        combinations = list(itertools.product([False, True], repeat=len(SOURCES)))
        # One logs source and one metrics source at least: the role refuses
        # nothing else, but a collector with no pipeline does not start.
        combinations = [
            switches
            for switches in combinations
            if any(switches[:3]) or any(switches[3:])
        ]
        for switches, config in zip(combinations, self.render_all(combinations)):
            with self.subTest(switches=dict(zip(SOURCES, switches))):
                self.assert_consistent(config, switches)

    def test_host_name_endpoints_and_credentials_file(self):
        (config,) = self.render_all([(True,) * len(SOURCES)])
        attributes = config["processors"]["resource/host"]["attributes"]
        self.assertEqual(attributes[0]["value"], "padstower.example.test")
        for name, exporter in config["exporters"].items():
            with self.subTest(exporter=name):
                expected = (
                    "https://metrics.example.test/opentelemetry"
                    if name == "otlp_http/metrics"
                    else "https://logs.example.test"
                )
                self.assertEqual(exporter["endpoint"], expected)
                self.assertEqual(
                    exporter["headers"]["Authorization"],
                    "${file:/etc/otelcol/ingest.auth}",
                )
        self.assertEqual(config["processors"]["memory_limiter"]["limit_mib"], 200)
        self.assertEqual(config["processors"]["memory_limiter"]["spike_limit_mib"], 40)

    def test_enabled_host_without_password_changes_nothing(self):
        variables = {
            "otelcol_enabled": True,
            "otelcol_logs_endpoint": "https://logs.example.test",
            "otelcol_metrics_endpoint": "https://metrics.example.test",
            "otelcol_config_dir": str(self.work / "etc"),
            "otelcol_state_dir": str(self.work / "state"),
            "otelcol_install_dir": str(self.work / "opt"),
        }
        result = self.run_play(
            [{"ansible.builtin.include_role": {"name": str(ROLE)}}], variables
        )
        self.assertIn("OpenTelemetry Collector skipped", result.stdout)
        self.assertRegex(result.stdout, r"changed=0\b")
        for directory in ("etc", "state", "opt"):
            self.assertFalse((self.work / directory).exists(), directory)

    def enabled_variables(self):
        return {
            "otelcol_enabled": True,
            "otelcol_logs_endpoint": "https://logs.example.test",
            "otelcol_metrics_endpoint": "https://metrics.example.test",
            "otelcol_auth": base64.b64encode(b"collector:test").decode(),
            "otelcol_user": "otelcol-check-test",
            "otelcol_config_dir": str(self.work / "etc"),
            "otelcol_state_dir": str(self.work / "state"),
            "otelcol_install_dir": str(self.work / "opt"),
            "otelcol_binary_link": str(self.work / "bin/otelcol-contrib"),
        }

    def test_check_mode_on_a_new_host_does_not_download(self):
        # make check on a host without the collector: the release directory
        # is only planned, so the download must wait for the real run.
        result = self.run_play(
            [{"ansible.builtin.include_role": {"name": str(ROLE)}}],
            self.enabled_variables(),
            "--check",
            gather_facts=True,
        )
        self.assertRegex(result.stdout, r"failed=0\b")
        self.assertRegex(
            result.stdout,
            r"TASK \[[^]\n]*otelcol : Download the collector release\][^\n]*\n"
            r"skipping: \[localhost\]",
        )
        self.assertFalse((self.work / "opt").exists())

    def test_credentials_must_be_base64(self):
        # user:password in clear, the form before base64, would reach the
        # Authorization header as is and fail on every request.
        variables = self.enabled_variables() | {"otelcol_auth": "collector:secret"}
        result = self.run_play(
            [{"ansible.builtin.include_role": {"name": str(ROLE)}}],
            variables,
            "--check",
            gather_facts=True,
            expect_success=False,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Invalid collector settings", result.stdout)
        self.assertNotIn("secret", result.stdout + result.stderr)

    def test_old_releases_are_removed(self):
        # A version bump must not leave the binary of the previous release.
        variables = self.enabled_variables()
        current = self.work / "opt" / defaults()["otelcol_version"]
        old = self.work / "opt" / "0.1.0"
        for release in (current, old):
            release.mkdir(parents=True)
            (release / "otelcol-contrib").touch()
        result = self.run_play(
            [{"ansible.builtin.include_role": {"name": str(ROLE)}}],
            variables,
            "--check",
            gather_facts=True,
        )
        self.assertRegex(result.stdout, r"failed=0\b")
        removals = result.stdout.split("Remove the releases of other versions", 1)[1]
        removals = removals.split("TASK [", 1)[0]
        self.assertIn(f"(item={old})", removals)
        self.assertNotIn(f"(item={current})", removals)


if __name__ == "__main__":
    unittest.main()
