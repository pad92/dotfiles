# My Dotfiles

[![Pipeline](https://gitlab.com/pad92/dotfiles/badges/main/pipeline.svg)](https://gitlab.com/pad92/dotfiles/-/pipelines)
[![Latest release](https://gitlab.com/pad92/dotfiles/-/badges/release.svg)](https://gitlab.com/pad92/dotfiles/-/releases)

A Hyprland desktop for Arch Linux and CachyOS, with Zsh, Neovim, Alacritty,
tmux, Waybar, and Mako, set up by a single Ansible playbook.

[![Hyprland demo: Neovim and Fastfetch windows open on an empty desktop and move, then a Rofi launcher search, the keybinding list, the clipboard history, a Mako notification, the logout menu, and the Hyprlock screen](./dist/hyprland-demo.webp)](./dist/hyprland.webp)

Neovim and a Fastfetch terminal opening on an empty desktop, the terminal
moving across and back, a Rofi launcher search, the keybinding list, the
clipboard history, a Mako notification, the logout menu, then Hyprlock,
recorded by `make screenshot` from the Hyprland config in this repository.
Click it for the full-size still. The [menus](#menus) have stills of their own.

[Quick start guide](./QUICKSTART.md) · [Changelog](./CHANGELOG.md) ·
[Releases](https://gitlab.com/pad92/dotfiles/-/releases) ·
[Arch installation guide](./dist/arch/install.md) · [Ansible guide](./ansible/README.md)

## Highlights

- Hyprland 0.55+ configured in Lua, with Waybar, Rofi menus sharing one theme,
  Hyprlock, and per-monitor wallpapers.
- Mako notifications in the top-right corner, silenced while `steam-optimize`
  runs a game, except for critical alerts.
- Zsh with Oh My Zsh, Neovim 0.7.2+ with native LSP, Vim, Alacritty, and tmux.
- Standalone Neovim, Vim and Zsh packages, installed with one `curl` or `wget`
  command and no Ansible: see [Editor packages](#editor-packages).
- A Gruvbox Dark palette shared by Hyprland, Waybar, Mako, Hyprlock, tmux,
  Neovim, and Vim.
- One Ansible playbook for packages, system settings, and dotfiles on Arch
  Linux and CachyOS.
- Gaming and GPU tuning: `ananicy-cpp`, `power-profiles-daemon`, AMD CPU
  settings, and LACT profiles for AMD and NVIDIA.
- Motherboard fan curves per host, run by the fan chip itself (`nct6775`).

## Quick start

New to this repository? The [quick start guide](./QUICKSTART.md) goes from
SSH access to the first deploy. The summary below assumes you know Ansible.

```sh
git clone https://gitlab.com/pad92/dotfiles.git ~/.dotfiles
cd ~/.dotfiles
make galaxy                  # only with ansible-core
make check BECOME_PASS=1     # preview
make deploy BECOME_PASS=1
```

Ansible reaches the machine over SSH, even when it is the one you type on, so
it needs an SSH server that accepts your key. `HOST` defaults to the short
hostname (`uname -n` up to the first dot), which must be listed in
`ansible/inventory.yml`; see
[Per-host settings](./ansible/README.md#per-host-settings). Installation is
additive: packages that were already installed stay unmanaged.

## Editor packages

The Neovim, Vim and Zsh configurations are published as standalone archives,
built by the GitLab pipeline. They need neither Ansible nor a clone of this
repository, only `curl` (or `wget`) and `tar`.

Back up your current configuration first: extraction replaces files with the
same names. Without `curl`, use `wget -qO-` in place of `curl -fsSL`. To list
an archive instead of extracting it, replace `tar -xz -C ~` with `tar -tz`.

### Neovim

Installs `~/.config/nvim`.

```sh
curl -fsSL 'https://gitlab.com/pad92/dotfiles/-/jobs/artifacts/main/raw/nvim.tar.gz?job=package_nvim' | tar -xz -C ~
```

### Vim

Installs `~/.vim` and `~/.vimrc`, with the plugins at the pinned commits. The
script refuses to run when either already exists.

```sh
curl -fsSL https://gitlab.com/pad92/dotfiles/-/raw/main/scripts/vim.sh | bash
```

### Zsh

Installs `~/.zshenv`, `~/.zshrc` and `~/.local/share/dotfiles/zsh`, with the
plugins at the pinned commits and a `.zshrc` rendered for any home directory.
`~/.zprofile`, which starts the Hyprland session from a login shell, is left
out.

```sh
curl -fsSL 'https://gitlab.com/pad92/dotfiles/-/jobs/artifacts/main/raw/zsh.tar.gz?job=package_zsh' | tar -xz -C ~
```

## Common tasks

`make help` lists the targets. [Running](./ansible/README.md#running)
describes the variables they take (`HOST`, `TAGS`, `SKIP_TAGS`,
`BECOME_PASS`, `ANSIBLE_ARGS`).

| Goal                                 | Command                                                      |
| :----------------------------------- | :----------------------------------------------------------- |
| Preview a full run                   | `make check`                                                 |
| Print only the package plan          | `make plan`                                                  |
| List the tags, or the tasks they run | `make tags` / `make tasks TAGS=dotfiles`                     |
| Deploy the dotfiles only             | `make deploy TAGS=dotfiles_deploy`                           |
| Preview the dotfiles only            | `make check TAGS=dotfiles`                                   |
| Remove packages this installer added | `make deploy ANSIBLE_ARGS="-e packages_action=reconcile"`    |
| Set up the Steam group               | `make deploy TAGS=packages,gaming BECOME_PASS=1`             |
| Install only OBS and its demo scenes | `make deploy TAGS=obs BECOME_PASS=1`                         |
| Upgrade the whole system on Arch     | `make deploy ANSIBLE_ARGS="-e packages_upgrade_system=true"` |
| Install the pinned collections       | `make galaxy`, or `make galaxy-force` to reinstall them      |
| Remove leftovers, retired packages   | `make clean`, or `make clean DRY_RUN=1` to list them only    |
| Build and open the documentation     | `make pages`                                                 |

`make install` is an alias of `make deploy`, and `make install-obs` of
`make deploy TAGS=obs`. Reconciliation previews the removals and asks for
confirmation.

`make clean` removes backups, broken links, obsolete files and dead `.desktop`
launchers left by deployments and earlier versions. It lists everything first
and asks you to type `REMOVE` before it deletes backups and launchers; see
[Cleaning up](./ansible/README.md#cleaning-up).

<details>
<summary>Package selection and Arch specifics</summary>

Package groups come from OS defaults and, on Arch, detected GPUs. Each
machine can set its own list, `packages_host_groups`, in
`ansible/host_vars/<hostname>.yml`, or you pass
`-e packages_group_selection=...` for one run. Automatic GPU selection
requires every graphics controller to be identified. Package variables load
by OS family, then use the first matching exact-version, major-version, or
distribution override.

On Arch, Ansible configures pacman, enables the standard `multilib` repository,
and runs `pacman -Syu` when it enables that repository. Missing AUR packages
use `yay`, which Ansible can build as the regular user. Set
`packages_aur_action=ask` to confirm AUR work or `skip` to leave it out. Native
makepkg builds disable debug packages and may not run on a different CPU.

</details>

## Ansible tags

Run a subset with `make deploy TAGS=<tag>`, and list the tags with
`make tags`. The `pre_tasks` (facts, hostname and distribution checks, package
group selection) are tagged `always` and run whatever tags you pass.

Each role has a tag named after it, except `print3d`, whose tag is `3dprint`.
The [roles table](./ansible/README.md#roles) says what each role does, and
[Playbooks](./ansible/PLAYBOOKS.md#tags) lists the order, the conditions and
the finer tags. These tags select more than one role or a part of one:

| Tag               | Runs                                                                      |
| :---------------- | :------------------------------------------------------------------------ |
| `system`          | The host roles from `lact` to `gnome_keyring`, and the makepkg tasks.     |
| `dotfiles`        | The `dotfiles`, `audio`, `agent_cli` and `speech` roles, as the SSH user. |
| `dotfiles_deploy` | The configuration and the pinned Vim and Zsh plugins only.                |
| `packages`        | The pacman configuration, then the package installation.                  |
| `obs`             | On its own, the [OBS profile](./ansible/PLAYBOOKS.md#obs-profile).        |

Changed files notify [handlers](./ansible/PLAYBOOKS.md#handlers) that reload
or restart the affected services. Hypridle needs `WAYLAND_DISPLAY` in the user
systemd environment to start.

## Desktop

The Hyprland configuration is written in Lua. See the
[session guide](./dist/arch/install.md#gnome-keyring-pam-setup) for TTY
startup, GNOME Keyring PAM, UWSM, and the systemd session.

| Shortcut                                            | Action                                                          |
| :-------------------------------------------------- | :-------------------------------------------------------------- |
| `SUPER + Return`                                    | Terminal                                                        |
| `SUPER + E / C / W`                                 | File manager / editor / browser                                 |
| `SUPER + D`                                         | Application menu in Rofi; press again to close it               |
| `SUPER + F1`                                        | List the loaded keybindings in Rofi; press again to close it    |
| `SUPER + SHIFT + Return`                            | Password manager (Proton Pass)                                  |
| `SUPER + SHIFT + Q`                                 | Close the window                                                |
| `SUPER + F` / `SUPER + ALT + Space`                 | Fullscreen / floating                                           |
| `ALT + Tab`                                         | Cycle windows and raise the focused one                         |
| `SUPER + Arrows`                                    | Change focus; add `Shift` to move the window                    |
| `SUPER + [` / `SUPER + ]`                           | Focus the window on the left / right                            |
| `SUPER + Left click` / `Right click`                | Drag to move / resize the window                                |
| `SUPER + [0-9]`                                     | Switch workspace; add `Shift` to move the window there          |
| `SUPER + ALT + [0-9]`                               | Send the window to a workspace and stay (keypad too)            |
| `CTRL + SUPER + Left / Right`                       | Previous / next workspace                                       |
| `SUPER + L` / `SUPER + Delete`                      | Lock / logout menu                                              |
| `SUPER + SHIFT + V`                                 | Clipboard history in Rofi, with a preview of the selected image |
| `SUPER + ALT + Right`                               | Change wallpaper                                                |
| `SUPER + N`                                         | Dismiss notifications; `Shift` restores the last                |
| `Print` / `SUPER + P`                               | Screenshot of a region, then edit it in Swappy                  |
| `CTRL + Print` / `SUPER + CTRL + P`                 | Record a window (click) or a region (drag); press again to stop |
| `CTRL + SHIFT + Print` / `SUPER + CTRL + SHIFT + P` | Record the focused screen; press again to stop                  |
| `SUPER + Page Up / Page Down`                       | Zoom in / out around the pointer; `SUPER + Home` resets         |

Volume, media, brightness and screenshot keys also work on the lock screen.
Caps Lock shows its state in an on-screen indicator.

Mako shows up to five notifications in the top-right corner, newest first, and
draws them above fullscreen windows. `steam-optimize` turns on do-not-disturb
during games; critical alerts still appear and stay until dismissed.

`awww.sh` picks wallpapers per monitor from local files or NFS/CIFS mounts.
Copy its sample to `~/.config/awww/awww.conf` to configure sources. Renders are
cached with a 2 GiB default quota, and `awww_random.timer` changes wallpapers
every 30 minutes. ImageMagick is required.

Recordings are H.264 MP4 files at 30 fps, without sound, saved in
`~/Videos/Recordings` (the XDG videos folder). A few seconds of a 1440p screen
take a few hundred kilobytes. Frames are copied continuously, so a still screen
records correctly, and encoding a 1440p screen uses about 1.5 CPU cores while
it runs. The path is copied to the clipboard when the recording stops. While it
runs, Waybar shows a red `REC` label; clicking it stops the recording. A window
is recorded as the area it covered when you picked it: if you move it, it
leaves the frame, and anything drawn over it is recorded too.

Settings are environment variables of the Hyprland session (for example in
`~/.config/uwsm/env-hyprland`), documented at the top of
[`hypr-record.sh`](./ansible/roles/dotfiles/files/home/.bin/hypr-record.sh):
`HYPR_RECORD_AUDIO=1` adds the default audio input, and `HYPR_RECORD_HWENC=1`
with `HYPR_RECORD_VAAPI_DEVICE` encodes on the GPU, falling back to libx264 if
the encoder does not start.

Hyprlock shows the time, date, battery, and current media, with the
clock and date at the top and the password field at the bottom, leaving the
wallpaper sharp and its center clear. A faint Winamp-style spectrum, fed by
`cava`, moves with whatever is playing along the bottom edge. The carousel
option has no spectrum and uses the `awww` sources; see the
[Hyprlock template](./ansible/roles/dotfiles/templates/home/.config/hypr/hyprlock.conf.j2).

### Menus

The application menu, the keybinding list and the clipboard history are Rofi
menus that share one theme (`~/.config/rofi/theme.rasi`). A second press
closes a menu, and opening one closes another. `make screenshot` renders these
stills along with the demo.

| Application menu (`SUPER + D`)                                              | Keybinding list (`SUPER + F1`)                                             |
| :-------------------------------------------------------------------------- | :------------------------------------------------------------------------- |
| [![Application menu](./dist/menu-launcher.webp)](./dist/menu-launcher.webp) | [![Keybinding list](./dist/menu-keybinds.webp)](./dist/menu-keybinds.webp) |

| Clipboard history (`SUPER + SHIFT + V`)                                        | Logout menu (`SUPER + Delete`)                                     |
| :----------------------------------------------------------------------------- | :----------------------------------------------------------------- |
| [![Clipboard history](./dist/menu-clipboard.webp)](./dist/menu-clipboard.webp) | [![Logout menu](./dist/menu-logout.webp)](./dist/menu-logout.webp) |

## Gaming and GPUs

Select the `21_steam` group, then run
`make deploy TAGS=packages,gaming BECOME_PASS=1`. The
group installs `ananicy-cpp` instead of GameMode, and `27_power_profiles`, which
every workstation selects, installs `power-profiles-daemon`. Ansible enables both services and stops if another known CPU power manager is
active or enabled. On CachyOS it also adds the CachyOS Ananicy rules, Proton,
and `cachyos-settings`, which provides `game-performance`. `steam-optimize`
works without `game-performance` and sets shader-cache limits for AMD and
NVIDIA.

The `cpu_power` tag makes power-profiles-daemon the only CPU power manager on
hosts that select `27_power_profiles` (it replaces auto-cpufreq), and sets the
AMD P-State energy preference on supported CPUs without a power manager; see
[cpu_power](./ansible/roles/cpu_power/README.md).

The `lact` tag manages `/etc/lact/config.yaml` with the GPU identifiers
reported by the running LACT daemon. It keeps existing profiles and fan curves,
backs up changes, and restarts `lactd` when needed. It adds `Auto`, `Adaptive`,
and `PreferMaximumPerformance` profiles, named after LACT's PowerMizer modes,
for detected AMD and NVIDIA GPUs. On AMD they select the `BOOTUP_DEFAULT`,
`POWER_SAVING` and `3D_FULL_SCREEN` power profile modes. Intel GPU settings are left unchanged.

The `fan_control` tag sets the motherboard fan curves that a host lists in
`fan_control_chips`. The chip (`nct6775` driver, Nuvoton NCT67xx) runs them
itself, without a daemon. They follow the CPU temperature: the chip cannot
read the GPU's. The driver loads at boot, and a udev rule writes the curves
when the chip appears and again after each resume from sleep. See
[fan_control](./ansible/roles/fan_control/README.md) to find the channels and
write a curve.

See the [gaming setup](./ansible/roles/gaming/README.md) for overrides and
dependencies.

## Customize

Set your Git identity in the untracked `~/.gitconfig.local`; the managed
[`.gitconfig`](./ansible/roles/dotfiles/files/home/.gitconfig) includes it.

| Configuration      | Location                                                                                                                               |
| :----------------- | :------------------------------------------------------------------------------------------------------------------------------------- |
| Shell and login    | [Zsh files](./ansible/roles/dotfiles/files/home/zsh/) and [`.zshrc`](./ansible/roles/dotfiles/templates/home/.zshrc.j2)                |
| Hyprland           | [`.config/hypr/`](./ansible/roles/dotfiles/files/home/.config/hypr/)                                                                   |
| Waybar             | [`.config/waybar/`](./ansible/roles/dotfiles/files/home/.config/waybar/)                                                               |
| Notifications      | [`.config/mako/config`](./ansible/roles/dotfiles/templates/home/.config/mako/config.j2)                                                |
| Terminal and tmux  | [Alacritty](./ansible/roles/dotfiles/files/home/.config/alacritty/) and [`.tmux.conf`](./ansible/roles/dotfiles/files/home/.tmux.conf) |
| Editors            | [Neovim](./ansible/roles/dotfiles/files/home/.config/nvim/) and [Vim](./ansible/roles/dotfiles/files/home/.vimrc)                      |
| Wallpaper settings | [`awww` configuration sample](./ansible/roles/dotfiles/files/home/.config/awww/awww.conf-sample)                                       |

Static files are copied from `ansible/roles/dotfiles/files/` and host-aware
files are rendered from `ansible/roles/dotfiles/templates/`. Managed paths that
conflict are backed up before replacement. Unit symlinks stay links; deployment
stops if a regular file or directory occupies one of their destinations.

## Shell and editors

Zsh uses Oh My Zsh, autosuggestions, syntax highlighting, and the aliases and
functions in [`zsh/`](./ansible/roles/dotfiles/files/home/zsh/), including
`arch_update`, `clean_arch`, `extract`, `mtail`, and GPG helpers. `mtail`
follows log files across rotation; quote globs to include files created later:

```zsh
mtail '*.log' '/var/log/app/*.log'
```

`voice` reads text aloud through speech-dispatcher (Piper voices from the
`speech` role). It takes the text as arguments or on standard input, speaks
French unless `-l en` or `VOICE_LANG` sets another language, and returns once
the text is spoken:

```zsh
make && echo 'c est fini' | voice
voice -l en 'build done'
```

Completion comes from zsh, the packages and the plugins, in that order.
Commands that only ship a bash completion are completed through
`bashcompinit` when their file works without the bash-completion helpers;
otherwise zsh completes file names. The caches live in `~/.zcache`: delete
`~/.zcache/bash-completions` or `~/.zcache/generated/` to rebuild them.

The completion dump is rebuilt when a directory of `fpath` changes, so a new
package is completed at the next shell start. `btop`, `gamescope`, `waybar`,
`hyprctl` and `lact`, which ship no completion, are completed from their
`--help`; add commands to `_dotfiles_generic_help_commands` in `~/.zshrc`
(only commands whose `--help` prints usage and exits). fzf's `**<TAB>`
completion is loaded; its key bindings are not.

Neovim uses Lua, Telescope, Treesitter, Mason, and native LSP. Neovim 0.8+
loads plugins with lazy.nvim; Neovim 0.7.2 uses a compatibility loader with
older plugin releases. Vim loads its plugins as a Vim package from
`~/.vim/pack/dotfiles/start/`, cloned at the commits the role pins.

Zed is installed on Arch with the `10_sre_devops` package group. In Zed,
`CTRL + ALT + V` saves the active file and runs
[`vault-toggle`](./ansible/roles/dotfiles/files/home/.bin/vault-toggle) on it:
a plain file is encrypted with Ansible Vault, an encrypted one is decrypted in
place. The playbook manages `~/.config/zed/tasks.json` and `keymap.json` for
this, so edits made to them in Zed are replaced (with a `.bak` copy) on the
next run. `settings.json` is left alone.

`vault-toggle` takes the password from `ANSIBLE_VAULT_PASSWORD_FILE` or
`ANSIBLE_VAULT_IDENTITY_LIST`, then from the project `ansible.cfg`, then from
the nearest `.vault`, `.vault_pass`, `.vault_pass.txt` or `.vault-password`
above the file, and prompts as a last resort. A password file found that way
is used only if you own it, it is not executable and no one else can write
to it, because ansible-vault runs an executable password file. Decryption is
refused when Git tracks the file or does not ignore it; `vault-toggle --force
FILE` overrides that from a terminal.

## Scripts

The playbook deploys [`~/.bin/`](./ansible/roles/dotfiles/files/home/.bin/) and
Zsh adds it to `PATH`.

| Script                                                                                                                           | Purpose                                          |
| :------------------------------------------------------------------------------------------------------------------------------- | :----------------------------------------------- |
| [`steam-optimize`](./ansible/roles/dotfiles/files/home/.bin/steam-optimize)                                                      | Configure per-game Vulkan and Gamescope options. |
| [`backup.sh`](./ansible/roles/dotfiles/files/home/.bin/backup.sh)                                                                | Back up files with rsync over SSH.               |
| [`awww.sh`](./ansible/roles/dotfiles/files/home/.bin/awww.sh)                                                                    | Select and render wallpapers.                    |
| [`razer_dpi.py`](./ansible/roles/dotfiles/files/home/.bin/razer_dpi.py)                                                          | Configure Razer mouse DPI.                       |
| [`hypr-screenshot.sh`](./ansible/roles/dotfiles/files/home/.bin/hypr-screenshot.sh)                                              | Record the desktop still and animated demo.      |
| [`hypr-record.sh`](./ansible/roles/dotfiles/files/home/.bin/hypr-record.sh)                                                      | Record a screen or a window as a light MP4.      |
| [`hypr-keybinds.sh`](./ansible/roles/dotfiles/files/home/.bin/hypr-keybinds.sh)                                                  | List the loaded keybindings (`SUPER + F1`).      |
| [`rofi-toggle.sh`](./ansible/roles/dotfiles/files/home/.bin/rofi-toggle.sh)                                                      | Open a rofi menu, or close it on a second press. |
| [`comcut`](./ansible/roles/dotfiles/files/home/.bin/comcut), [`comskip.sh`](./ansible/roles/dotfiles/files/home/.bin/comskip.sh) | Detect and remove commercial breaks.             |
| [`diff-cmd`](./ansible/roles/dotfiles/files/home/.bin/diff-cmd)                                                                  | Compare command output for two arguments.        |
| [`vscodium_ext.sh`](./ansible/roles/dotfiles/files/home/.bin/vscodium_ext.sh)                                                    | Install VSCodium extensions.                     |
| [`vault-toggle`](./ansible/roles/dotfiles/files/home/.bin/vault-toggle)                                                          | Encrypt or decrypt a file with Ansible Vault.    |

`backup.sh` copies `$HOME` and `/etc` to the NAS with rsync over SSH and saves
the installed-package list in `dist/<distribution>/`. Options, thresholds and
exit status are documented at the top of the script.

`/etc` is read as root: the script asks the sudo password once, before any
transfer. Root-only files such as `shadow` or VPN configs are then stored in
clear on the NAS, so keep that share private. Their owners and modes are kept
in xattrs (`--fake-super`); restore with
`sudo rsync -a --xattrs -M--fake-super <user>@<nas>:/volume1/NetBackup/<host>/etc/ /etc/`. The `backup`
alias runs the script with `--force-delete`.

- `-v`, `--verbose` lists each transferred file.
- `--clean-packages` cleans the package cache (Arch) or removes unneeded
  packages (Debian) after a successful backup.
- `--max-deletions=N` and `--force-delete` bound or lift the deletion limit
  (rsync `--max-delete`).

## Development

| Command             | What it does                                                                |
| :------------------ | :-------------------------------------------------------------------------- |
| `make verify`       | Run `make lint`, then `make test`.                                          |
| `make test`         | Run the Python and shell test suites. Set `JOBS=N` to limit parallelism.    |
| `make coverage`     | Run the Python tests under coverage.py and enforce the `.coveragerc` floor. |
| `make lint-ansible` | Run ansible-lint, yamllint, and the playbook syntax check.                  |
| `make screenshot`   | Render the desktop showcase at the top of this page (`RES`, `SETTLE`, ...). |

The pre-push hook runs `make coverage` and the shell tests, as the CI does, so
a push that lowers the coverage below the `.coveragerc` floor is refused
locally. Commits stay fast: the suite takes minutes. It needs coverage.py
(`python-coverage`, installed with the `10_sre_devops` packages). A clone set
up before this hook moved needs `pre-commit install` again to install the
pre-push hook.

GitLab, GitHub, and Forgejo share the scripts in [`scripts/ci/`](./scripts/ci/);
see the [GitHub workflows](./.github/workflows/README.md) and
[GitLab CI](./.gitlab/README.md) documentation. Pushing a `v*` tag publishes a
release with the matching [changelog](./CHANGELOG.md) section. The repository
is mirrored on [GitLab](https://gitlab.com/pad92/dotfiles),
[GitHub](https://github.com/pad92/dotfiles), and
[Codeberg](https://codeberg.org/pad7/.dotfiles).

_Maintained by [pad](https://gitlab.com/pad92) since 2015._
