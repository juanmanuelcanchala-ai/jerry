#!/usr/bin/env bash
# 22-nov (Juan: «dale con toda en levantar las máquinas de instabox»): reanuda TODAS las máquinas suspendidas/paradas con tarea sin terminar.
cd ~/operador/instabox-flota || exit 1
LOG=reanudar-todas.log
for l in $(ls fuentes/rehacer-21nov/ | grep -E "lote-(req-.*22nov|arm-diego-21nov-verif2|pr-.*21nov-(g|h))" | sed "s/^lote-//;s/.json$//"); do
  ./flota estado "$l" --json 2>/dev/null | jq -r --arg l "$l" '.[] | select(.instabox=="suspended" or .instabox=="paused" or .instabox=="stopped") | select(.fase|test("^terminada|^fallida")|not) | "\($l) \(.id)"'
done > suspendidas.txt
echo "$(date -u +%FT%TZ) a reanudar: $(wc -l < suspendidas.txt)" >> $LOG
xargs -P 8 -L 1 sh -c './flota reintentar "$0" "$1" --forzar >/dev/null 2>reint.err.$0.$1 && echo "ok $0/$1" || echo "FALLO $0/$1: $(tail -1 reint.err.$0.$1)"' < suspendidas.txt >> $LOG 2>&1
echo "$(date -u +%FT%TZ) listo" >> $LOG
