# otelcol

Installs the OpenTelemetry Collector Contrib as `otelcol.service` and ships
the systemd journal, the files of `/var/log` and the host metrics over
OTLP/HTTP. It uses the configuration of the home.lan servers, so a
workstation shows up in the same dashboards (`host_name`, `system_*` metrics,
`log_stream` streams).

## Requirements

- `otelcol_enabled: true` in the host's `host_vars`. The role is off by
  default.
- The two endpoints and the ingest credentials in `vault_otelcol_auth` (see
  [Credentials](#credentials)). Without them the role reports what is missing
  and changes nothing.
- Network access to GitHub for the first run of a release, to download it.
- Privilege escalation (`become: true`).

## Role Variables

| Variable                          | Default                                       | Description                                                                                      |
| :-------------------------------- | :-------------------------------------------- | :----------------------------------------------------------------------------------------------- |
| `otelcol_enabled`                 | `false`                                       | Install and run the collector. `false` stops and disables `otelcol.service` and keeps its files. |
| `otelcol_version`                 | `0.163.1`                                     | Release of `otelcol-contrib` downloaded from GitHub.                                             |
| `otelcol_archive_checksums`       | sha256 of the `x86_64` and `aarch64` archives | Checksum of the release archive, by `architecture` fact. A version bump updates both.            |
| `otelcol_install_dir`             | `/opt/otelcol-contrib`                        | One subdirectory per release.                                                                    |
| `otelcol_binary_link`             | `/usr/local/bin/otelcol-contrib`              | Link to the binary of `otelcol_version`, run by the unit.                                        |
| `otelcol_config_dir`              | `/etc/otelcol`                                | `config.yaml` and `ingest.auth` (root, group `otelcol_user`, `0640`).                            |
| `otelcol_state_dir`               | `/var/lib/otelcol`                            | Read positions and export queue, kept across restarts.                                           |
| `otelcol_user`                    | `otelcol`                                     | System user of the unit, member of `systemd-journal`.                                            |
| `otelcol_logs_endpoint`           | `''`                                          | OTLP/HTTP endpoint of the logs, an `https` URL. Empty skips the role.                            |
| `otelcol_metrics_endpoint`        | `''`                                          | OTLP/HTTP endpoint of the metrics, an `https` URL. Empty skips the role.                         |
| `otelcol_host_name`               | `'{{ inventory_hostname \| lower }}'`         | `host.name` resource attribute of every record.                                                  |
| `otelcol_auth`                    | `vault_otelcol_auth`, else `''`               | HTTP Basic credentials, `base64(user:password)` without `Basic `. Empty skips the role.          |
| `otelcol_journald_enabled`        | `true`                                        | Ship the journal to the `journald` stream.                                                       |
| `otelcol_file_logs_enabled`       | `true`                                        | Ship `/var/log/**/*.log`: syslog lines to the `syslog` stream, the others to `files`.            |
| `otelcol_docker_logs_enabled`     | `false`                                       | Ship the json-file logs of the containers to `docker`, Traefik's to `traefik`.                   |
| `otelcol_host_metrics_enabled`    | `true`                                        | CPU, memory, disks, filesystems, network, paging and processes, every 30 s.                      |
| `otelcol_process_metrics_enabled` | `true`                                        | CPU time of each process, every 60 s.                                                            |
| `otelcol_systemd_metrics_enabled` | `true`                                        | The `failed` state of each unit, every 60 s.                                                     |
| `otelcol_memory_limit_mib`        | `200`                                         | `memory_limiter` limit and `GOMEMLIMIT`, at least 64. `MemoryMax` is 2.5 times this value.       |

`group_vars/all/otelcol.yml` sets the home.lan endpoints and
`otelcol_host_name` to `<hostname>.home.lan`.

## Credentials

On home.lan, Traefik guards the two ingest paths (`POST /v1/logs` and
`POST /opentelemetry/v1/metrics`) with the HTTP Basic auth of its
`victoria-ingest-auth` middleware, not with Authentik. The PCs use the
`collector` entry that the servers already use, so one password change in
that middleware applies to every collector.

The credentials go in `ansible/group_vars/all/vault_otelcol.yml`, a Vault file
that Git ignores, as `base64(user:password)`:

```sh
ansible-vault create ansible/group_vars/all/vault_otelcol.yml
```

```yaml
vault_otelcol_auth: <base64 of collector:password>
```

The myansible repository keeps the same value in `vault_victoria_ingest_auth`.
The role writes the `Authorization` header value to `ingest.auth`, and
`config.yaml` reads it with `${file:...}`, so the credentials never appear in
the configuration or the task output.

## Behavior

On an enabled host with endpoints and credentials, the role:

1. Checks the settings: a supported architecture with a sha256 checksum,
   `https` endpoints, a DNS name for `otelcol_host_name`.
2. Creates the system user, downloads the release archive once, checks its
   checksum, unpacks `otelcol-contrib` under
   `<install dir>/<version>` and links it to `otelcol_binary_link`. The
   directories of the other releases are removed.
3. Writes `ingest.auth`, then `config.yaml`, which `otelcol-contrib validate`
   checks before it replaces the file.
4. Writes `/etc/systemd/system/otelcol.service`, then enables and starts it.
   A change to the binary, the credentials, the configuration or the unit
   restarts the service.

Each source switch turns its receiver, processors, exporter and pipeline on
or off. The journal starts at the end on the first run; later runs resume from the
position saved in `otelcol_state_dir`. The collector drops its own journal
lines, which would otherwise come back with each failed export.

The unit runs as `otelcol_user` with `CAP_DAC_READ_SEARCH` only, to read the
log files owned by root.

When `otelcol_enabled` is `false`, the role stops and disables
`otelcol.service` if it exists. The binary, the configuration and the state
stay, so turning it on again resumes where it stopped.

In check mode before the first run, the archive is not downloaded, so the
role reports the files it would write. Starting the unit may then fail, and
the role ignores that error.

## Dependencies

None.

## Example Playbook

```yaml
- hosts: all
  become: true
  roles:
    - role: otelcol
      vars:
        otelcol_enabled: true
        otelcol_logs_endpoint: https://logs.example.org
        otelcol_metrics_endpoint: https://metrics.example.org/opentelemetry
        otelcol_docker_logs_enabled: true
```

## License

Unlicense

## Author Information

pad
