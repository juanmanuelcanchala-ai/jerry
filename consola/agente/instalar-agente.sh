#!/usr/bin/env bash
# Instala el agente de estado en el VPS (correr como el usuario hermes, en $HOME/jerry-console/agente).
set -euo pipefail
export XDG_RUNTIME_DIR=/run/user/$(id -u)
A=$HOME/jerry-console/agente
mkdir -p ~/.config/systemd/user
cp $A/jerry-estado.service $A/jerry-estado.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now jerry-estado.timer
systemctl --user start jerry-estado.service
systemctl --user is-active jerry-estado.timer
