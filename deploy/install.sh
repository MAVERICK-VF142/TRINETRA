#!/usr/bin/env bash
# Installs TRINETRA on Debian 13, Ubuntu 24.04 or newer, or upgrades it. Run as root from an unpacked release:
#   ./deploy/install.sh ADDRESS [--gpu]
# ADDRESS is the name or IP address that people type in their browser. An upgrade does not need it.
set -euo pipefail
export PATH=$PATH:/usr/sbin:/sbin
SOURCE=$(cd "$(dirname "$0")/.." && pwd)
ROOT=/opt/trinetra ETC=/etc/trinetra DATA=/var/lib/trinetra
address="" extra=vision
for arg in "$@"; do
  case $arg in --gpu) extra=vision-gpu ;; -*) echo "Unknown option $arg"; exit 2 ;; *) address=$arg ;; esac
done
say() { echo; echo "== $*"; }

[ "$(id -u)" = 0 ] || { echo "Run this as root, for example with sudo"; exit 1; }
[ -f "$SOURCE/VERSION" ] && [ -f "$SOURCE/web/out/index.html" ] || {
  echo "This is not a release. Make one with scripts/make_release.sh"; exit 1; }
version=$(cat "$SOURCE/VERSION")
[ -n "$address" ] || [ -f $ETC/server.env ] || { echo "Give the address of this machine"; exit 2; }
[[ $address =~ ^[A-Za-z0-9.-]*$ ]] || { echo "Not a name or IPv4 address: $address"; exit 2; }
if [ "$extra" = vision ] && [ -f $ETC/server.env ]; then
  ! grep -q '^GODSEYE_VISION_DEVICE=cuda' $ETC/server.env || extra=vision-gpu
fi

say "Installing packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q >/dev/null
apt-get install -qy --no-install-recommends postgresql nginx-light ffmpeg python3 openssl curl \
  ca-certificates util-linux >/dev/null
python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || { echo "Python 3.11 or newer is needed"; exit 1; }

say "Preparing version $version"
id trinetra >/dev/null 2>&1 || useradd --system --home-dir $DATA --shell /usr/sbin/nologin trinetra
install -d -m 755 $ROOT $ROOT/releases
install -d -m 750 -g trinetra $ETC $ETC/tls
install -d -m 750 -o trinetra -g trinetra $DATA $DATA/recordings $DATA/media-files
install -d -m 755 $DATA/models
new=$ROOT/releases/$version
old=$(readlink -e $ROOT/current 2>/dev/null || true)
if [ "$new" != "$old" ]; then
  rm -rf "$new.part" "$new"
  cp -r "$SOURCE" "$new.part"
  chown -R root:root "$new.part"
  chmod -R u=rwX,go=rX "$new.part"
  python3 "$new.part/scripts/fetch_uv.py" $ROOT/uv
  python3 "$new.part/scripts/fetch_mediamtx.py"
  mv "$new.part" "$new"
  # In its final place, because the programs in it contain their own path.
  (cd "$new/backend" && UV_CACHE_DIR=$ROOT/uv-cache UV_LINK_MODE=copy UV_HTTP_TIMEOUT=300 $ROOT/uv sync -q \
    --compile-bytecode --frozen --no-dev --extra $extra --no-python-downloads --python "$(command -v python3)")
  python3 "$new/scripts/fetch_models.py" $DATA/models
fi

say "Writing settings"
if [ ! -f $ETC/secrets.env ]; then
  # generate-secrets needs no settings of its own.
  (umask 077; "$new/backend/.venv/bin/godseye" generate-secrets >$ETC/secrets.env)
fi
if [ ! -f $ETC/settings.env ]; then
  cat >$ETC/settings.env <<'T'
# Your own settings. After a change: trinetra restart
# The oldest recordings are deleted early when less than this is free.
GODSEYE_RECORDINGS_MIN_FREE_GB=10

# Emails about alerts. GODSEYE_SMTP_SECURITY is starttls, tls (usually port 465) or none.
#GODSEYE_SMTP_HOST=mail.example.com
#GODSEYE_SMTP_PORT=587
#GODSEYE_SMTP_SECURITY=starttls
#GODSEYE_SMTP_USERNAME=
#GODSEYE_SMTP_PASSWORD=
#GODSEYE_MAIL_FROM=trinetra@example.com

