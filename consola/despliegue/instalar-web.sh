#!/usr/bin/env bash
# Instala o actualiza la consola en hermes. Lee el paquete por stdin (jerry-console.tgz de web/empaquetar.sh).
set -euo pipefail
export XDG_RUNTIME_DIR=/run/user/$(id -u)
B=$HOME/jerry-console
N=$B/web.nueva
rm -rf "$N" && mkdir -p "$N"
tar xzf - -C "$N"
[ -d "$B/web" ] && rm -rf "$B/web.anterior" && mv "$B/web" "$B/web.anterior"
mv "$N" "$B/web"
mkdir -p ~/.config/systemd/user
cp "$B/despliegue/jerry-console.service" ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable jerry-console.service >/dev/null 2>&1
systemctl --user restart jerry-console.service
sleep 3
systemctl --user is-active jerry-console.service
curl -s -o /dev/null -w "http %{http_code}\n" http://127.0.0.1:3900/api/flota
