"""Filters of the cpu_power role for the power-profiles-daemon AMD block."""

from __future__ import annotations

import re
from typing import Any

from ansible.errors import AnsibleFilterError

# Leading numeric release of a pacman version: optional epoch, then 0.30 in
# 0.30-1 or 1:0.30-1. What follows (pkgrel, .r12.gabc snapshot) is ignored.
PACKAGE_RELEASE = re.compile(r"^(?:\d+:)?(\d+(?:\.\d+)*)")
EXEC_START = re.compile(r"^ExecStart=(.*)$", re.MULTILINE)


def _release(version: Any) -> tuple[int, ...] | None:
    match = PACKAGE_RELEASE.match(str(version or "").strip())
    if match is None:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def ppd_amd_pstate_block(
    boost_status: Any, ppd_version: Any, last_affected_version: Any
) -> str:
    """Decide the state of the drop-in that blocks ppd's amd_pstate driver.

    power-profiles-daemon up to last_affected_version drops its amd_pstate
    driver when a policy refuses the boost write (EINVAL). Returns
    ``present`` when that release meets a refused boost, ``absent`` on
    positive evidence that the block is useless (boost accepted or missing,
    or a newer release), and ``unchanged`` when the evidence is missing.
    """
    installed = _release(ppd_version)
    affected = _release(last_affected_version)
    if affected is None:
        raise AnsibleFilterError(
            f"last affected power-profiles-daemon version {last_affected_version!r}"
            " is not a release number"
        )
    if installed is None:
        return "unchanged"
    if installed > affected:
        return "absent"
    if boost_status == "unsupported":
        return "present"
    if boost_status in ("supported", "absent"):
        return "absent"
    return "unchanged"


def systemd_exec_start(unit: Any) -> str:
    """Return the command of a unit file's single ExecStart= line."""
    commands = [value.strip() for value in EXEC_START.findall(str(unit or ""))]
    commands = [command for command in commands if command]
    if len(commands) != 1:
        raise AnsibleFilterError(
            f"expected one ExecStart= command in the unit, found {len(commands)}"
        )
    return commands[0]


class FilterModule:
    def filters(self) -> dict[str, Any]:
        return {
            "ppd_amd_pstate_block": ppd_amd_pstate_block,
            "systemd_exec_start": systemd_exec_start,
        }
