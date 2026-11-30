#!/usr/bin/env bash
# Borra las máquinas de Instabox de las tareas terminadas y ya recogidas (21-nov, Juan: «con las que vas terminando vas
# borrando para no dejar espacio basura»). Uso: borrar_terminadas.sh [--seco] [lote ...]   (sin lotes: todos los de lotes/)
cd ~/operador/instabox-flota || exit 1
. "${INSTABOX_ENV:-$HOME/.config/instabox/env}"
export PATH=$HOME/.npm-global/bin:$PATH
seco=0
[ "${1:-}" = "--seco" ] && seco=1 && shift
lotes=("$@")
[ ${#lotes[@]} -eq 0 ] && mapfile -t lotes < <(ls lotes)
maquinas=$(instabox ls --json 2>/dev/null)
n=0
for l in "${lotes[@]}"; do
	[ -f "lotes/$l/lote.json" ] || continue
	for id in $(jq -r '.tareas[].id | tostring' "lotes/$l/lote.json"); do
		r="lotes/$l/$id/recogido"
		# solo si ya se recogió la entrega final de esta tarea (fase terminada en lo recogido)
		[ -f "$r/estado.json" ] && jq -e '.fase | test("^terminada")' "$r/estado.json" >/dev/null 2>&1 || continue
		# y que lo recogido sea de la ÚLTIMA corrida: su «fin» es posterior al último lanzamiento (lanzar.log)
		fin=$(jq -r '.fin // empty' "$r/estado.json" | xargs -r -I{} date -d {} +%s 2>/dev/null)
		lanz=$(stat -c %Y "lotes/$l/$id/lanzar.log" 2>/dev/null || echo 0)
		[ -n "$fin" ] && [ "$fin" -ge "$lanz" ] || continue
		m=$(printf '%s-%s' "$l" "$id" | tr 'A-Z_.' 'a-z--' | tr -cd 'a-z0-9-' | cut -c1-60 | sed 's/-*$//')
		jq -e --arg m "$m" 'any(.[]; .name == $m)' <<<"$maquinas" >/dev/null || continue
		if [ $seco = 1 ]; then echo "borraría $m"; n=$((n + 1)); continue; fi
		st=$(jq -r --arg m "$m" '.[] | select(.name == $m) | .state' <<<"$maquinas")
		[ "$st" = running ] && instabox stop "$m" --no-wait >/dev/null 2>&1
		instabox rm "$m" --yes >/dev/null 2>&1 && { echo "borrada $m"; n=$((n + 1)); } || echo "pendiente $m ($st)"
	done
done
echo "total: $n"
