"""Exercise production modules against temporary files and mocked system boundaries."""

import hashlib
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansible_test_environment import load_module
from git_fixtures import git, repository

ROOT = Path(__file__).resolve().parents[1]


files = load_module(
    "ansible.module_utils.dotfiles_files", "ansible/module_utils/dotfiles_files.py"
)
sys.modules["ansible.module_utils.dotfiles_files"] = files
backup = load_module("backup_module", "ansible/library/dotfiles_backup.py")
sysfs = load_module("sysfs_module", "ansible/library/dotfiles_sysfs.py")
initramfs = load_module("initramfs_module", "ansible/library/dotfiles_initramfs.py")
makepkg = load_module("makepkg_module", "ansible/library/dotfiles_makepkg.py")

tree = load_module("tree_module", "ansible/library/dotfiles_tree.py")

aur = load_module("aur_module", "ansible/library/dotfiles_aur.py")


obsolete = load_module("obsolete_module", "ansible/library/dotfiles_obsolete_files.py")

stale = load_module("stale_module", "ansible/library/dotfiles_stale_files.py")


class Result(Exception):
    def __init__(self, failed=False, **data):
        self.failed = failed
        self.data = data


class Module:
    def __init__(self, params, check=False):
        self.params = params
        self.check_mode = check

    def exit_json(self, **data):
        raise Result(**data)

    def fail_json(self, **data):
        raise Result(failed=True, **data)


class ModuleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def invoke(self, implementation, params, check=False):
        with (
            patch.object(
                implementation, "AnsibleModule", return_value=Module(params, check)
            ),
            self.assertRaises(Result) as caught,
        ):
            implementation.main()
        return caught.exception

    def test_aur_installs_only_missing_without_print_format(self):
        with patch.object(
            Module,
            "run_command",
            create=True,
            side_effect=[
                (0, "existing 1\n", ""),
                (127, "new\n", ""),
                (0, "", ""),
                (0, "existing 1\nnew 2\n", ""),
                (0, "", ""),
            ],
        ) as run:
            result = self.invoke(
                aur, {"name": ["existing", "new"], "executable": "yay"}
            )
        self.assertFalse(result.failed)
        self.assertEqual(result.data["changed_packages"], ["new"])
        self.assertEqual(
            run.call_args_list[1].args[0],
            ["pacman", "-T", "--", "existing", "new"],
        )
        self.assertEqual(
            run.call_args_list[2].args[0],
            ["yay", "-S", "--needed", "--noconfirm", "--", "new"],
        )
        self.assertEqual(run.call_args_list[4].args[0], ["pacman", "-T", "--", "new"])

    def test_aur_gives_the_helper_sudo_the_become_password(self):
        # Under Ansible the helper has no terminal, so its sudo must use askpass.
        seen = {}

        def run_command(command, **kwargs):
            if command[0] != "yay":
                return responses.pop(0)
            askpass = kwargs["environ_update"]["SUDO_ASKPASS"]
            seen["command"] = command
            seen["askpass"] = askpass
            seen["mode"] = os.stat(askpass).st_mode & 0o777
            seen["output"] = subprocess.run(
                [askpass, "[sudo] password:"],
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            return (0, "", "")

        responses = [
            (0, "", ""),
            (127, "new\n", ""),
            (0, "new 1\n", ""),
            (0, "", ""),
        ]
        with patch.object(Module, "run_command", create=True, side_effect=run_command):
            result = self.invoke(
                aur,
                {"name": ["new"], "executable": "yay", "sudo_password": "p a's$"},
            )
        self.assertFalse(result.failed)
        self.assertEqual(
            seen["command"],
            ["yay", "--sudoflags", "-A", "-S", "--needed", "--noconfirm", "--", "new"],
        )
        self.assertEqual(seen["output"], "p a's$\n")
        self.assertEqual(seen["mode"], 0o700)
        self.assertFalse(os.path.exists(seen["askpass"]))
        self.assertFalse(os.path.exists(os.path.dirname(seen["askpass"])))

    def test_aur_reports_partial_installation_on_failure(self):
        with patch.object(
            Module,
            "run_command",
            create=True,
            side_effect=[
                (0, "existing 1\n", ""),
                (127, "new\n", ""),
                (1, "", "failed"),
                (0, "existing 1\ndependency 2\n", ""),
                (127, "new\n", ""),
            ],
        ):
            result = self.invoke(aur, {"name": ["new"], "executable": "paru"})
        self.assertTrue(result.failed)
        self.assertEqual(result.data["changed_packages"], ["dependency"])

    def test_aur_idempotence_and_check_mode(self):
        for names, unsatisfied, check, expected in [
            (["existing"], (0, "", ""), False, False),
            (["new"], (127, "new\n", ""), True, True),
        ]:
            with patch.object(
                Module,
                "run_command",
                create=True,
                side_effect=[(0, "existing 1\n", ""), unsatisfied],
            ) as run:
                result = self.invoke(
                    aur, {"name": names, "executable": "yay"}, check=check
                )
            self.assertFalse(result.failed)
            self.assertEqual(result.data["changed"], expected)
            self.assertEqual(
                [call.args[0][0] for call in run.call_args_list], ["pacman", "pacman"]
            )

    def test_aur_accepts_a_name_satisfied_by_another_package(self):
        # foo-git provides foo: pacman -T reports nothing unsatisfied.
        with patch.object(
            Module,
            "run_command",
            create=True,
            side_effect=[(0, "foo-git 1\n", ""), (0, "", "")],
        ) as run:
            result = self.invoke(aur, {"name": ["foo"], "executable": "yay"})
        self.assertFalse(result.failed)
        self.assertFalse(result.data["changed"])
        self.assertEqual(len(run.call_args_list), 2)

    def test_aur_fails_when_pacman_cannot_check_dependencies(self):
        with patch.object(
            Module,
            "run_command",
            create=True,
            side_effect=[(0, "existing 1\n", ""), (1, "", "database locked")],
        ):
            result = self.invoke(aur, {"name": ["new"], "executable": "yay"})
        self.assertTrue(result.failed)
        self.assertIn("database locked", result.data["msg"])

    def test_aur_rejects_option_like_names_before_running_commands(self):
        with patch.object(Module, "run_command", create=True) as run:
            result = self.invoke(aur, {"name": ["--evil"], "executable": "yay"})
        self.assertTrue(result.failed)
        run.assert_not_called()

    def test_tree_hidden_empty_dangling_and_cyclic_links(self):
        (self.root / ".hidden").write_text("hidden")
        (self.root / "empty").mkdir()
        (self.root / "alias").symlink_to(".hidden")
        (self.root / "cycle").symlink_to(".")
        (self.root / "broken").symlink_to("missing")
        entries = {
            Path(entry["path"]).name: entry for entry in tree.collect(str(self.root))
        }
        self.assertEqual(len(entries), 6)
        self.assertTrue(entries[".hidden"]["isreg"])
        self.assertTrue(entries["empty"]["isdir"])
        self.assertTrue(entries["alias"]["isreg"])
        self.assertTrue(entries["cycle"]["islnk"])
        self.assertEqual(entries["broken"]["lnk_target"], "missing")
        self.assertNotIn("dest", entries[".hidden"])

    def test_tree_dest_maps_each_entry_under_the_destination(self):
        (self.root / "sub").mkdir()
        (self.root / "sub/file").write_text("file")
        entries = {
            os.path.relpath(entry["path"], self.root): entry["dest"]
            for entry in tree.collect(str(self.root), dest="/home/user/./.vim/")
        }
        self.assertEqual(
            entries,
            {
                ".": "/home/user/.vim",
                "sub": "/home/user/.vim/sub",
                "sub/file": "/home/user/.vim/sub/file",
            },
        )

    def test_tree_tracked_copies_git_files_and_refuses_submodules(self):
        parent = self.root / "parent"
        repository(parent)
        source = parent / "home/.vim"
        (source / "config").mkdir(parents=True)
        (source / "config/plugins.vim").write_text("tracked")
        (parent / ".gitignore").write_text("backup/\n")
        git(parent, "add", ".")
        git(parent, "commit", "-m", "tree")
        # What a program writes into the tree, as Vim did into the old clone.
        (source / "backup").mkdir()
        (source / "backup/file~").write_text("ignored")
        (source / "untracked").write_text("untracked")
        (source / "bundle/gruvbox").mkdir(parents=True)
        git(source / "bundle/gruvbox", "init")

        files = tree.collect(str(source), tracked=True, dest="/h/.vim")
        entries = {os.path.relpath(entry["path"], source): entry for entry in files}
        self.assertEqual(set(entries), {".", "config", "config/plugins.vim"})
        self.assertEqual(
            entries["config/plugins.vim"]["checksum"],
            hashlib.sha1(b"tracked").hexdigest(),
        )
        self.assertNotIn("checksum", entries["config"])
        # Without the option, the same tree lists everything on disk.
        everything = {
            os.path.relpath(entry["path"], source)
            for entry in tree.collect(str(source))
        }
        self.assertIn("backup/file~", everything)
        self.assertIn("bundle/gruvbox/.git", everything)

        # A submodule's files would not be copied, so the module refuses it
        # even when it is not checked out.
        plugin = self.root / "plugin"
        repository(plugin)
        (plugin / "plugin.zsh").write_text("plugin")
        git(plugin, "add", ".")
        git(plugin, "commit", "-m", "plugin")
        git(
            parent,
            "-c",
            "protocol.file.allow=always",
            "submodule",
            "add",
            str(plugin),
            "home/.vim/plugins/one",
        )
        git(parent, "submodule", "deinit", "--force", "home/.vim/plugins/one")
        failed = self.invoke(tree, {"path": str(source), "tracked": True, "dest": None})
        self.assertTrue(failed.failed)
        self.assertIn(
            f"Submodule in a copied tree: {source / 'plugins/one'}", failed.data["msg"]
        )
        # Outside a Git repository the module fails instead of copying nothing.
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "file").write_text("file")
        failed = self.invoke(
            tree, {"path": str(outside), "tracked": True, "dest": None}
        )
        self.assertTrue(failed.failed)
        self.assertIn("cannot list Git-tracked files", failed.data["msg"])

    def test_tree_tracked_keeps_the_files_behind_a_tracked_directory_link(self):
        parent = self.root / "linked"
        repository(parent)
        (parent / "shared").mkdir()
        (parent / "shared/lib.zsh").write_text("shared")
        source = parent / "home/zsh"
        source.mkdir(parents=True)
        (source / "lib").symlink_to("../../shared")
        git(parent, "add", ".")
        git(parent, "commit", "-m", "tree")

        files = tree.collect(str(source), tracked=True, dest="/h/zsh")
        entries = {os.path.relpath(entry["path"], source): entry for entry in files}
        # Git tracks only the link, yet the copy follows it to a directory.
        self.assertEqual(set(entries), {".", "lib", "lib/lib.zsh"})
        self.assertTrue(entries["lib"]["isdir"])
        self.assertEqual(entries["lib/lib.zsh"]["dest"], "/h/zsh/lib/lib.zsh")

    def test_obsolete_files_deletes_only_unchanged_regular_files(self):
        def sha1(data):
            return hashlib.sha1(data, usedforsecurity=False).hexdigest()

        shipped, edited = self.root / "shipped", self.root / "edited"
        shipped.write_bytes(b"shipped\n")
        edited.write_bytes(b"edited\n")
        link = self.root / "link"
        link.symlink_to(shipped)
        dangling = self.root / "dangling"
        dangling.symlink_to(self.root / "missing")
        files = {
            str(shipped): sha1(b"shipped\n"),
            str(edited): sha1(b"shipped\n"),
            str(link): sha1(b"shipped\n"),
            str(dangling): sha1(b"shipped\n"),
            str(self.root / "absent"): sha1(b"shipped\n"),
        }
        kept = [
            {"path": str(dangling), "reason": "is not a regular file"},
            {"path": str(edited), "reason": "was changed by hand"},
            {"path": str(link), "reason": "is not a regular file"},
        ]

        result = self.invoke(obsolete, {"files": files}, check=True)
        self.assertTrue(result.data["changed"])
        self.assertEqual(result.data["deleted"], [str(shipped)])
        self.assertEqual(result.data["kept"], kept)
        self.assertTrue(shipped.exists())

        result = self.invoke(obsolete, {"files": files})
        self.assertEqual(result.data["deleted"], [str(shipped)])
        self.assertFalse(shipped.exists())
        self.assertTrue(edited.exists() and link.is_symlink() and dangling.is_symlink())

        result = self.invoke(obsolete, {"files": files})
        self.assertFalse(result.data["changed"])

    def test_stale_files_lists_only_destinations_that_differ(self):
        def sha1(data):
            return hashlib.sha1(data, usedforsecurity=False).hexdigest()

        def entry(path, data=b"shipped\n", mode="0644"):
            return {"dest": str(path), "checksum": sha1(data), "mode": mode}

        same = self.root / "same"
        same.write_bytes(b"shipped\n")
        same.chmod(0o644)
        # Same size and mode, other content: only the checksum tells them apart.
        edited = self.root / "edited"
        edited.write_bytes(b"shippex\n")
        edited.chmod(0o644)
        script = self.root / "script"
        script.write_bytes(b"shipped\n")
        script.chmod(0o644)
        link = self.root / "link"
        link.symlink_to(same)
        directory = self.root / "directory"
        directory.mkdir()
        files = [
            entry(same),
            entry(edited),
            entry(script, mode="0755"),
            entry(link),
            entry(directory),
            entry(self.root / "absent"),
        ]

        for check in (False, True):
            with self.subTest(check=check):
                result = self.invoke(stale, {"files": files}, check=check)
                self.assertFalse(result.failed, result.data)
                self.assertFalse(result.data["changed"])
                self.assertEqual(
                    result.data["stale"],
                    [str(p) for p in (edited, script, link, directory)]
                    + [str(self.root / "absent")],
                )
        # A read changes nothing.
        self.assertEqual(edited.read_bytes(), b"shippex\n")
        self.assertEqual(script.stat().st_mode & 0o777, 0o644)

    def test_stale_files_refuses_incomplete_entries(self):
        for files in (
            [{"dest": "relative", "checksum": "0" * 40, "mode": "0644"}],
            [{"dest": str(self.root / "x"), "mode": "0644"}],
            [{"dest": str(self.root / "x"), "checksum": "0" * 40, "mode": "rw"}],
        ):
            with self.subTest(files=files):
                self.assertTrue(self.invoke(stale, {"files": files}).failed)

    def test_obsolete_files_refuses_relative_paths(self):
        result = self.invoke(obsolete, {"files": {"relative": "0" * 40}})
        self.assertTrue(result.failed)

    def test_backup_preserves_inode_modes_hardlinks_and_broken_links(self):
        src, dest = self.root / "source", self.root / "backup"
        src.mkdir(mode=0o700)
        (src / "data").write_text("original")
        os.link(src / "data", src / "hardlink")
        (src / "broken").symlink_to("missing")
        inode = src.stat().st_ino
        planned = self.invoke(backup, {"src": str(src), "dest": str(dest)}, check=True)
        self.assertFalse(planned.failed)
        self.assertTrue(src.exists())
        result = self.invoke(backup, {"src": str(src), "dest": str(dest)})
        self.assertFalse(result.failed)
        self.assertFalse(src.exists())
        self.assertEqual(dest.stat().st_ino, inode)
        self.assertEqual(dest.stat().st_mode & 0o777, 0o700)
        self.assertEqual(
            (dest / "data").stat().st_ino, (dest / "hardlink").stat().st_ino
        )
        self.assertTrue((dest / "broken").is_symlink())
        self.assertIn(str(dest / "data"), result.data["changed_files"])

    def test_backup_refuses_existing_destination_even_during_rename(self):
        src, dest = self.root / "source", self.root / "backup"
        src.write_text("source")
        dest.write_text("backup")
        with self.assertRaises(FileExistsError):
            files.move_without_replace(str(src), str(dest))
        self.assertEqual(src.read_text(), "source")
        self.assertEqual(dest.read_text(), "backup")

    def test_snapshot_reports_modes_links_and_deletions(self):
        data = self.root / "data"
        data.write_text("content")
        link = self.root / "link"
        link.symlink_to("missing")
        before = files.snapshot([str(self.root)])
        data.chmod(0o600)
        link.unlink()
        after = files.snapshot([str(self.root)])
        changed = files.changed_paths(before, after)
        self.assertIn(str(data), changed)
        self.assertIn(str(link), changed)

    def test_snapshot_propagates_unreadable_tree(self):
        with (
            patch.object(files.os, "scandir", side_effect=PermissionError("denied")),
            self.assertRaises(PermissionError),
        ):
            files.snapshot([str(self.root)])

    def test_real_sysfs_module_check_write_and_idempotence(self):
        control = self.root / "control"
        control.write_text("performance\n")
        real_open = open

        def redirected(path, *args, **kwargs):
            self.assertEqual(path, "/sys/test/control")
            return real_open(control, *args, **kwargs)

        with patch("builtins.open", side_effect=redirected):
            params = {"path": "/sys/test/control", "value": "powersave"}
            planned = self.invoke(sysfs, params, check=True)
            self.assertTrue(planned.data["changed"])
            with real_open(control) as stream:
                self.assertEqual(stream.read(), "performance\n")
            result = self.invoke(sysfs, params)
            self.assertFalse(result.failed)
            self.assertEqual(result.data["changed_files"], ["/sys/test/control"])
            self.assertFalse(self.invoke(sysfs, params).data["changed"])

    def test_sysfs_refuses_non_sysfs_path(self):
        result = self.invoke(sysfs, {"path": str(self.root / "control"), "value": "x"})
        self.assertTrue(result.failed)
        self.assertFalse((self.root / "control").exists())

    def test_sysfs_write_failure_reports_attempted_path(self):
        from io import StringIO

        with patch(
            "builtins.open", side_effect=[StringIO("old"), OSError("write failed")]
        ):
            result = self.invoke(sysfs, {"path": "/sys/test/control", "value": "new"})
        self.assertTrue(result.failed)
        self.assertTrue(result.data["changed"])
        self.assertEqual(result.data["changed_files"], ["/sys/test/control"])

    def test_sysfs_readback_mismatch_fails(self):
        from io import StringIO

        with patch(
            "builtins.open", side_effect=[StringIO("old"), StringIO(), StringIO("old")]
        ):
            result = self.invoke(sysfs, {"path": "/sys/test/control", "value": "new"})
        self.assertTrue(result.failed)
        self.assertIn("read back", result.data["msg"])

    def test_initramfs_reports_custom_output_and_failure(self):
        target = self.root / "image"

        def generate(*args, **kwargs):
            target.write_text("new")
            raise subprocess.CalledProcessError(1, ["generator"])

        with patch.object(files.subprocess, "run", side_effect=generate):
            result = self.invoke(
                initramfs, {"generator": "dracut", "report_roots": [str(self.root)]}
            )
        self.assertTrue(result.failed)
        self.assertIn(str(target), result.data["changed_files"])

    def test_generator_failure_reports_the_command_output(self):
        def fail(*args, **kwargs):
            raise subprocess.CalledProcessError(
                1, args[0], output="building image", stderr="ERROR: hook not found"
            )

        for implementation, params in [
            (initramfs, {"generator": "mkinitcpio", "report_roots": [str(self.root)]}),
            (makepkg, {"path": str(self.root)}),
        ]:
            with (
                self.subTest(module=implementation.__name__),
                patch.object(files.subprocess, "run", side_effect=fail),
            ):
                result = self.invoke(implementation, params)
                self.assertTrue(result.failed)
                self.assertEqual(result.data["stderr"], "ERROR: hook not found")
                self.assertEqual(result.data["stdout"], "building image")

    def test_generator_that_cannot_start_reports_empty_output(self):
        with patch.object(
            files.subprocess, "run", side_effect=FileNotFoundError("mkinitcpio")
        ):
            result = self.invoke(
                initramfs, {"generator": "mkinitcpio", "report_roots": [str(self.root)]}
            )
        self.assertTrue(result.failed)
        self.assertEqual((result.data["stdout"], result.data["stderr"]), ("", ""))

    def test_generators_check_mode_never_execute(self):
        for implementation, params in [
            (initramfs, {"generator": "dracut", "report_roots": [str(self.root)]}),
            (makepkg, {"path": str(self.root)}),
        ]:
            with patch.object(files.subprocess, "run") as run:
                self.assertFalse(self.invoke(implementation, params, check=True).failed)
                run.assert_not_called()

    def test_makepkg_controls_output_locations(self):
        def build(*args, **kwargs):
            for key in ["PKGDEST", "SRCDEST", "SRCPKGDEST", "LOGDEST", "BUILDDIR"]:
                self.assertEqual(kwargs["env"][key], str(self.root))
            (self.root / "yay.pkg.tar.zst").write_text("package")
            return subprocess.CompletedProcess(args[0], 0, stdout="", stderr="")

        with patch.object(files.subprocess, "run", side_effect=build):
            result = self.invoke(makepkg, {"path": str(self.root)})
        self.assertFalse(result.failed)
        self.assertIn(str(self.root / "yay.pkg.tar.zst"), result.data["changed_files"])
