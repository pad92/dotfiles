# dns

Makes systemd-resolved the only DNS resolver, for the host and for Docker
containers.

## Requirements

- `systemd-resolved.service` and a running `NetworkManager.service`.
  When one is missing, the role names it and changes nothing.
- Privilege escalation (`become: true`).

## Role Variables

| Variable                        | Default                                             | Description                                                                    |
| :------------------------------ | :-------------------------------------------------- | :----------------------------------------------------------------------------- |
| `dns_manage`                    | `true`                                              | `false` leaves the resolver setup alone on every run, full runs included.      |
| `dns_llmnr`                     | `'no'`                                              | resolved `LLMNR=`. Keep it quoted, since YAML reads a bare `no` as a boolean.  |
| `dns_multicast_dns`             | `resolve`                                           | resolved `MulticastDNS=`.                                                      |
| `dns_fallback_servers`          | `[]`                                                | resolved `FallbackDNS=`. Empty disables the compiled-in public resolvers.      |
| `dns_resolved_dropin`           | `/etc/systemd/resolved.conf.d/60-dotfiles-dns.conf` | resolved drop-in.                                                              |
| `dns_networkmanager_conf`       | `/etc/NetworkManager/conf.d/60-dotfiles-dns.conf`   | NetworkManager drop-in that hands each link's servers to resolved.             |
| `dns_docker_bridge_ip`          | `10.184.1.1/28`                                     | `docker0` address, used as Docker's `bip` and `dns`.                           |
| `dns_docker_daemon_config_path` | `/etc/docker/daemon.json`                           | Docker daemon configuration.                                                   |
| `dns_backup_dir`                | `/var/lib/dotfiles/dns-backup`                      | Where a replaced regular `resolv.conf` is copied first.                        |
| `dns_resolv_conf`               | `/etc/resolv.conf`                                  | Linked to the resolved stub.                                                   |
| `dns_resolved_stub`             | `/run/systemd/resolve/stub-resolv.conf`             | Stub file.                                                                     |
| `dns_force_resolv_conf_link`    | `false`                                             | Also replace a `resolv.conf` written by another program, such as a VPN client. |

The role also reads `packages_selected_groups` for `12_containers_docker`.

## Policy

- `LLMNR=no`: a single-label name that DNS cannot resolve is never sent to the
  local network, where any host could answer it.
- `MulticastDNS=resolve`: `.local` names still resolve, but the host does not
  announce its name.
- An empty `FallbackDNS=`: when no link has DNS servers, lookups fail instead
  of going in clear text to the compiled-in public resolvers.

The role refuses other values of `dns_llmnr` and `dns_multicast_dns` than the
ones resolved accepts.

## Docker

With `12_containers_docker`, resolved also listens on `dns_docker_bridge_ip`.
The role sets that address as `bip` and as the only `dns` entry in
`daemon.json`, and keeps the other keys. Containers then get the host's view of
DNS, VPN split DNS included. The listener binds even while `docker0` is absent.

Docker reads the file at startup, so restart `docker.service` yourself when no
container needs to stay up. Without an earlier `bip`, Docker used
`172.17.0.1/16`. Containers on the default bridge then get new addresses, and
the new network must not overlap a LAN or VPN route.

A `/28` leaves 13 addresses for containers on the default bridge.
User-defined networks take their subnets from `default-address-pools`. A
`fixed-cidr` inside the bridge network is kept. One outside it stops the play,
since Docker would refuse to start. An empty `daemon.json` is read as `{}`.

Before any change, the role lists the port 53 listeners with `ss`. If a
program other than resolved holds port 53 on the bridge address or on all
addresses, the play stops and names it. libvirt's dnsmasq listens on its own
bridge addresses and does not conflict.

After the `resolv.conf` switch, the play fails if resolved does not hold port
53 on the bridge address over both UDP and TCP, because resolved only logs a
listener it cannot bind. Check mode skips this test, since it does not restart
resolved.

Removing `12_containers_docker` later drops the listener but leaves `bip` and
`dns` in `daemon.json`. Remove the `dns` entry yourself if Docker stays
installed. The [docker role](../docker/README.md) manages the group
membership.

## resolv.conf

The role enables and starts resolved, then links `dns_resolv_conf` to the stub.
A link that already resolves to the stub is left alone. A link to another
file, `/run/systemd/resolve/resolv.conf` included, is replaced: that file sends
programs straight to the upstream servers and skips the resolved policy.

A regular file is replaced only when it has an openresolv, NetworkManager or
systemd-resolved header, or when all its name servers are loopback addresses
(a former local relay, or a stale copy of the stub). Any other file is left
alone, and the play prints its first comment line. That is typically a VPN
client that rewrote the file while connected. Run the role again after disconnecting,
or set `dns_force_resolv_conf_link: true`.

If the stub is missing once resolved has started, the play fails before the
link. It then runs `resolvectl query localhost`, which needs no network, and
also fails before the link if resolved does not answer: `resolv.conf` is left
as it was. The Docker settings are written last.

### Order

resolved starts first and is restarted, since it binds extra listeners and
drops the fallbacks only at startup. NetworkManager is reloaded, and
`resolv.conf` switches last.

Check mode changes nothing and creates no backup.

## Backups

A regular `resolv.conf` is first copied under its full path to
`dns_backup_dir`, for example `/var/lib/dotfiles/dns-backup/etc/resolv.conf`.
The directory is readable by root only and the copies have mode `0600`, so
restore them with an explicit mode rather than `cp -a`. A later backup of the
same path keeps the earlier copy as `<file>.<pid>.<date>@<time>~`. Sort the
copies by that suffix, since their file times are those of the originals.
`daemon.json` gets a timestamped copy next to it instead.

## Tags

`system` and `dns` run the role. See [Running](../../README.md#running) for
the commands.

## Dependencies

None. In `site.yml` the role runs after `hardening` and before `vpn`.

## Example Playbook

```yaml
- name: Configure the Linux workstations
  hosts: all
  become: true
  roles:
    - role: dns
      when: packages_action | default('install') != 'plan'
      tags: [system, dns]
```

## License

Unlicense

## Author Information

pad
