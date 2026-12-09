"""NVIDIA runtime D3 on hybrid laptops: module option and persistence daemon.

The role's own tasks run in a temporary directory, in the order of
tasks/main.yml: the runtime PM tasks after hardware detection, the runtime D3
tasks, then the kernel module option tasks.
The detection result and the service list are injected; systemctl, udev and
the initramfs handlers are replaced by markers, so nothing touches the host.
"""

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

import yaml
from ansible_test_environment import (
    ROOT,
    ansible_test_environment,
    local_play,
    play_output,
    run_playbook,
    write_playbook,
)

ROLE = ROOT / "ansible/roles/gpu"
# The managed file as every host but a modern hybrid laptop gets it.
BASE_NVIDIA_CONF = (
    "# Managed by dotfiles. Local changes will be overwritten.\n"
    "options nvidia NVreg_InitializeSystemMemoryAllocations=1\n"
    "options nvidia_drm modeset=1\n"
)
RTD3_LINE = "options nvidia NVreg_DynamicPowerManagement=0x02\n"
HYBRID_NVIDIA_CONF = (
    "# Managed by dotfiles. Local changes will be overwritten.\n"
    "options nvidia NVreg_InitializeSystemMemoryAllocations=1\n"
    + RTD3_LINE
    + "options nvidia_drm modeset=1\n"
)
MODPROBE_TASKS = (
    "Configure GPU kernel module options for the selected profiles",
    "Remove GPU kernel module options the selected profiles do not need",
    "Regenerate the initramfs before the next role",
)
PERSISTENCED = "nvidia-persistenced.service"
STAND_IN = "SYSTEMCTL STAND-IN"
INITRAMFS_HANDLER = "HANDLER Regenerate Arch initramfs"


def stand_in(tasks: list[dict[str, Any]], services: dict[str, Any]) -> None:
    """Swap the host-facing modules for injected facts and markers, in place."""
    for task in tasks:
        stand_in(task.get("block", []), services)
        if "ansible.builtin.service_facts" in task:
            task.pop("ansible.builtin.service_facts")
            task["ansible.builtin.set_fact"] = {
                "ansible_facts": "{{ ansible_facts | combine({'services': "
                + json.dumps(services)
                + "}) }}"
            }
        if "ansible.builtin.systemd_service" in task:
            arguments = task.pop("ansible.builtin.systemd_service")
            call = " ".join(f"{key}={arguments[key]}" for key in sorted(arguments))
            task["ansible.builtin.debug"] = {"msg": f"{STAND_IN} {call}"}


