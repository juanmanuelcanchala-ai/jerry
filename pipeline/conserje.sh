#!/usr/bin/env bash
# Conserje del VPS (16-oct, la carga llegó a 167): mata procesos de tests que quedaron colgados o huérfanos.
# - node (vitest ...) con más de 2 h: ninguna corrida de tests tarda tanto.
# - esbuild huérfanos (su padre ya murió: PPID 1) con más de 1 h: los deja vitest/vite cuando a la corrida la cortan.
# No toca los vite/esbuild vivos del entorno de prueba (preview.sh) ni del QA: esos tienen padre.
# 21-oct (auditoría de Horacio): además
# - fronts de previews ya desarmados (sin state/previews/<slug>.json) con más de 1 h: se mata su grupo (mejora 4).
# - previews vencidos: sin push en sus ramas ni rearmado/pedido en PREVIEW_TTL_H (24 h) -> preview.sh down (mejora 5).
# - una vez por día, limpiar-worktrees.py: worktrees sin tarjeta viva ni PR abierto y sin cambios (mejora 6).
# 23-nov: en cada pasada, poda de los volúmenes anónimos de Docker que ningún contenedor usa (si no hay pruebas corriendo).
# Nunca toca procesos del runner ni de claude/kiro: solo grupos cuyo líder es un vite de ~/Funnelchat/*-worktrees/preview-*.
set -uo pipefail
DRY=${CONSERJE_DRY:-0}   # CONSERJE_DRY=1: solo muestra qué haría (lo nuevo del 21-oct) y sale sin tocar nada
LOG=$HOME/pipeline/logs/conserje.log; [ "$DRY" = 1 ] && LOG=/dev/stdout
ST=$HOME/pipeline/state/previews
hacer() { if [ "$DRY" = 1 ]; then echo "[dry] $*"; else "$@"; fi; }
if [ "$DRY" != 1 ]; then
for p in $(pgrep -u "$USER" -f "^node \(vitest"); do
  e=$(ps -o etimes= -p "$p" | tr -d " "); [ "${e:-0}" -gt 7200 ] && { kill "$p" && echo "$(date -Is) vitest $p ($((e/60)) min)" >> "$LOG"; }
done
# 21-oct: suites de PHP huérfanas. Si a quien la lanzó (suite-regression, el runner) lo cortan o reinician, fctest queda colgado
# del systemd del usuario (subreaper) y sigue horas: una de accounts llevaba 5 h saturando el disco sin que nadie leyera el
# resultado. TERM a fctest: su trap mata el PHP dentro del contenedor.
SYSD=$(pgrep -u "$USER" -x systemd | head -1)
for p in $(pgrep -u "$USER" -f "^bash $HOME/.local/bin/fctest "); do
  e=$(ps -o etimes= -p "$p" | tr -d " "); pp=$(ps -o ppid= -p "$p" | tr -d " ")
  { [ "${pp:-0}" = 1 ] || [ "${pp:-0}" = "${SYSD:-x}" ]; } && [ "${e:-0}" -gt 1800 ] && { kill -TERM "$p" && echo "$(date -Is) fctest huérfano $p ($((e/60)) min)" >> "$LOG"; }
done
for p in $(pgrep -u "$USER" -f "@esbuild\+linux"); do
  e=$(ps -o etimes= -p "$p" | tr -d " "); pp=$(ps -o ppid= -p "$p" | tr -d " ")
  [ "${pp:-0}" = 1 ] && [ "${e:-0}" -gt 3600 ] && { kill "$p" && echo "$(date -Is) esbuild huérfano $p ($((e/3600)) h)" >> "$LOG"; }
