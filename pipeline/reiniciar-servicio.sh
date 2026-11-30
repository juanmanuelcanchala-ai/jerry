#!/usr/bin/env bash
# Reinicia un servicio de Jerry 2.0 en hermes sin cortar trabajo (18-nov, modo operador por WhatsApp: lo usan el operador y
# los encargos de Juan; nunca `systemctl restart` a mano).
#
# Uso: ~/pipeline/reiniciar-servicio.sh <unidad>
#   kiro-runner                 se drena (drenar-y-reiniciar.sh en una unidad aparte): las tarjetas terminan su ronda
#   jerry-bandeja-al-instante,  se toma el lock de las pasadas de la bandeja (espera hasta 5 min a que termine la que corre,
#   wacli-jerry                 que puede estar mandando un WhatsApp) y se reinicia con el lock tomado: no arranca otra
#   hermes-gateway              (cron interno: github-watch, pedidos-watch…) igual, con el lock de la bandeja
#   jerry-puente, jerry-console sin espera (no mandan mensajes ni toman trabajo)
# Cualquier otra unidad: no (se explica en la entrega). Jerry 1.0 no vive acá y nunca se reinicia desde hermes.
set -euo pipefail
u="${1:?uso: reiniciar-servicio.sh <unidad>}"
u="${u%.service}"
S="$HOME/pipeline/state"
LOG="$HOME/pipeline/logs/reiniciar-servicio.log"
mkdir -p "$(dirname "$LOG")"
anotar() { echo "$(date -u '+%F %T') ${JERRY_ENCARGO:-operador} $u: $*" >> "$LOG"; }
con_lock_bandeja() {
  # el mismo lock no bloqueante que usa cada pasada (dm_bandeja.py bandeja()): mientras lo tengamos, una pasada nueva se salta
  if ! flock -w 300 "$S/dm-bandeja-pasada.lock" systemctl --user restart "$u.service"; then
    anotar "no se pudo (la pasada de la bandeja siguió más de 5 min, o falló el reinicio)"
    echo "no reinicié $u: una pasada de la bandeja siguió más de 5 min o falló el reinicio" >&2
    exit 1
  fi
}
case "$u" in
  kiro-runner)
    if [ -n "$(systemctl --user list-units 'drenar-*' --state=active --no-legend 2>/dev/null)" ]; then
      echo "kiro-runner ya se está drenando (hay una unidad drenar-* activa): no lanzo otro drenaje"; exit 0
    fi
    unidad="drenar-$(date +%s)"
    systemd-run --user --collect --unit="$unidad" /bin/bash "$HOME/pipeline/drenar-y-reiniciar.sh" >/dev/null
    anotar "drenando en la unidad $unidad"
    echo "kiro-runner: se está drenando (unidad $unidad). Ver: journalctl --user -u $unidad"
    exit 0 ;;
  wacli-jerry)
    # 18-nov (revisión): un encargo que está mandando su entrega (archivos por WhatsApp) no tiene el lock de la bandeja
    if python3 - <<'PY'
import json, sys
from pathlib import Path
for f in (Path.home() / "encargos").glob("*/estado.json"):
    try:
        if json.loads(f.read_text()).get("estado") == "entregando":
            sys.exit(0)
    except Exception:
        pass
sys.exit(1)
PY
    then
      anotar "no: hay un encargo mandando su entrega"
      echo "no reinicio wacli-jerry: hay un encargo mandando su entrega por WhatsApp; prueba en unos minutos" >&2
      exit 1
    fi
    con_lock_bandeja ;;
  jerry-bandeja-al-instante|hermes-gateway)
    con_lock_bandeja ;;
  jerry-puente|jerry-console)
    systemctl --user restart "$u.service" ;;
  *)
    echo "reiniciar-servicio.sh no reinicia $u (solo: kiro-runner, jerry-bandeja-al-instante, wacli-jerry, hermes-gateway," \
         "jerry-puente, jerry-console)" >&2
    exit 2 ;;
esac
sleep 3
if systemctl --user is-active --quiet "$u.service"; then
  anotar "reiniciado, activo"
  echo "$u reiniciado y activo"
else
  anotar "reiniciado pero NO quedó activo"
  echo "$u NO quedó activo: revisa journalctl --user -u $u" >&2
  exit 1
fi
