#!/usr/bin/python
"""Report whether the kernel accepts the per-policy CPU boost control."""

from __future__ import annotations

import errno
from pathlib import Path

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: dotfiles_cpufreq_boost
short_description: Report whether the cpufreq policies accept their boost control
description:
  - Writes each policy*/boost control back with the value it already holds.
  - The kernel answers EINVAL when the driver does not support boost on the
    policy, for example when the firmware sets the AMD CpbDis bit. Writing the
    current value is otherwise a no-op, so the probe never changes the state
    and also runs in check mode.
  - Reports C(supported) when every policy accepts the write, C(unsupported)
    when at least one answers EINVAL, and C(absent) when no policy has a
    boost control.
options:
  root:
    description: cpufreq directory holding the policy* directories.
    type: path
    default: /sys/devices/system/cpu/cpufreq
author: Dotfiles maintainers
"""


def probe(control: Path) -> bool:
    """Write the current value back; False when the kernel refuses boost."""
    value = control.read_text(encoding="utf-8").strip()
    try:
        with control.open("w", encoding="utf-8") as stream:
            stream.write(value + "\n")
    except OSError as error:
        if error.errno == errno.EINVAL:
            return False
        raise
    return True


def main() -> None:
    module = AnsibleModule(
        argument_spec={
            "root": {"type": "path", "default": "/sys/devices/system/cpu/cpufreq"},
        },
        supports_check_mode=True,
    )
    root = Path(module.params["root"])
    controls = sorted(root.glob("policy*/boost"))
    if not controls:
        module.exit_json(changed=False, status="absent", refused=[])
    refused = []
    for control in controls:
        try:
            if not probe(control):
                refused.append(str(control))
        except OSError as error:
            module.fail_json(msg=f"cannot probe {control}: {error}")
    module.exit_json(
        changed=False,
        status="unsupported" if refused else "supported",
        refused=refused,
    )


if __name__ == "__main__":
    main()
