# amdgpu `pp_power_profile_mode` snapshots

Copied unchanged from the LACT test snapshots
(<https://github.com/ilya-zlobintsev/LACT>, MIT licence), commit
`0e88b69dad2557f797052f7268ab04265702607e`, path
`tests/snapshots/amd/<card>/card0/device/pp_power_profile_mode`.

| File            | GPU            | Note                                      |
| --------------- | -------------- | ----------------------------------------- |
| `rx580.txt`     | Polaris        | `NUM MODE_NAME` table layout              |
| `vega56.txt`    | Vega 10        |                                           |
| `rx6900xt.txt`  | Navi 21        | padded with NUL bytes to 4096 bytes       |
| `rx7900xtx.txt` | Navi 31        | adds `WINDOW_3D`                          |
| `vangogh.txt`   | Steam Deck APU | no `BOOTUP_DEFAULT` and no `POWER_SAVING` |