class NvidiaRuntimeD3Tests(unittest.TestCase):
    def run_role_tasks(
        self,
        detection: str,
        groups: tuple[str, ...] = ("09_nvidia_modern",),
        existing: str | None = None,
        services: dict[str, Any] | None = None,
        later_role_fails: bool = False,
        **extra: Any,
    ) -> tuple[str | None, str]:
        """Run the tasks; return the resulting nvidia.conf (or None) and output.

        later_role_fails adds a failing task after the role's own, as a role
        that runs later in site.yml would.
        """
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            for directory in ("modprobe.d", "udev"):
                (work / directory).mkdir()
            nvidia_conf = work / "modprobe.d/nvidia.conf"
            if existing is not None:
                nvidia_conf.write_text(existing)

            def redirect(path: Path) -> Any:
                text = path.read_text()
                text = text.replace("/etc/modprobe.d/", f"{work}/modprobe.d/")
                text = text.replace("/etc/udev/rules.d/", f"{work}/udev/")
                return yaml.safe_load(text)

            runtime_pm = [
                task
                for task in redirect(ROLE / "tasks/runtime_pm.yml")
                if "ansible.builtin.script" not in task
            ] + redirect(ROLE / "tasks/runtime_d3.yml")
            for task in runtime_pm:
                copy = task.get("ansible.builtin.copy")
                if copy:
                    copy["src"] = str(ROLE / "files" / copy["src"])
                    copy.pop("owner")
                    copy.pop("group")
            modprobe = [
                task
                for task in redirect(ROLE / "tasks/main.yml")
                if task["name"] in MODPROBE_TASKS
            ]
            self.assertEqual(len(modprobe), len(MODPROBE_TASKS))
            for task in modprobe:
                options = task.get("ansible.builtin.template")
                if options:
                    options.pop("owner")
                    options.pop("group")
            tasks = runtime_pm + modprobe
            if later_role_fails:
                tasks.append(
                    {
                        "name": "Fail like a later role",
                        "ansible.builtin.fail": {"msg": "LATER ROLE FAILED"},
                    }
                )
            stand_in(tasks, services or {})
            role_vars = {
                **redirect(ROLE / "defaults/main.yml"),
                **redirect(ROLE / "vars/main.yml"),
            }
            for entry in role_vars["gpu_modprobe_files"]:
                entry["src"] = str(ROLE / "templates" / entry["src"])
            play_vars = {
                **role_vars,
                "packages_selected_groups": list(groups),
                "gpu_hybrid_laptop_detection": {"stdout": detection},
                **extra,
            }
            # Guard the fixture itself: no task may still aim at the host.
            self.assertNotIn("/etc/", yaml.safe_dump([tasks, play_vars]))
            playbook = write_playbook(
                work / "play.yml",
                [
                    local_play(
                        vars=play_vars,
                        pre_tasks=[
                            {
                                "name": "Provide isolated facts",
                                "ansible.builtin.set_fact": {
                                    "ansible_facts": {"os_family": "Archlinux"}
                                },
                            }
                        ],
                        tasks=tasks,
                        handlers=[
                            {
                                "name": handler["name"],
                                "ansible.builtin.debug": {
                                    "msg": f"HANDLER {handler['name']}"
                                },
                            }
                            for handler in yaml.safe_load(
                                (ROLE / "handlers/main.yml").read_text()
                            )
                        ],
                    )
                ],
            )
            output = play_output(
                self,
                run_playbook(playbook, env=ansible_test_environment(work)),
                succeed=not later_role_fails,
            )
            content = nvidia_conf.read_text() if nvidia_conf.exists() else None
            return content, output

    def test_role_decides_runtime_d3_between_detection_and_module_options(self):
        steps = [
            task.get("ansible.builtin.import_tasks", task["name"])
            for task in yaml.safe_load((ROLE / "tasks/main.yml").read_text())
        ]

        self.assertLess(steps.index("runtime_pm.yml"), steps.index("runtime_d3.yml"))
        self.assertLess(steps.index("runtime_d3.yml"), steps.index(MODPROBE_TASKS[0]))

    # A second run would find nvidia.conf up to date and notify nothing, so
    # the initramfs must be regenerated before anything later can fail.
    def test_initramfs_is_regenerated_even_when_a_later_role_fails(self):
        content, output = self.run_role_tasks("true", later_role_fails=True)
        self.assertEqual(content, HYBRID_NVIDIA_CONF)
        self.assertIn("LATER ROLE FAILED", output)
        self.assertIn(INITRAMFS_HANDLER, output)

    # nvidia.conf

    def test_modern_hybrid_laptop_gets_fine_grained_rtd3_and_new_initramfs(self):
        content, output = self.run_role_tasks("true")

        self.assertEqual(content, HYBRID_NVIDIA_CONF)
        self.assertIn(INITRAMFS_HANDLER, output)

    def test_modern_hybrid_laptop_rerun_leaves_file_and_initramfs_alone(self):
        content, output = self.run_role_tasks("true", existing=HYBRID_NVIDIA_CONF)

        self.assertEqual(content, HYBRID_NVIDIA_CONF)
        self.assertNotIn(INITRAMFS_HANDLER, output)

    def test_legacy_driver_on_hybrid_laptop_keeps_the_base_file(self):
        content, _ = self.run_role_tasks("true", groups=("09_nvidia_legacy",))

        self.assertEqual(content, BASE_NVIDIA_CONF)

    def test_desktop_keeps_the_base_file_and_drops_a_stale_rtd3_option(self):
        content, output = self.run_role_tasks("false", existing=HYBRID_NVIDIA_CONF)

        self.assertEqual(content, BASE_NVIDIA_CONF)
        self.assertIn(INITRAMFS_HANDLER, output)

    def test_incomplete_detection_keeps_the_existing_rtd3_choice(self):
        for existing, expected in (
            (HYBRID_NVIDIA_CONF, HYBRID_NVIDIA_CONF),
            (BASE_NVIDIA_CONF, BASE_NVIDIA_CONF),
            (None, BASE_NVIDIA_CONF),
        ):
            with self.subTest(existing=existing):
                content, output = self.run_role_tasks("unknown", existing=existing)

                self.assertEqual(content, expected)
                if existing is not None:
                    self.assertNotIn(INITRAMFS_HANDLER, output)

    def test_incomplete_detection_ignores_a_commented_rtd3_option(self):
        commented = BASE_NVIDIA_CONF + "# " + RTD3_LINE
        content, _ = self.run_role_tasks("unknown", existing=commented)

        self.assertEqual(content, BASE_NVIDIA_CONF)

    def test_opt_out_removes_the_rtd3_option_on_a_hybrid_laptop(self):
        for detection in ("true", "unknown"):
            with self.subTest(detection=detection):
                content, _ = self.run_role_tasks(
                    detection,
                    existing=HYBRID_NVIDIA_CONF,
                    gpu_nvidia_runtime_d3=False,
                )

                self.assertEqual(content, BASE_NVIDIA_CONF)

    # nvidia-persistenced

    def persistenced_calls(self, detection: str, **kwargs: Any) -> list[str]:
        _, output = self.run_role_tasks(detection, **kwargs)
        return [line for line in output.splitlines() if STAND_IN in line]

    def test_modern_hybrid_laptop_stops_and_disables_persistenced(self):
        calls = self.persistenced_calls(
            "true",
            services={PERSISTENCED: {"state": "running", "status": "enabled"}},
        )

        # Stopped and disabled, not masked: the user can still start it.
        self.assertEqual(len(calls), 1, calls)
        self.assertIn(
            f'{STAND_IN} enabled=False name={PERSISTENCED} state=stopped"',
            calls[0],
        )

    def test_persistenced_is_left_alone_outside_a_modern_hybrid_laptop(self):
        present = {PERSISTENCED: {"state": "running", "status": "enabled"}}
        for label, detection, kwargs in (
            ("absent unit", "true", {"services": {}}),
            ("desktop", "false", {"services": present}),
            ("incomplete detection", "unknown", {"services": present}),
            (
                "legacy driver",
                "true",
                {"services": present, "groups": ("09_nvidia_legacy",)},
            ),
            (
                "opt-out",
                "true",
                {"services": present, "gpu_nvidia_runtime_d3": False},
            ),
        ):
            with self.subTest(label):
                self.assertEqual(self.persistenced_calls(detection, **kwargs), [])


if __name__ == "__main__":
    unittest.main()
