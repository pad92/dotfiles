"""The blueman applet autostarts only on a host with a Bluetooth controller."""

import configparser
import shutil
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

ROLE = ROOT / "ansible/roles/dotfiles"
TEMPLATE = ROLE / "templates/home/.config/autostart/blueman.desktop.j2"


@unittest.skipUnless(shutil.which("ansible-playbook"), "requires ansible-playbook")
class BluetoothAutostartTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.work = Path(self.temporary.name)

    def render(self, devices, deployed=None, always=False):
        """Run the controller lookup of deploy.yml, then render the entry.

        deployed is the content of the entry an earlier deploy left, if any.
        """
        sysfs = self.work / "bluetooth"
        sysfs.mkdir()
        for device in devices:
            (sysfs / device).symlink_to(self.work)
        home = self.work / "home"
        if deployed is not None:
            (home / ".config/autostart").mkdir(parents=True)
            (home / ".config/autostart/blueman.desktop").write_text(deployed)
        deploy = yaml.safe_load((ROLE / "tasks/deploy.yml").read_text())
        lookup = deploy[
            : [task["name"] for task in deploy].index("Build managed path lists")
        ]
        entry = self.work / "blueman.desktop"
        play = local_play(
            vars={
                "dotfiles_bluetooth_sysfs": str(sysfs),
                "dotfiles_bluetooth_autostart_always": always,
                "dotfiles_bluetooth_autostart": ".config/autostart/blueman.desktop",
                "dotfiles_home": str(home),
            },
            tasks=lookup
            + [
                {
                    "ansible.builtin.template": {
                        "src": str(TEMPLATE),
                        "dest": str(entry),
                        "mode": "0600",
                    }
                }
            ],
        )
        play_output(
            self,
            run_playbook(
                write_playbook(self.work / "play.yml", [play]),
                env=ansible_test_environment(self.work),
            ),
        )
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(entry)
        return parser["Desktop Entry"]

    def test_without_a_controller_the_applet_is_hidden(self):
        # The bluetooth module alone creates the directory, not hciN.
        entry = self.render(["not-a-controller"])
        self.assertEqual(entry["Hidden"], "true")

    def test_an_entry_once_shown_stays_shown_without_the_controller(self):
        # An unplugged USB dongle is not proof that the host has none.
        entry = self.render([], deployed="[Desktop Entry]\nHidden=false\n")
        self.assertEqual(entry["Hidden"], "false")

    def test_a_hidden_entry_stays_hidden_without_a_controller(self):
        entry = self.render([], deployed="[Desktop Entry]\nHidden=true\n")
        self.assertEqual(entry["Hidden"], "true")

    def test_a_host_can_show_the_applet_without_a_controller(self):
        # The deploy overwrites dotfiles_bluetooth_present: this is the input.
        entry = self.render([], deployed="[Desktop Entry]\nHidden=true\n", always=True)
        self.assertEqual(entry["Hidden"], "false")

    def test_with_a_controller_the_applet_starts(self):
        entry = self.render(["hci0"])
        self.assertEqual(entry["Hidden"], "false")
        self.assertEqual(entry["Exec"], "blueman-applet")
        # A host without blueman skips the entry instead of failing it.
        self.assertEqual(entry["TryExec"], "blueman-applet")

    def test_the_entry_is_a_managed_template(self):
        defaults = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
        self.assertIn(
            {
                "src": "home/.config/autostart/blueman.desktop.j2",
                "dest": ".config/autostart/blueman.desktop",
            },
            defaults["dotfiles_templates"],
        )
        # Rendered outside a deploy, the entry keeps the applet.
        self.assertTrue(defaults["dotfiles_bluetooth_present"])
        self.assertEqual(
            defaults["dotfiles_bluetooth_autostart"],
            ".config/autostart/blueman.desktop",
        )


if __name__ == "__main__":
    unittest.main()
