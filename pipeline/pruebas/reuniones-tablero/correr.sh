#!/usr/bin/env bash
# Pruebas del tablero de requerimientos de las reuniones (18-nov) con el corredor aislado de siempre
# (~/pipeline/pruebas/correr.sh: sin red, con /home y /run/user tapados). Los módulos van como candidatos: los de
# CAND_DIR (por defecto, la carpeta de arriba de esta: el staging) y, si no están ahí, los instalados.
# Sin argumentos corre TODA la suite (bandeja + estas + soporte de encargos-auto). Uso: correr.sh [-- args de pytest]
set -uo pipefail
AQUI="$(cd "$(dirname "$0")" && pwd)"
CAND_DIR="${CAND_DIR:-$(dirname "$AQUI")}"
P="$HOME/pipeline"
declare -A VIVO=(
  [notas_doc.py]="$P/reuniones/notas_doc.py" [reunion.py]="$P/reuniones/reunion.py"
  [correo-jerry.py]="$P/reuniones/correo-jerry.py" [requerimientos.py]="$P/requerimientos.py"
  [encargos-auto.py]="$P/encargos-auto.py" [kiro-runner.py]="$HOME/.hermes/scripts/kiro-runner.py"
  [grupo-ideas.py]="$P/grupo-ideas.py")   # 26-nov: ideas de los grupos de WhatsApp al tablero
cands=()
for f in notas_doc.py reunion.py correo-jerry.py requerimientos.py encargos-auto.py kiro-runner.py grupo-ideas.py; do
  if [ -f "$CAND_DIR/$f" ]; then cands+=("$CAND_DIR/$f"); elif [ -f "${VIVO[$f]}" ]; then cands+=("${VIVO[$f]}");
  else echo "falta $f (ni en $CAND_DIR ni instalado)" >&2; exit 2; fi
done
cands+=("$AQUI"/test_*.py "$P/pruebas/encargos-auto/test_encargos_auto_soporte.py")
exec "$P/pruebas/correr.sh" "${cands[@]}" "$@"
