#!/usr/bin/env bash
# Guardián del VPS (cada 2 min, timer fischer-guardian). Juan, 16-oct: "extremo cuidado con que se caiga".
# Solo actúa en emergencia (load de 1 min > 14 o < 1000 MB disponibles): corta el proceso de tests MÁS NUEVO (vitest o pest dentro de
# un contenedor). El pipeline lo toma como falla del entorno (Killed) y reintenta la tarea; nada se pierde. Avisa en #infra.
set -uo pipefail
LOG=$HOME/pipeline/logs/guardian.log
python3 "$HOME/pipeline/creditos.py" >> "$HOME/pipeline/logs/creditos.log" 2>&1   # créditos de CPU de Hostinger -> state/cpu-ahorro
carga=$(cut -d. -f1 /proc/loadavg)
disp=$(( $(grep MemAvailable /proc/meminfo | awk '{print $2}') / 1024 ))
# 26-oct (B22): los workers de vitest huérfanos (su padre murió y quedan colgados del systemd del usuario) no le sirven a nadie y
# llegan a 3,5 GB cada uno. El conserje los mataba a los 30 min y pasa cada 30: con la RAM justa se llegó al OOM (21:50). Acá se
# terminan a los 5 min, en cada pasada del guardián, antes de mirar si hay emergencia.
SDU=$(pgrep -u "$(id -u)" -x systemd | head -1)
if [ -n "$SDU" ]; then
  ps -o pid=,ppid=,etimes=,args= -u "$(id -u)" | while read -r pid ppid et args; do
    [ "$ppid" = "$SDU" ] || continue
    case "$args" in *vitest*|*esbuild*) [ "$et" -gt 300 ] && { kill -TERM "$pid" 2>/dev/null; echo "$(date -Is) huérfano $pid (${et}s): ${args:0:60}" >> "$LOG"; } ;; esac
  done
  disp=$(( $(grep MemAvailable /proc/meminfo | awk '{print $2}') / 1024 ))
fi
# 17-oct: con turbo (8 tareas, 3 suites) la carga llega a 14-15 con 17 GB libres: eso no es emergencia y cortar tests
# hacía repetir rondas. Con turbo el umbral de carga es 18; sin turbo, 12. La memoria baja sigue siendo emergencia siempre.
LIM=${GUARD_LOAD:-12}; [ -f "$HOME/pipeline/state/cpu-turbo" ] && LIM=${GUARD_LOAD_TURBO:-18}
[ "$carga" -le "$LIM" ] && [ "$disp" -ge "${GUARD_MEM:-2000}" ] && exit 0
# el proceso de tests más nuevo: vitest del usuario o php artisan test / pest dentro de los contenedores
victima=$( { pgrep -u "$USER" -f "^node \(vitest" ; pgrep -f "vendor/pestphp/pest/bin/pest|artisan test" ; } 2>/dev/null \
  | while read -r p; do echo "$(ps -o etimes= -p "$p" | tr -d " ") $p"; done | sort -n | head -1 | cut -d" " -f2)
accion="sin procesos de tests para cortar"
if [ -n "$victima" ]; then
  cmd=$(ps -o args= -p "$victima" | cut -c1-90)
  if [ "$(ps -o user= -p "$victima" | tr -d " ")" = "$USER" ]; then
    kill "$victima" 2>/dev/null
  else   # pest dentro de un contenedor (root): se corta desde Docker, el más nuevo de ese contenedor
    cid=$(grep -o -E "docker-[0-9a-f]{64}" "/proc/$victima/cgroup" 2>/dev/null | head -1 | cut -c8-)
    [ -n "$cid" ] && docker exec -u 0 "$cid" pkill -n -f "pestphp/pest/bin/pest|artisan test" 2>/dev/null
  fi
  accion="corté el proceso de tests más nuevo ($victima: $cmd)"
fi
echo "$(date -Is) carga=$carga libre=${disp}MB: $accion" >> "$LOG"
m="$HOME/pipeline/state/guardian-aviso"
if [ ! -f "$m" ] || [ $(( $(date +%s) - $(stat -c %Y "$m") )) -gt 900 ]; then
  touch "$m"
  python3 - "$carga" "$disp" "$accion" <<'PY'
import json, sys
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd
ch = json.load(open("/home/hermes/pipeline/state/discord-channels.json"))["infra"]
ap = fd.leer("specs").get("approver")
fd.post(ch, f"🛡️ Guardián: VPS en emergencia (carga {sys.argv[1]}, {sys.argv[2]} MB libres): {sys.argv[3]}. La tarea se reintenta sola.", mention=ap if int(sys.argv[2]) < 2000 else None)   # mención solo si falta memoria
PY
fi
exit 0
