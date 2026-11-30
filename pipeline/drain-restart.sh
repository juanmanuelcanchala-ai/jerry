#!/usr/bin/env bash
# Drenaje ordenado: el runner deja de tomar tareas nuevas (modo claude = no ejecuta; el despachador de Claude
# está apagado, así que la cola solo espera), termina las que tiene, se reinicia con el código nuevo y vuelve a kiro.
export PATH="$HOME/.local/bin:$PATH" XDG_RUNTIME_DIR=/run/user/$(id -u)
S=$HOME/pipeline/state
echo claude > $S/force-mode
for _ in $(seq 1 1440); do
  n=$(hermes kanban list --json --status running 2>/dev/null | python3 -c "import json,sys;d=json.load(sys.stdin);d=d if isinstance(d,list) else d.get(\"tasks\",[]);print(sum(1 for t in d if t.get(\"assignee\",\"\").startswith(\"kiro-\")))" 2>/dev/null || echo 1)
  [ "$n" = "0" ] && break
  sleep 20
done
echo kiro > $S/force-mode
systemctl --user restart kiro-runner
echo "$(date "+%F %T") drenaje: reiniciado con código nuevo" >> $HOME/pipeline/kiro-runner.log
NOVEDADES_EMISOR=drain-restart.sh "$HOME/.local/bin/jerry-aviso" infra - <<<"**Fischer** · runner reiniciado con los pedidos de #pedidos-fischer (triaje, implementación chica y aprobación de Juan con ✅). Retomo la cola."
