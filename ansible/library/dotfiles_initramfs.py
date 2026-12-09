#!/usr/bin/python
"""Regenerate initramfs images and report files whose contents changed."""

from __future__ import annotations

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: dotfiles_initramfs
short_description: Regenerate initramfs images and report changed files
description:
  - Runs the selected initramfs generator.
  - Reports changed files below /boot and /efi and supports check mode.
options:
  generator:
    description: Installed initramfs generator to run.
    required: true
    choices: [mkinitcpio, dracut]
    type: str
  report_roots:
    description: Complete list of output trees configured for the generator and its hooks.
    type: list
    elements: path
    default: [/boot, /efi]
author: Dotfiles maintainers
"""


def main() -> None:
    module = AnsibleModule(
        argument_spec={
            "report_roots": {
                "type": "list",
                "elements": "path",
                "default": ["/boot", "/efi"],
            },
            "generator": {
                "type": "str",
                "choices": ["mkinitcpio", "dracut"],
                "required": True,
            },
        },
        supports_check_mode=True,
    )
    # Defer custom utilities until after argument discovery by ansible-lint.
    from ansible.module_utils.dotfiles_files import run_and_report

    generator = module.params["generator"]
    command = (
        ["mkinitcpio", "-P"]
        if generator == "mkinitcpio"
        else ["dracut", "--regenerate-all", "--force"]
    )
    roots = module.params["report_roots"]
    if module.check_mode:
        module.exit_json(changed=True, changed_files=[], planned_command=command)
    run_and_report(module, command, roots)


if __name__ == "__main__":
    main()
