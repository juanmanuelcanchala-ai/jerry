#!/usr/bin/env bash
# Corre UNA tarjeta con el freno puesto: solo esa tarjeta queda autorizada a publicar (KIRO_PERMITIR_TARJETA).
# Uso: correr-una.sh <tarjeta> <log>
echo "$(date -Is) inicio $1 (autorizada solo esta tarjeta; el freno sigue puesto)" >> "$2"
cd ~/.hermes/scripts && KIRO_PERMITIR_TARJETA="$1" python3 kiro-runner.py --once "$1" >> "$2" 2>&1
echo "$(date -Is) fin rc=$? · freno restablecido" >> "$2"
