#!/usr/bin/env bash
# Idempotent host preparation for one Ubuntu VM. Does nothing to a remote host by itself.
# Refuses to run when the domain or the admin SSH range is missing. Never guesses either value.
set -euo pipefail

if [ "${1:-}" = "--check" ]; then
  : "${SOLOB_DOMAIN:?SOLOB_DOMAIN is required}"
  : "${ADMIN_SSH_CIDR:?ADMIN_SSH_CIDR is required}"
  case "$ADMIN_SSH_CIDR" in
    0.0.0.0/0|::/0) echo "ADMIN_SSH_CIDR must not be the whole internet." >&2; exit 2 ;;
  esac
  echo "bootstrap check ok"
  exit 0
fi

: "${SOLOB_DOMAIN:?SOLOB_DOMAIN is required}"
: "${ADMIN_SSH_CIDR:?ADMIN_SSH_CIDR is required}"
case "$ADMIN_SSH_CIDR" in
  0.0.0.0/0|::/0) echo "ADMIN_SSH_CIDR must not be the whole internet." >&2; exit 2 ;;
esac

if [ "$(id -u)" -ne 0 ]; then
  echo "bootstrap must be run as root on the VM." >&2
  exit 1
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates curl docker.io docker-compose-v2 fail2ban unattended-upgrades ufw openssl awscli

if ! id solob >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash --groups docker solob
fi
usermod -aG docker solob

install -d -m 755 /opt/solob
if [ ! -f /opt/solob/apps/.env ]; then
  echo "Place the env file at /opt/solob/apps/.env (mode 600) before starting compose." >&2
fi

install -d -m 755 /etc/fail2ban/jail.d
cat > /etc/fail2ban/jail.d/solob-sshd.local <<EOF
[sshd]
enabled = true
port = ssh
maxretry = 5
findtime = 10m
bantime = 1h
EOF
systemctl enable --now fail2ban
systemctl reload fail2ban || systemctl restart fail2ban

dpkg-reconfigure -f noninteractive unattended-upgrades || true
systemctl enable --now unattended-upgrades || true

ufw default deny incoming
ufw default allow outgoing
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow from "$ADMIN_SSH_CIDR" to any port 22 proto tcp
ufw --force enable

install -m 644 /opt/solob/deploy/vultr/solob-compose.service /etc/systemd/system/solob-compose.service
systemctl daemon-reload
systemctl enable solob-compose.service
echo "bootstrap ok domain=$SOLOB_DOMAIN ssh=$ADMIN_SSH_CIDR"