# Only if this machine is a gateway: what the centre showed under Sites, Gateway.
#GODSEYE_CENTRAL_URL=https://centre.example.com
#GODSEYE_GATEWAY_KEY=
T
fi
if [ -n "$address" ]; then
  device=cpu; [ $extra = vision ] || device=cuda
  cat >$ETC/server.env <<T
# Written by install.sh. Put your own settings in settings.env.
GODSEYE_DATABASE_URL="postgresql+psycopg:///trinetra?host=/var/run/postgresql"
GODSEYE_PUBLIC_URL=https://$address
GODSEYE_WEBRTC_PUBLIC_URL=https://$address/media/webrtc
GODSEYE_HLS_PUBLIC_URL=https://$address/media/hls
GODSEYE_WEB_DIR=$ROOT/current/web/out
GODSEYE_MODELS_DIR=$DATA/models
GODSEYE_RECORDINGS_DIR=$DATA/recordings
GODSEYE_MEDIA_FILES_DIR=$DATA/media-files
GODSEYE_VISION_DEVICE=$device
T
  cat >$ETC/media.env <<T
# Written by install.sh.
MTX_WEBRTCLOCALUDPADDRESS=:8189
MTX_WEBRTCLOCALTCPADDRESS=:8189
MTX_WEBRTCADDITIONALHOSTS=$address
MTX_WEBRTCALLOWORIGINS=https://$address
MTX_HLSALLOWORIGINS=https://$address
T
fi
chown root:trinetra $ETC/*.env; chmod 640 $ETC/*.env
if [ ! -f $ETC/tls/cert.pem ]; then
  kind=DNS; [[ ! $address =~ ^[0-9.]+$ ]] || kind=IP
  (umask 077; openssl req -x509 -newkey rsa:3072 -nodes -days 825 -subj "/CN=$address" \
    -addext "subjectAltName=$kind:$address" -keyout $ETC/tls/key.pem -out $ETC/tls/cert.pem 2>/dev/null)
  chmod 644 $ETC/tls/cert.pem
fi

say "Preparing the database"
systemctl start postgresql
db() { (cd / && setpriv --reuid postgres --regid postgres --init-groups "$@"); }
[ "$(db psql -Atc "SELECT 1 FROM pg_roles WHERE rolname = 'trinetra'")" = 1 ] || db createuser trinetra
[ "$(db psql -Atc "SELECT 1 FROM pg_database WHERE datname = 'trinetra'")" = 1 ] || db createdb -O trinetra trinetra

saved=""
if [ -n "$old" ] && [ "$new" != "$old" ]; then
  say "Saving the present version, $(basename "$old")"
  saved=/var/backups/trinetra/before-$version.tar
  trinetra backup $saved
  trinetra stop
fi

use() { # makes a release the one that runs
  ln -sfn "$1" $ROOT/current.new && mv -T $ROOT/current.new $ROOT/current
  install -m 755 "$1/deploy/trinetra" /usr/local/sbin/trinetra
  install -m 644 "$1"/deploy/systemd/* /etc/systemd/system/
  install -m 644 "$1/deploy/nginx.conf" /etc/nginx/sites-available/trinetra
  ln -sf ../sites-available/trinetra /etc/nginx/sites-enabled/trinetra
  rm -f /etc/nginx/sites-enabled/default
  systemctl daemon-reload
}

say "Starting"
use "$new"
if ! { trinetra _migrate && trinetra start && nginx -t -q && systemctl reload-or-restart nginx; }; then
  if [ -n "$saved" ]; then
    say "This version does not work here. Going back to $(basename "$old")"
    trinetra stop || true
    use "$old"
    work=$(mktemp -d)
    tar -xf "$saved" -C "$work" database
    trinetra _load "$work/database"
    rm -rf "$work"
    trinetra start
    systemctl reload-or-restart nginx
    echo "Version $(basename "$old") runs again, with everything as it was."
  fi
  exit 1
fi
systemctl enable -q nginx postgresql
systemctl enable -q --now trinetra-backup.timer
# Keep this version and the one before it.
for release in $ROOT/releases/*; do
  [ "$release" = "$new" ] || [ "$release" = "$old" ] || rm -rf "$release"
done

say "TRINETRA $version runs at $(. $ETC/server.env; echo "$GODSEYE_PUBLIC_URL")"
[ -n "$old" ] || echo "Create the first administrator with: trinetra create-admin YOU@EXAMPLE.COM"
