# SOLOB+ on a Vultr VM

This runbook is not a deployment. The owner has not given the VM address or the `.online` domain. Do not fill those in with guesses. Do not change the existing box, Cloudflare tunnel, or DNS from this repository.

## Placeholders

| Name | Value |
|---|---|
| `SOLOB_VM_IP` | not provided |
| `SOLOB_DOMAIN` | not provided (a `.online` name) |
| SSH admin IP | not provided |

## Target, when those values exist

- One Cloud Compute VM in Paris, Ubuntu 24.04, 2 vCPU, 4 GB RAM.
- Docker Compose from `apps/docker-compose.yml`. The gateway listens on `127.0.0.1:8100` only.
- Caddy from `deploy/vultr/Caddyfile` terminates TLS and proxies to that port. Set `SOLOB_DOMAIN` in the Caddy environment.
- systemd unit `deploy/vultr/solob-compose.service` starts Compose after Docker.
- Object Storage holds documents and encrypted backups. The bucket name and keys stay in `/opt/solob/apps/.env` (mode 600), never in git.
- Cloudflare stays in front. This file does not create DNS records or a tunnel.
- Firewall: 443 from Cloudflare, SSH from the admin IP. No other public port.

## Backups

`deploy/vultr/backup.sh` writes a `pg_dump` custom archive and a SHA-256 checksum, and keeps 14 copies. `deploy/vultr/restore-test.sh` restores the newest dump into a throwaway database. `deploy/vultr/scheduler.sh` runs the backup daily and the restore test on Sunday.

## Release

Images are built in CI and pulled on the VM. The VM does not compile Rust. `deploy/vultr/release.sh` and `deploy/vultr/rollback.sh` switch the recorded binary release. Until `SOLOB_VM_IP` is known, those scripts are not pointed at a host.
