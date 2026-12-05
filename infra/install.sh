#!/bin/bash
# Install or update lutron-mqtt on this host. Safe to run again.
#     sudo ./infra/install.sh           # or run as a normal user with sudo rights
#
# What it does:
#   - a 'lutron-mqtt' system user (nologin, no special rights)
#   - a Python venv in /opt/lutron-mqtt/venv, code copied to /opt/lutron-mqtt/app
#   - /etc/lutron-mqtt.yaml (from config.example.yaml the first time; holds secrets, 640)
#   - the systemd service, enabled and (re)started
set -euo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
APP=/opt/lutron-mqtt/app
VENV=/opt/lutron-mqtt/venv
CONF=/etc/lutron-mqtt.yaml
SVC_USER=lutron-mqtt
ME="${SUDO_USER:-$(id -un)}"
MY_GROUP="$(id -gn "$ME")"
as_me() { if [ "$(id -u)" = 0 ] && [ "$ME" != root ]; then sudo -u "$ME" "$@"; else "$@"; fi; }

echo "== user"
id "$SVC_USER" >/dev/null 2>&1 || \
  sudo useradd --system --user-group --home-dir /var/lib/lutron-mqtt --shell /usr/sbin/nologin "$SVC_USER"

echo "== folders"
sudo install -d -m 755 -o "$ME" -g "$MY_GROUP" /opt/lutron-mqtt

echo "== python venv"
[ -x "$VENV/bin/python" ] || as_me python3 -m venv "$VENV"
as_me "$VENV/bin/pip" install -q --upgrade pip >/dev/null
as_me "$VENV/bin/pip" install -q -r "$REPO/requirements.txt"

echo "== code -> $APP"
sudo rsync -a --delete --exclude .git --exclude __pycache__ --exclude .pytest_cache \
  --exclude tests --exclude '.venv' "$REPO/" "$APP/"
sudo chown -R root:root "$APP"
sudo chmod -R a+rX "$APP"

echo "== config"
if ! sudo test -f "$CONF"; then
  sudo install -m 640 -o root -g "$SVC_USER" "$REPO/config.example.yaml" "$CONF"
  echo "   created $CONF from the example — edit it (repeater, broker, devices) before it will work:"
  echo "     sudo nano $CONF"
fi
sudo chown root:"$SVC_USER" "$CONF"
sudo chmod 640 "$CONF"

echo "== service"
sudo install -m 644 "$REPO/systemd/lutron-mqtt.service" /etc/systemd/system/lutron-mqtt.service
sudo systemctl daemon-reload
sudo systemctl enable -q lutron-mqtt
sudo systemctl restart lutron-mqtt || true
sleep 3
printf '   lutron-mqtt %s\n' "$(systemctl is-active lutron-mqtt)"
systemctl is-active --quiet lutron-mqtt || sudo journalctl -u lutron-mqtt -n 20 --no-pager || true
echo "Done."
