# hardening

Applies the desktop sysctl policy and the SSH client defaults. It never
configures the SSH server.

## Requirements

- Privilege escalation (`become: true`).

## Role Variables

| Variable                 | Default | Description                                                                                                    |
| :----------------------- | :------ | :------------------------------------------------------------------------------------------------------------- |
| `hardening_ipv6_enabled` | `true`  | `false` disables IPv6 on every interface, existing and future. The role refuses a value that is not a boolean. |

The kernel template also reads the package groups: those of the run
(`packages_group_selection`, else `packages_selected_groups`) together with
`packages_host_groups`. `12_containers_docker` or `13_containers_podman`
enables IPv4 forwarding, and `21_steam` adds the Steam settings below. A
one-run `packages_group_selection` adds its settings and never removes those
of the host groups, so a run without the Docker group keeps the forwarding
that a running Docker needs.

## SSH client

The `ssh_client_hardening` tag makes the system SSH client hash the host names
it adds to `known_hosts`. Existing entries are not converted.

## Kernel settings

The `kernel_hardening` tag manages `/etc/sysctl.d/60-hardening.conf` and
`/etc/sysctl.d/70-bpf.conf`. Their prefixes place the local policy after the
package defaults in `/usr/lib/sysctl.d/`, as systemd recommends.

The policy keeps the filesystem protections, ASLR, the ptrace and
kernel-address restrictions, and the inotify limits. It uses loose
reverse-path filtering for asymmetric VPN routes and disables shared-media
redirects. IPv4 forwarding is enabled only with a container group, and
disabled otherwise. IPv6 stays enabled so LAN and VPN interfaces can configure
it; `hardening_ipv6_enabled: false` sets the `all` and `default` sysctls.

- `vm.mmap_rnd_bits` stays at `32` only when that value is already active,
  since some kernels reject it.
- The user-namespace setting is written only when the kernel exposes it.
- `net.core.bpf_jit_harden` is `2` when available. Unprivileged BPF is
  persisted as the reversible `2` in `70-bpf.conf`, and applied at once when
  its active value is `0`. A kernel already locked at `1` keeps it until
  reboot.

### Steam

With `21_steam`, `60-hardening.conf` gets `vm.max_map_count = 2147483642`,
the value Proton documents for games that need more mappings. It also sets
`vm.dirty_ratio = 10` and `vm.dirty_background_ratio = 5`, so writeback starts
earlier and a large shader cache or game download stalls the desktop less. A
later file that sets `vm.dirty_bytes` or `vm.dirty_background_bytes` takes
precedence, because the kernel keeps only the last of each pair.

Swappiness, scheduler behavior, network backlog, file-handle limits and
compatibility-mode mmap randomization stay at the kernel or distribution
defaults.

## Tags

- `system` and `hardening` run the whole role.
- `ssh_client_hardening` runs the SSH client tasks.
- `kernel_hardening` runs the sysctl tasks.

## Dependencies

None. In `site.yml` the role runs after `docker` and before `dns`.

## Example Playbook

```yaml
- name: Configure the Linux workstations
  hosts: all
  become: true
  roles:
    - role: hardening
      when: packages_action | default('install') != 'plan'
      tags: [system, hardening]
```

## License

Unlicense

## Author Information

pad
