#!/usr/bin/env bash
# Ставит или обновляет парсер на сервере. Запускается из upload.ps1 от root.
# Код и config.py заменяются всегда, а сессии и база — только если их ещё нет:
# на сервере они новее, чем на компьютере.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
APP=/opt/nftparser

python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || {
    echo "Нужен Python 3.11 или новее (Ubuntu 24.04)." >&2
    exit 1
}

apt-get update -q
apt-get install -y -q python3-venv

id nftparser >/dev/null 2>&1 || useradd --system --home-dir "$APP" --shell /usr/sbin/nologin nftparser
install -d -m 700 "$APP"
systemctl stop nftparser 2>/dev/null || true

for f in main.py storage.py login_accounts.py requirements.txt config.py; do
    install -m 600 "$SRC/$f" "$APP/$f"
done

shopt -s nullglob
for f in "$SRC"/*.session "$SRC"/*.db "$SRC"/*.json; do
    name="$(basename "$f")"
    if [ -e "$APP/$name" ]; then
        echo "Оставляю версию на сервере: $name"
    else
        install -m 600 "$f" "$APP/$name"
    fi
done

[ -x "$APP/venv/bin/pip" ] || python3 -m venv "$APP/venv"
"$APP/venv/bin/pip" install -q -r "$APP/requirements.txt"
chown -R nftparser:nftparser "$APP"

install -m 644 "$SRC/nftparser.service" /etc/systemd/system/nftparser.service
systemctl daemon-reload
systemctl enable nftparser
systemctl restart nftparser

rm -rf "$SRC"  # во временной папке лежали сессии
sleep 5
systemctl --no-pager --lines=20 status nftparser
