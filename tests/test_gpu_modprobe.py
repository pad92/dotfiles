import unittest
from pathlib import Path

from jinja2 import Environment, StrictUndefined, UndefinedError

TEMPLATE = (
    Path(__file__).parents[1] / "ansible/roles/gpu/templates/gpu-modprobe.conf.j2"
)
I915_TEMPLATE = (
    Path(__file__).parents[1] / "ansible/roles/gpu/templates/i915-modprobe.conf.j2"
)


class GpuModprobeTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Ansible renders role templates with trim_blocks; a missing decision
        # fact must fail rather than render as false.
        cls.template = Environment(
            trim_blocks=True, undefined=StrictUndefined
        ).from_string(TEMPLATE.read_text(encoding="utf-8"))

    def render(self, rtd3_enabled):
        return self.template.render(
            gpu_nvidia_rtd3_enabled=rtd3_enabled,
            gpu_nvidia_rtd3_option="options nvidia NVreg_DynamicPowerManagement=0x02",
        )

    def test_without_rtd3_the_file_keeps_driver_defaults_and_no_vram_backup(self):
        config = self.render(False)

        self.assertNotIn("NVreg_DynamicPowerManagement", config)
        self.assertIn("NVreg_InitializeSystemMemoryAllocations=1", config)
        self.assertIn("options nvidia_drm modeset=1", config)
        self.assertNotIn("NVreg_PreserveVideoMemoryAllocations=1", config)
        self.assertNotIn("NVreg_UseKernelSuspendNotifiers", config)

    def test_rtd3_adds_only_the_fine_grained_option(self):
        without, with_rtd3 = self.render(False), self.render(True)

        self.assertEqual(
            with_rtd3.replace(
                "options nvidia NVreg_DynamicPowerManagement=0x02\n", "", 1
            ),
            without,
        )
        self.assertIn("\noptions nvidia NVreg_DynamicPowerManagement=0x02\n", with_rtd3)

    def test_missing_rtd3_decision_fails_to_render(self):
        with self.assertRaises(UndefinedError):
            self.template.render()

    def test_i915_guc_option_is_rendered_only_when_explicitly_configured(self):
        template = Environment().from_string(I915_TEMPLATE.read_text(encoding="utf-8"))

        self.assertIn(
            "options i915 enable_guc=3",
            template.render(gpu_i915_enable_guc=3),
        )


if __name__ == "__main__":
    unittest.main()
