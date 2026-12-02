# cpu_power

Makes power-profiles-daemon the only CPU power manager on the hosts that select
it. On AMD CPUs, applies the P-State energy preference (EPP) and the X3D CCD
mode, and restores them at boot.

## Requirements

- power-profiles-daemon: `cpu_power_ppd_group` (`27_power_profiles`) selected,
  so that the `packages` role installs it first. Any CPU vendor.
- EPP and X3D: an AMD CPU, found by `AuthenticAMD` in the processor facts. EPP
  also needs AMD P-State in active mode.
- Privilege escalation (`become: true`).

## Role Variables

| Variable                                  | Default                                                                        | Description                                                                                           |
| :---------------------------------------- | :----------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------- |
| `cpu_power_amd_pstate_epp`                | `balance_performance`                                                          | `performance`, `balance_performance`, `balance_power` or `power`. `null` disables EPP management.     |
| `cpu_power_amd_x3d_mode`                  | `null`                                                                         | `frequency` or `cache`. `null` leaves the X3D mode unchanged.                                         |
| `cpu_power_amd_tmpfiles_path`             | `/etc/tmpfiles.d/dotfiles-amd-cpu.conf`                                        | Boot-time copy of the applied settings.                                                               |
| `cpu_power_managers`                      | See below.                                                                     | Power managers that own EPP while they are active or enabled.                                         |
| `cpu_power_ppd_group`                     | `27_power_profiles`                                                            | Package group whose selection makes power-profiles-daemon the only CPU power manager.                 |
| `cpu_power_ppd_conflict_action`           | `ask`                                                                          | Another CPU power manager is active or enabled: `ask`, `remove` (stop, disable, uninstall) or `fail`. |
| `cpu_power_sysfs_cpu_root`                | `/sys/devices/system/cpu`                                                      | CPU sysfs directory read before the power-profiles-daemon AMD block.                                  |
| `cpu_power_ppd_boost_einval_last_version` | `'0.30'`                                                                       | Last power-profiles-daemon release that drops its `amd_pstate` driver on a refused boost write.       |
| `cpu_power_ppd_amd_pstate_dropin_path`    | `/etc/systemd/system/power-profiles-daemon.service.d/block-amd-pstate.conf`    | Drop-in that makes power-profiles-daemon skip `amd_pstate`.                                           |
| `cpu_power_ppd_battery_profile`           | `null`                                                                         | Profile set on battery. `null` removes the switch. See [Power source](#power-source).                 |
| `cpu_power_ppd_ac_profile`                | `balanced`                                                                     | Profile set back on external power.                                                                   |
| `cpu_power_ppd_power_source_*_path`       | under `/usr/local/libexec`, `/etc/systemd/system`, `/etc/udev/rules.d`, `/run` | Switch script, unit, udev rule and last-source file.                                                  |
| `cpu_power_ppd_on_battery_path`           | `/usr/local/libexec/dotfiles-power-on-battery`                                 | Battery test, the same file as `~/.bin/power-on-battery.sh`.                                          |

`cpu_power_managers` defaults to `power-profiles-daemon.service`,
`auto-cpufreq.service`, `tlp.service`, `tuned.service`, `tuned-ppd.service`,
`cpupower.service` and `system76-power.service`.

Any other value of the first two variables fails the run before a change.

## power-profiles-daemon

When `packages_selected_groups` holds `cpu_power_ppd_group`, the role requires
`power-profiles-daemon.service` (check mode only reports it missing), then
reads which managers of `cpu_power_managers` are active or enabled. Another
one, such as `auto-cpufreq.service`, is handled by
`cpu_power_ppd_conflict_action`: `ask` prompts `[y/N]`, and yes or `remove`
stops and disables it, then uninstalls the package that owns its unit file
(`pacman -Qqo`). A unit that no package owns is only stopped and disabled.
Declining, or `fail`, ends the run on the "Require a single CPU power manager"
check. Check mode never removes anything: it reports the conflict and goes
on. A package that `packages_desired` or `packages_protected` lists is stopped
and disabled but not uninstalled, since the `packages` role would install it
again. The role then unmasks, enables and starts power-profiles-daemon. It
runs before the AMD tasks, which therefore leave EPP alone from the first run.

On an Intel CPU, power-profiles-daemon sets the `intel_pstate` energy
preference of each profile; `powerprofilesctl set power-saver` is the
battery-saving mode. `make clean` reports an `auto-cpufreq.service` that is
still installed, and removes the enablement links it left dangling; see
[Cleaning up](../../README.md#cleaning-up).

These tasks live in `tasks/power_profiles_daemon.yml`; the
[gaming](../gaming/README.md) role runs them with its own
`gaming_power_manager_conflict_action`.

## Power source

power-profiles-daemon does not change profile when the power source changes;
on battery it only lowers the energy preference of `balanced`. With
`cpu_power_ppd_battery_profile` set (PadsP5560: `power-saver`) and
`27_power_profiles` selected, the role installs:

- `dotfiles-power-profile.service`, a oneshot unit enabled at boot after the
  daemon. It runs `/usr/local/libexec/dotfiles-power-profile`.
- `80-dotfiles-power-profile.rules`, which starts the unit when a mains or USB
  supply of the machine changes.

The switch sets the battery or AC profile only when the power source differs
from the last one it applied, kept in `/run/dotfiles-power-profile.source`. A
profile picked by hand, or by `steam-optimize`, therefore lasts until the next
plug or unplug, and a boot applies the profile of the current source. A failed
`powerprofilesctl` call leaves the file as it was, so the next event retries.

The battery test is `power-on-battery.sh` from the dotfiles role: only an
online mains or USB supply of the machine counts as external power. `null`
disables the unit and removes the files.

## EPP

EPP is applied only when `/sys/devices/system/cpu/amd_pstate/status` reads
`active` and no power manager of `cpu_power_managers` is active or enabled.
This keeps a power manager's profile, including a game's temporary performance
profile.

For each CPU policy under `/sys/devices/system/cpu/cpufreq`, the role selects
the `powersave` governor, then writes the EPP value. With `powersave`, EPP
guides the balance between performance and energy. Both the governor and the
value must be available on the policy. If a step fails, the role restores the
original governor and EPP of that policy, then fails.

On a host with `27_power_profiles` or `21_steam`, power-profiles-daemon is
enabled, so this role leaves EPP to it. The exception is a host where the
daemon skips its `amd_pstate` driver (next section): the daemon then sets no
CPU preference, and this role applies EPP as on a host without a power
manager.

## AMD boost refused by the firmware

power-profiles-daemon 0.30 writes the `boost` control of every cpufreq policy
when it applies a profile. When the firmware sets the AMD `CpbDis` bit, as
some BIOSes do with a fixed CPU ratio or even with their defaults, AMD P-State
marks boost as unsupported and
the kernel refuses that write with `EINVAL`. The daemon then drops its
`amd_pstate` driver: only `balanced` and `power-saver` remain, and neither
changes the CPU. Upstream commit `334eea1b` tolerates the error, in a release
after 0.30.

After starting power-profiles-daemon, the `power_profiles_daemon` tasks probe
the boost controls on an AMD CPU in AMD P-State active mode. The probe writes
each control back with the value it already holds: the kernel changes nothing
and answers `EINVAL` only when boost is not supported, so it also runs in
check mode. With that refusal and a release up to
`cpu_power_ppd_boost_einval_last_version`, the role writes
`cpu_power_ppd_amd_pstate_dropin_path`, which restarts the daemon with
`--block-driver=amd_pstate`. The command comes from the packaged unit's
`ExecStart=`. The drop-in is removed when the probe succeeds, when no policy
has a boost control, or when a newer release is installed. When the run has
no evidence (not AMD, AMD P-State not active, version unknown), the drop-in is
left as it is. Each change restarts power-profiles-daemon.

The role cannot restore the boost itself: only the BIOS clears `CpbDis`.
Check it with the `msr` module: bit 25 of MSR `0xC0010015` must read 0.

## X3D mode

The X3D mode changes only when `cpu_power_amd_x3d_mode` is set and the
`amd_x3d_vcache` driver exposes an `amd_x3d_mode` control under
`/sys/bus/platform/drivers/amd_x3d_vcache`. A running power manager does not
block it. Choose the mode for the host's workloads.

Core Performance Boost and the kernel boot parameters are never changed.

## Boot persistence

The settings applied in this run are written to `cpu_power_amd_tmpfiles_path`,
so `systemd-tmpfiles` restores them at boot in this order: governor, EPP, X3D
mode. The file is removed when the run manages none of these controls, for
example once a power manager is enabled. See the
[CachyOS CPU tuning guide](https://wiki.cachyos.org/fr/configuration/general_system_tweaks/)
for firmware requirements.

The `power_manager_facts` tasks, which list the active or enabled power
managers, are also used by the `gaming` role.

## Tags

`site.yml` tags the role `system` and `cpu_power`. The EPP tasks included for
each policy also carry `cpu_power`. See [Running](../../README.md#running) for
how to pass tags.

## Dependencies

None.

## Example Playbook

```yaml
- hosts: all
  become: true
  roles:
    - role: cpu_power
      when: packages_action | default('install') != 'plan'
      tags: [system, cpu_power]
```

## License

Unlicense

## Author Information

pad
