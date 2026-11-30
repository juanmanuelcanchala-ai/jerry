#!/usr/bin/env bash
# Reinicia kiro-runner en cuanto no tenga tareas corriendo (para cargar código nuevo sin cortar trabajo).
export PATH="$HOME/.local/bin:$PATH" XDG_RUNTIME_DIR=/run/user/$(id -u)
for _ in $(seq 1 720); do
  n=$(hermes kanban list --json --status running 2>/dev/null | python3 -c "import json,sys;d=json.load(sys.stdin);d=d if isinstance(d,list) else d.get(\"tasks\",[]);print(sum(1 for t in d if t.get(\"assignee\",\"\").startswith(\"kiro-\")))" 2>/dev/null || echo 1)
  if [ "$n" = "0" ]; then systemctl --user restart kiro-runner; echo "$(date -Is) reiniciado" >> ~/pipeline/kiro-runner.log; exit 0; fi
  sleep 15
done
