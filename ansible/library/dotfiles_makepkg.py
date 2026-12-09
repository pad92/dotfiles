#!/usr/bin/python
"""Build a local Arch package and report generated files."""

from __future__ import annotations

import os

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: dotfiles_makepkg
short_description: Build a local Arch package and report generated files
description:
  - Runs makepkg without privilege escalation in the supplied build directory.
  - Reports new or modified files and supports check mode.
options:
  path:
    description: Directory containing the package recipe.
    required: true
    type: path
author: Dotfiles maintainers
"""


def main() -> None:
    module = AnsibleModule(
        argument_spec={"path": {"type": "path", "required": True}},
        supports_check_mode=True,
    )
    # Defer custom utilities until after argument discovery by ansible-lint.
    from ansible.module_utils.dotfiles_files import run_and_report

    root = os.path.realpath(module.params["path"])
    environment = dict(os.environ)
    environment.update(
        {
            name: root
            for name in ("PKGDEST", "SRCDEST", "SRCPKGDEST", "LOGDEST", "BUILDDIR")
        }
    )
    if module.check_mode:
        module.exit_json(changed=True, changed_files=[])
    run_and_report(
        module, ["makepkg", "--noconfirm"], [root], cwd=root, env=environment
    )


if __name__ == "__main__":
    main()
