# fan_control

Sets the fan curves of a motherboard chip driven by `nct6775` (Nuvoton
NCT67xx). The chip runs them itself in Smart Fan IV mode (`pwmN_enable=5`):
no daemon, and the fans keep their curve if the system hangs. Each curve
follows the temperature source the firmware picked, usually the CPU. The chip
cannot read the GPU temperature.

The role:

- lists `fan_control_modules` in `/etc/modules-load.d/fan-control.conf`, so
  the driver loads at boot;
- writes `/etc/udev/rules.d/90-fan-control.rules`, which sets the curve points
  then Smart Fan IV mode each time the chip appears, after the firmware has
  set its own curves;
- enables `/etc/systemd/system/fan-control-resume.service`, which replays the
  chip's `add` event after each resume from sleep, so the rule writes the
  curves again: the firmware puts its own curves back on resume;
- with `fan_control_apply_now`, loads the modules and writes the same values
  to the running chip through `dotfiles_sysfs`, which lists each control it
  changes.

With an empty `fan_control_chips`, the rule and the resume unit are removed,
and the firmware curves come back at the next boot or resume. With an empty `fan_control_modules`, the
modules-load file is removed.

## Requirements

- Privilege escalation (`become: true`).
- A chip of the `nct6775` driver. On some ASUS boards the driver reaches the
  chip through ASUS WMI; `modinfo nct6775` and the kernel log show whether the
  board is supported.

## Role Variables

| Variable                        | Default                                          | Description                                                 |
| :------------------------------ | :----------------------------------------------- | :---------------------------------------------------------- |
| `fan_control_modules`           | `[]`                                             | Kernel modules of the fan controller, loaded at boot.       |
| `fan_control_modules_load_path` | `/etc/modules-load.d/fan-control.conf`           | File that lists the modules.                                |
| `fan_control_chips`             | `[]`                                             | Chips and channels with their curve. See [Curves](#curves). |
| `fan_control_udev_rule_path`    | `/etc/udev/rules.d/90-fan-control.rules`         | udev rule that writes the curves when the chip appears.     |
| `fan_control_resume_unit_path`  | `/etc/systemd/system/fan-control-resume.service` | Unit that writes the curves again after a resume.           |
| `fan_control_hwmon_directory`   | `/sys/class/hwmon`                               | Where the hwmon devices are listed.                         |
| `fan_control_apply_now`         | `true`                                           | Also write the curves to the running chip.                  |

## Curves

Each chip has a `name` (the content of its hwmon `name` file, `nct6798` for
an NCT6798D) and `channels`. A channel has `pwm` (the N of `pwmN`), a `label`
and a `curve`: points of `temp` (degrees Celsius) and `pwm` (duty cycle in
percent). Between two points the chip interpolates.

```yaml
fan_control_modules: [nct6775]
fan_control_chips:
  - name: nct6798
    channels:
      - pwm: 2
        label: CPU_FAN
        curve:
          - { temp: 30, pwm: 20 }
          - { temp: 50, pwm: 25 }
          - { temp: 65, pwm: 45 }
          - { temp: 78, pwm: 80 }
          - { temp: 90, pwm: 100 }
```

The run stops before writing anything when:

- a chip or a channel is listed twice;
- temperatures do not rise or duty cycles fall from one point to the next;
- a temperature is outside 0-125 degrees or a duty cycle outside 0-100 %;
- the last point is not 100 %. The driver forces it to full speed, so any
  other value would not read back as written.

With `fan_control_apply_now`, it also stops when a chip is missing or appears
twice under `fan_control_hwmon_directory`, or when a curve does not have as
many points as its channel (`pwmN_auto_pointM_temp` files). In check mode a
chip whose module is not loaded yet is skipped.

To find the channels, load the module and read `fanN_input` and
`pwmN_enable` in `/sys/class/hwmon/hwmonX`. Then lower one `pwmN` by hand and
watch which fan slows down. Too low a duty cycle can stall a fan, so check
`fanN_input` after a deploy.

## Tags

`site.yml` tags the role `system` and `fan_control`.

## Dependencies

None.

## Example Playbook

```yaml
- hosts: all
  become: true
  roles:
    - role: fan_control
      when: packages_action | default('install') != 'plan'
      tags: [system, fan_control]
```

## License

Unlicense

## Author Information

pad
