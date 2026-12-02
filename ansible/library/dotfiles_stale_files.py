#!/usr/bin/python
"""List the deployed files that differ from their source, in one call."""

from __future__ import annotations

import hashlib
import os
import stat

from ansible.module_utils.basic import AnsibleModule

DOCUMENTATION = r"""
---
module: dotfiles_stale_files
short_description: List the destination files that need a copy
description:
  - Compares each destination with the SHA-1 and mode of its source, as the
    dotfiles_tree module reports them, so that a copy task only loops over
    the files that changed. The copy module costs a round trip per file even
    when nothing changes.
  - A destination is stale when it is missing, is not a regular file (a link
    or a directory), has another mode, has other content, or cannot be read.
    The copy task then reports or fixes it as before.
  - Reads only, so check mode runs it as usual.
options:
  files:
    description: >-
      Destinations to check, each with C(dest) (absolute path), C(checksum)
      (SHA-1 of the source) and C(mode) (octal string of the source mode).
    type: list
    elements: dict
    required: true
author: Dotfiles maintainers
"""

RETURN = r"""
stale:
  description: Destinations that differ from their source, in input order.
  type: list
  elements: str
"""


def sha1(path: str) -> str:
    # A content checksum, not a security control: usedforsecurity=False says
    # so, but the GitLab SAST rule flags every SHA-1 call.
    digest = hashlib.sha1(usedforsecurity=False)  # nosemgrep
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 16), b""):
            digest.update(block)
    return digest.hexdigest()


def is_stale(dest: str, checksum: str, mode: str) -> bool:
    try:
        info = os.lstat(dest)
        if not stat.S_ISREG(info.st_mode):
            return True
        if stat.S_IMODE(info.st_mode) != int(mode, 8):
            return True
        return sha1(dest) != checksum.lower()
    except OSError:
        # Missing or unreadable: the copy task creates it or reports why not.
        return True


def main() -> None:
    module = AnsibleModule(
        argument_spec={"files": {"type": "list", "elements": "dict", "required": True}},
        supports_check_mode=True,
    )
    stale: list[str] = []
    for entry in module.params["files"]:
        dest = str(entry.get("dest", ""))
        checksum = entry.get("checksum")
        mode = entry.get("mode")
        if not os.path.isabs(dest) or not checksum or not mode:
            module.fail_json(
                msg=f"Each file needs an absolute dest, a checksum and a mode: {entry}"
            )
        try:
            int(str(mode), 8)
        except ValueError:
            module.fail_json(msg=f"Not an octal mode for {dest}: {mode}")
        if is_stale(dest, str(checksum), str(mode)):
            stale.append(dest)
    module.exit_json(changed=False, stale=stale)


if __name__ == "__main__":
    main()