done
fi
# Fronts de previews ya desarmados (mejora 4). preview.sh up escribe el .json al final, así que un vite sin .json con más de 1 h no
# es uno que se está armando (el up tarda minutos): es un resto. Se mata el grupo de su líder (npm exec vite, ver preview.sh).
for p in $(pgrep -u "$USER" -f -- "/Funnelchat/[^/ ]+-worktrees/preview-[^/ ]+/front/[^ ]*vite"); do
  cmd=$(tr '\0' ' ' < "/proc/$p/cmdline" 2>/dev/null) || continue
  slug=$(echo "$cmd" | sed -nE 's#.*/Funnelchat/[^/ ]+-worktrees/preview-([^/ ]+)/front/.*#\1#p')
  [ -n "$slug" ] && [ ! -f "$ST/$slug.json" ] || continue
  e=$(ps -o etimes= -p "$p" | tr -d " "); [ "${e:-0}" -gt "${PREVIEW_HUERFANO_S:-3600}" ] || continue
  pg=$(ps -o pgid= -p "$p" | tr -d " ")
  # el líder del grupo tiene que ser el vite de este puerto (npm exec vite …); si no, solo este proceso
  if [ -n "$pg" ] && [ "$pg" != "$$" ] && tr '\0' ' ' < "/proc/$pg/cmdline" 2>/dev/null | grep -qE "^(npm exec |sh -c '?)?[^ ]*vite"; then
    pp=$(ps -o ppid= -p "$pg" | tr -d " ")
    hacer kill -- -"$pg" 2>/dev/null && echo "$(date -Is) preview $slug desarmado: maté el grupo de vite $pg ($((e/3600)) h)" >> "$LOG"
    # el bash intermedio de un preview.sh viejo («preview.sh up <slug> …») queda esperando a su hijo: también se va
    [ -n "$pp" ] && tr '\0' ' ' < "/proc/$pp/cmdline" 2>/dev/null | grep -q "preview\.sh up $slug " && hacer kill "$pp" 2>/dev/null
  else
    hacer kill "$p" 2>/dev/null && echo "$(date -Is) preview $slug desarmado: maté vite $p ($((e/3600)) h)" >> "$LOG"
  fi
