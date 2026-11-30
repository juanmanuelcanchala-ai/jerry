#!/usr/bin/env bash
# 22-nov (Juan: «reactiva las máquinas verificando que tengan cupo»): cada 5 min reanuda máquinas suspendidas de la flota
# según el cupo de Claude de claude-reservas (claude - 2 - las que ya corren esperando cuenta). Prioridad: verificando >
# completando > haciendo-r2 > haciendo-r1. Termina cuando no quedan suspendidas. Log: reanudar-con-cupo.log
cd ~/operador/instabox-flota || exit 1
. ~/.config/claude-reservas/env
LOG=reanudar-con-cupo.log
lotes() { ls fuentes/rehacer-21nov/ | grep -E "lote-(req-.*22nov|arm-diego-21nov-verif2|pr-.*21nov-(g|h))" | sed "s/^lote-//;s/.json$//"; }
while true; do
  tabla=$(for l in $(lotes); do ./flota estado "$l" --json 2>/dev/null | jq -r --arg l "$l" '.[] | [$l, .id, .instabox, .fase, ((.cuentas // [])|tostring)] | @tsv'; done)
  susp=$(awk -F'\t' '$3=="suspended" && $4 !~ /^terminada|^fallida/ {p=4; if ($4 ~ /verificando/) p=1; else if ($4 ~ /completando/) p=2; else if ($4 ~ /r2/) p=3; print p"\t"$1"\t"$2}' <<<"$tabla" | sort -n)
  [ -z "$susp" ] && { echo "$(date -u +%FT%TZ) no quedan suspendidas" >> $LOG; break; }
  esperando=$(awk -F'\t' '$3=="running" && $4 ~ /^haciendo|^verificando|^completando/ && ($5=="[]"||$5=="") {n++} END {print n+0}' <<<"$tabla")
  claude=$(curl -s -m 10 -H "authorization: Bearer $CLAUDE_RESERVAS_KEY" "$CLAUDE_RESERVAS_URL/api/caben" | jq -r '.claude // 0')
  libres=$(( claude - 2 - esperando ))
  echo "$(date -u +%FT%TZ) claude=$claude esperando=$esperando libres=$libres suspendidas=$(wc -l <<<"$susp")" >> $LOG
  if [ "$libres" -gt 0 ]; then
    head -n "$libres" <<<"$susp" | while IFS=$'\t' read -r _ l id; do
      ./flota reintentar "$l" "$id" --forzar >> $LOG 2>&1 && echo "$(date -u +%FT%TZ) reanudada $l/$id" >> $LOG
    done
  fi
  sleep 300
done
