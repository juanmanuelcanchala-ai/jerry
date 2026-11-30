#!/usr/bin/env bash
# Reinicio sin cortar trabajo (6-nov, B87): el runner deja de tomar tareas (force-mode claude), termina las que tiene, se
# reinicia con el código nuevo y vuelve al modo de antes. Si en 4 h no queda libre, vuelve al modo de antes SIN reiniciar.
export PATH="$HOME/.local/bin:$PATH" XDG_RUNTIME_DIR=/run/user/$(id -u)
S=$HOME/pipeline/state; LOG=$HOME/pipeline/kiro-runner.log
antes=$(cat "$S/force-mode" 2>/dev/null || echo kiro)
echo claude > "$S/force-mode"
echo "$(date "+%F %T") drenaje: no tomo tareas nuevas; espero a que terminen las que corren (modo anterior: $antes)" >> "$LOG"
libre=0
for _ in $(seq 1 720); do
  n=$(python3 "$HOME/pipeline/mias-corriendo.py" 2>/dev/null || echo 1)
  [ "$n" = "0" ] && { libre=1; break; }
  sleep 20
done
if [ $libre = 1 ]; then
  systemctl --user restart kiro-runner
  echo "$(date "+%F %T") drenaje: reiniciado con el código nuevo" >> "$LOG"
else
  echo "$(date "+%F %T") drenaje: no quedó libre en 4 h; sigo SIN reiniciar" >> "$LOG"
fi
echo "$antes" > "$S/force-mode"