done
# Previews vencidos (mejora 5): ni push en sus ramas ni rearmado (pedidos-watch lo rehace con cada push o pedido y reescribe el
# .json) en PREVIEW_TTL_H horas -> se bajan. Quedan en <slug>.vencido para volver a levantarlos a pedido:
#   ~/pipeline/preview.sh up <slug> <dominio> <ramas…>   (o con el próximo push, que pedidos-watch rearma solo)
# <slug>.mantener los deja fuera; state/preview-ttl-off apaga el vencimiento.
TTL=$(( ${PREVIEW_TTL_H:-24} * 3600 )); AHORA=$(date +%s)
if [ ! -f "$HOME/pipeline/state/preview-ttl-off" ]; then
  for j in "$ST"/*.json; do
    [ -f "$j" ] || continue
    slug=$(basename "$j" .json); [ -f "$ST/$slug.mantener" ] && continue
    read -r dom ts ramas < <(python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print(d.get("dominio",""), int(d.get("ts") or 0), " ".join(d.get("ramas") or []))' "$j" 2>/dev/null) || continue
    [ -n "$dom" ] && [ -d "$HOME/Funnelchat/$dom" ] && [ $(( AHORA - ts )) -gt $TTL ] || continue
    # shellcheck disable=SC2086
    [ "$DRY" = 1 ] || timeout 120 git -C "$HOME/Funnelchat/$dom" fetch -q origin $ramas 2>/dev/null
    ult=0; for r in $ramas; do c=$(git -C "$HOME/Funnelchat/$dom" log -1 --format=%ct "origin/$r" 2>/dev/null || echo 0); [ "${c:-0}" -gt "$ult" ] && ult=$c; done
    [ $(( AHORA - ult )) -gt $TTL ] || continue
    # que no se esté rearmando justo ahora (un «preview.sh up <slug>» de menos de 1 h)
    armando=0
    for q in $(pgrep -u "$USER" -f "preview\.sh up $slug "); do e=$(ps -o etimes= -p "$q" | tr -d " "); [ "${e:-0}" -lt 3600 ] && armando=1; done
    [ $armando -eq 0 ] || continue
    hacer cp "$j" "$ST/$slug.vencido"
    hacer "$HOME/pipeline/preview.sh" down "$slug" "$dom" >/dev/null 2>&1
    echo "$(date -Is) preview $slug vencido ($(( (AHORA - ts) / 3600 )) h sin rearmar, último push hace $(( (AHORA - ult) / 3600 )) h): preview.sh down" >> "$LOG"
  done
fi
# Barrido diario de worktrees (mejora 6): limpiar-worktrees.py --dry muestra qué borraría; state/limpieza-off lo apaga
MARCA=$HOME/pipeline/state/conserje-barrido.ts
if [ ! -f "$HOME/pipeline/state/limpieza-off" ] && { [ ! -f "$MARCA" ] || [ $(( AHORA - $(stat -c %Y "$MARCA") )) -gt 82800 ]; }; then
  [ "$DRY" = 1 ] || touch "$MARCA"
  LW=(); [ "$DRY" = 1 ] && LW=(--dry)
  timeout 1800 python3 "${CONSERJE_LIMPIAR:-$HOME/pipeline/limpiar-worktrees.py}" "${LW[@]}" >> "$LOG" 2>&1
  # 6-nov (B87): orden diario (líneas base, .bak, borradores, claude-off vencidos, logs, cachés). state/orden-off lo apaga.
  timeout 3600 python3 "$HOME/pipeline/orden.py" "${LW[@]}" >> "$LOG" 2>&1
fi
# 23-nov: volúmenes anónimos colgados. Los «docker rm -f» (sin -v) de los hooks de pruebas y de las QA de encargos dejaron 1.087
# (48 GB): el PostgreSQL y el Redis efímeros declaran VOLUME, y si el contenedor se saca con rm -f Docker no borra el anónimo
# aunque haya nacido con --rm. En cada pasada se podan los anónimos que ningún contenedor usa: la etiqueta
# com.docker.volume.anonymous deja fuera los volúmenes con nombre que se reusan (fc_mysql_data, acctest_mono_vendor,
# fc-mysql-acctest-data…), y Docker nunca borra uno que use un contenedor, aunque esté parado. No corre mientras hay pruebas
# (hooks de repo-tests, gates, suites de PHP): queda para la próxima pasada. state/limpieza-off la apaga, como al barrido.
pruebas_vivas() {
  pgrep -u "$USER" -f "$HOME/pipeline/(repo-tests/[^ /]+|gates|run-tests|suite-regression|fail-to-pass|affected-tests|fctest-par|acctest-db)\.sh|^bash $HOME/\.local/bin/fctest " >/dev/null \
    || pgrep -f "vendor/pestphp/pest/bin/pest|artisan test|vendor/bin/phpunit" >/dev/null
}
if [ ! -f "$HOME/pipeline/state/limpieza-off" ]; then
  if pruebas_vivas; then
    [ "$DRY" = 1 ] && echo "[dry] poda de volúmenes: hay pruebas corriendo, esta pasada no poda"
  else
    nvol=$(docker volume ls -q -f dangling=true -f label=com.docker.volume.anonymous 2>/dev/null | grep -c .)
    if [ "${nvol:-0}" -gt 0 ]; then
      if [ "$DRY" = 1 ]; then echo "[dry] podaría $nvol volúmenes anónimos colgados"
      else
        lib=$(timeout 900 docker volume prune -f --filter label=com.docker.volume.anonymous 2>&1 | sed -n 's/^Total reclaimed space: //p')
        echo "$(date -Is) volúmenes anónimos colgados podados: $nvol (${lib:-?})" >> "$LOG"
      fi
    fi
  fi
fi
[ "$DRY" = 1 ] && exit 0
# cachés temporales de pnpm que dejan los releases de la librería (release_prod._cache_nueva)
find /tmp -maxdepth 1 -name "pnpm-meta-*" -user "$USER" -mmin +180 -exec rm -rf {} + 2>/dev/null
# Contenedores en bucle de reinicios (16-oct: fc-communities se caía al arrancar por una dependencia vieja): aviso en #infra
for c in $(docker ps --filter status=restarting --format "{{.Names}}"); do
  m="$HOME/pipeline/state/conserje-aviso-$c"; [ -f "$m" ] && [ $(( $(date +%s) - $(stat -c %Y "$m") )) -lt 3600 ] && continue
  touch "$m"; echo "$(date -Is) $c en bucle de reinicios" >> "$LOG"
  python3 - "$c" "$(docker logs --tail 4 "$c" 2>&1 | tr -s " \n" " " | cut -c1-300)" <<'PY'
import json, sys
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd
ch = json.load(open("/home/hermes/pipeline/state/discord-channels.json"))["infra"]
fd.post(ch, f"⚠️ El contenedor `{sys.argv[1]}` está en bucle de reinicios. Último log: {sys.argv[2]}")
PY
done
# 21-oct: /tmp es tmpfs (RAM). Llegó al 98% (16 GB, swap llena) con cachés de Go y clones viejos: con eso no entraba ni un slot
# más. Avisa en #infra (una vez cada 6 h) si pasa del 80% con lo más pesado, para borrarlo a mano: puede ser trabajo vivo.
uso_tmp=$(df --output=pcent /tmp | tail -1 | tr -dc 0-9)
aviso_tmp="$HOME/pipeline/state/aviso-tmp"
if [ "${uso_tmp:-0}" -ge 80 ] && { [ ! -f "$aviso_tmp" ] || [ $(( $(date +%s) - $(stat -c %Y "$aviso_tmp") )) -gt 21600 ]; }; then
  touch "$aviso_tmp"
  pesados=$(du -xsh /tmp/* /tmp/.[!.]* 2>/dev/null | sort -h | tail -5 | tr "\n" " ")
  python3 - "$uso_tmp" "$pesados" <<PY
import json, sys
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd
ch = json.load(open("/home/hermes/pipeline/state/discord-channels.json"))["infra"]
fd.post(ch, f"⚠️ /tmp (en RAM) está al {sys.argv[1]}%. Lo más pesado: {sys.argv[2]}")
PY
fi
# 22-oct: el VPS llegó a carga 211 con la RAM y la swap agotadas: 3 workers de vitest huérfanos (3,5 GB cada uno, padre ya
# muerto, colgados del systemd del usuario) y 9 servidores vite del QA que nadie cerró (hasta 13 h). Huérfano = su padre es el
# systemd del usuario. vitest/esbuild huérfanos con más de 30 min y vite del QA con más de 1 h: TERM.
SDU=$(pgrep -u "$(id -u)" -x systemd | head -1)
if [ -n "$SDU" ]; then
  ps -o pid=,ppid=,etimes=,args= -u "$(id -u)" | while read -r pid ppid et args; do
    [ "$ppid" = "$SDU" ] || continue
    case "$args" in
      *vitest*|*esbuild*) [ "$et" -gt 1800 ] && { kill -TERM "$pid" 2>/dev/null; echo "conserje: vitest/esbuild huérfano $pid (${et}s)"; } ;;
      *vite/bin/vite.js*) case "$args" in *preview-*) ;; *) [ "$et" -gt 3600 ] && { kill -TERM "$pid" 2>/dev/null; echo "conserje: vite del QA huérfano $pid (${et}s)"; } ;; esac ;;
    esac
  done
fi
# 26-oct (lección B22): /tmp (RAM) llegó a 8,5 GB con 3.000 restos de corridas de más de 2 días; con la swap llena, el OOM mató
# workers de vitest («Channel closed» en los gates de conversations), el gateway y el runner. Se borra lo propio que nadie tocó
# en 2 días (si algo de adentro cambió, se deja). Los cachés compartidos quedan.
find /tmp -mindepth 1 -maxdepth 1 -user "$USER" -mmin +2880 ! -name buncache ! -name .pnpm-store ! -name node-compile-cache \
  ! -name golangci-cache ! -name gobin-lint ! -name "temporal-test-server*" ! -name "claude-*" ! -name "tmux-*" ! -name "ssh-*" -print0 2>/dev/null |
  while IFS= read -r -d "" e; do
    [ -d "$e" ] && [ -n "$(find "$e" -mmin -2880 -print -quit 2>/dev/null)" ] && continue
    rm -rf -- "$e"
  done
exit 0
