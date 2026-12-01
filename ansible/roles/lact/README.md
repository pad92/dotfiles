# lact

Enables the LACT daemon and writes the `Auto`, `Adaptive` and
`PreferMaximumPerformance` GPU profiles to `/etc/lact/config.yaml` for the AMD
and NVIDIA GPUs that LACT reports.

## Requirements

- `lactd.service` installed. The `08_amd` and `09_nvidia_modern` package
  groups install `lact`; a host with `09_nvidia_legacy` needs it installed
  some other way. Without the unit, the role changes nothing.
- In check mode, a running LACT daemon, since the role cannot start it there
  and needs it to list the GPUs.
- Privilege escalation (`become: true`).

## Role Variables

| Variable               | Default                 | Description                                                                    |
| :--------------------- | :---------------------- | :----------------------------------------------------------------------------- |
| `lact_config_path`     | `/etc/lact/config.yaml` | LACT daemon configuration. It must be a regular file, or absent.               |
| `lact_profiles`        | See below.              | AMD profiles: a performance level, a power profile mode name and a `fallback`. |
| `lact_sysfs_pci_root`  | `/sys/bus/pci/devices`  | sysfs directory holding each AMD GPU's `pp_power_profile_mode`.                |
| `lact_nvidia_profiles` | See below.              | NVIDIA profiles: each sets `power_mizer_mode` to the profile name.             |

The profile names match LACT's NVIDIA PowerMizer modes. On AMD, `Auto`
selects the `BOOTUP_DEFAULT` power profile mode of amdgpu, `Adaptive` the
`POWER_SAVING` one and `PreferMaximumPerformance` the `3D_FULL_SCREEN` one.
`Auto` names its mode too, because LACT keeps the previous mode when a profile
sets none. The modes need the `manual` performance level, under which the GPU
still picks its clocks since no clock is forced. `3D_FULL_SCREEN` raises the
clocks under a 3D load without holding them at the maximum in menus and loading
screens, unlike the `high` level.

Profiles name the mode. The role reads its index from each AMD GPU's
`pp_power_profile_mode`, because a GPU lists only the modes it supports: the
Steam Deck APU has neither `BOOTUP_DEFAULT` nor `POWER_SAVING`. When a GPU
lacks the mode of any profile, or its file cannot be read, every profile of
that GPU takes its `fallback` settings and the run prints a warning. All of
them switch together because a profile without a mode would inherit the last
mode applied.

The Waybar `power-profile` module deployed by `dotfiles` links the LACT
profiles to the power-profiles-daemon profiles (`power-saver` to `Adaptive`,
`balanced` to `Auto`, `performance` to `PreferMaximumPerformance`). When the
pair does not match, the module adds the `unlinked` class, drawn as a dashed
yellow underline. `steam-optimize` selects `PreferMaximumPerformance` while a
game runs. When the game ends, it applies the LACT profile linked to the power
profile active at that moment. It restores the profile from before the game
instead when that profile is not one of the three, when power-profiles-daemon
is not running, or when the linked profile does not exist, and it keeps a
profile chosen during the game. The defaults set no fan control, so the fan
curves stay as they are.

## Behavior

The role enables and starts `lactd.service`, then reads the GPU identifiers
with `lact cli list` and each driver with `lact cli info`, with a 10-second
timeout on each call. Only GPUs using `amdgpu` or `nvidia` get profiles. When
LACT reports neither, the configuration is left unchanged. Intel GPUs get no
profile entry; settings already saved for them stay in the file.

The `lact_config` filter (`filter_plugins/lact.py`) then merges the defaults
into the existing file:

- The file must be at `version: 7`, or the run fails.
- AMD entries that still hold the earlier defaults (`performance_level: auto`
  for `Auto` and `Adaptive`, `high` for `PreferMaximumPerformance`, with no
  power profile mode) take the new ones, and so do entries holding the fixed
  mode indexes of the previous release (0 for `Auto`, 2 for `Adaptive`, 1 for
  `PreferMaximumPerformance`, with the `manual` level), which are recomputed
  for each GPU. Their fan settings are kept. Any other value is a user choice
  and stays.
- Earlier profile names are renamed: `Balance` to `Auto`, `Silence` to
  `Adaptive`, and `Performance` or `Jeux-perf` to `PreferMaximumPerformance`.
  When the new name already exists, that profile is kept and the old one is
  dropped. A `current_profile` that pointed to an old name follows the rename.
- Defaults fill only the missing GPU entries of each profile. Saved per-GPU
  settings and other keys are kept.
- When the file had no profile and no `current_profile`, `Auto` is selected and
  `auto_switch_profiles` is set to `false`.
- GPU identifier casing is corrected to match LACT's output.

The run fails before writing when a GPU in the file is not detected, when two
entries map to the same GPU, when the selected profile does not exist, or when
`lact_config_path` is a link or a directory. The role creates the directory
with mode `0755` and writes the file with mode `0644`. A changed file is backed
up and notifies the `Restart LACT` handler. The former
`~/.config/lact/config.yaml` is no longer deployed, and the role leaves it
alone.

With LACT 0.7.5 or later and power-profiles-daemon 0.30 or later, LACT
disables the conflicting `amdgpu_dpm` action of power-profiles-daemon
([LACT documentation](https://github.com/ilya-zlobintsev/LACT#power-profiles-daemon-note)).
After a deployment, check `powerprofilesctl list-actions` and
`journalctl -u lactd -b`.

## Tags

`site.yml` tags the role `system` and `lact`. See
[Running](../../README.md#running) for how to pass tags.

## Dependencies

None. In `site.yml` it runs after `packages`.

## Example Playbook

```yaml
- hosts: all
  become: true
  roles:
    - role: lact
      when: packages_action | default('install') != 'plan'
      tags: [system, lact]
```

## License

Unlicense

## Author Information

pad
