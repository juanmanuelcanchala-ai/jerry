#!/usr/bin/env bash
# Reinicio del runner sin cortar tareas (lección B5), para cargar cambios instalados con operador-instala:
#  1. con <= 2 tareas corriendo activa state/drenar (el runner no arranca nada nuevo);
#  2. cuando ya no corre ninguna, reinicia kiro-runner, borra state/drenar y avisa en #infra.
# Corre en el VPS con systemd-run (no depende de la sesión ssh del operador: lección B8). Tope: 6 h drenando.
export PATH="$HOME/.local/bin:$PATH"
corriendo() { hermes kanban list --json | python3 -c "import json,sys;d=json.load(sys.stdin);d=d.get(\"tasks\",d) if isinstance(d,dict) else d;print(sum(t[\"status\"]==\"running\" for t in d))" 2>/dev/null || echo 99; }
aviso() { python3 -c "
import json,sys; sys.path.insert(0,\"$HOME/.hermes/scripts\"); import fischer_discord as fd
fd.post(json.load(open(\"$HOME/pipeline/state/discord-channels.json\"))[\"infra\"], sys.argv[1])" "$1" 2>/dev/null; }
while [ "$(corriendo)" -gt 2 ]; do sleep 120; done
touch "$HOME/pipeline/state/drenar"; echo "$(date "+%F %T") drenar activado"
t0=$(date +%s)
while [ "$(corriendo)" -gt 0 ]; do
  [ $(( $(date +%s) - t0 )) -gt 21600 ] && { rm -f "$HOME/pipeline/state/drenar"; aviso "⚠️ Drenaje del runner cancelado: después de 6 h seguía con tareas corriendo. Vuelve a tomar tareas sin reiniciar."; exit 1; }
  sleep 60
done
systemctl --user restart kiro-runner && rm -f "$HOME/pipeline/state/drenar"
sleep 20
estado=$(systemctl --user is-active kiro-runner)
echo "$(date "+%F %T") runner reiniciado: $estado"
aviso "🔄 Runner reiniciado tras drenar (sin cortar tareas): cargó los cambios instalados (base efectiva en diffs y QA, respaldos hermes/*, QA sin pantalla de error, línea base faltante = entorno). Estado: $estado."
