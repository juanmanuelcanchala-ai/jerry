#!/usr/bin/env bash
# Tanda nocturna: resuelve una lista priorizada de issues con Kiro (sin cupo de Claude), una por una.
#   nova: rama agent/* + PR en borrador (push autorizado).
#   conversations / accounts / communities (Laravel, checkout compartido): rama local agent/<repo>-<n>, SIN push.
#   super-agents (worktree): rama local agent/sa-<n>, SIN push.
# Uso: noche.sh "nova:485 conversations:2068 accounts:860 super-agents:237 ..."
# Log: ~/pipeline/noche/noche.log · resumen: ~/pipeline/noche/resumen.md
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
[ -f "$HOME/.fc_secrets" ] && . "$HOME/.fc_secrets"
OUT="$HOME/pipeline/noche"; mkdir -p "$OUT"
RUNNER="$HOME/.hermes/scripts/kiro-runner.py"
FC="$HOME/Funnelchat"
NOVA="$HOME/repos/nova"
PER_ISSUE_TIMEOUT=9000   # 2,5 h por issue como máximo
KIRO_STOP_PCT=90         # si los créditos de Kiro pasan de este %, se corta la tanda
log() { echo "== $(date -Is) $*"; }

kiro_pct() { python3 -c "import json;print(int(json.load(open('$HOME/pipeline/state/limits.json')).get('kiro',{}).get('last',{}).get('pct',0)))" 2>/dev/null || echo 0; }

# body <repo> <n> <worktree> <base> <extra> -> archivo con la tarjeta
body() {
  python3 - "$@" <<'PY'
import json, subprocess, sys
repo, n, wt, base, extra = sys.argv[1:6]
i = json.loads(subprocess.run(["gh", "issue", "view", n, "-R", f"Funnelchat20/{repo}", "--json", "title,body,comments,labels"],
                              capture_output=True, text=True).stdout)
comments = "\n\n".join(f"Comentario de {c['author']['login']}:\n{c['body'][:3000]}" for c in i.get("comments", [])[-5:])
print(f"""Repo: {repo} (Funnelchat20/{repo}), trabajo en {wt}, rama actual. Base: `{base}`.
{extra}
Resuelve el issue #{n}: {i['title']}

{(i.get('body') or '')[:12000]}

{comments}

Criterios de aceptación:
- El problema descrito en el issue queda corregido en el backend (y en el front solo si el issue lo exige).
- Hay tests que reproducen el problema y pasan con el arreglo (Pest en back/tests para Laravel, pytest para Python).
- Cambio mínimo y en el estilo del código vecino; sin tocar migraciones existentes ni datos de otros tenants.
- Si el issue pide algo que no se puede resolver sin una decisión de producto, resuelve la parte segura y deja la duda escrita en el resumen.
Verificación:
- Loop rápido (cada intento): `~/pipeline/gates.sh {wt} {base}`
""")
PY
}

run_card() { # run_card <tid> <label>
  local tid="$1" label="$2" st res
  timeout "$PER_ISSUE_TIMEOUT" python3 "$RUNNER" --once "$tid"
  st=$(hermes kanban show "$tid" --json | jq -r '.status // .task.status')
  res=$(hermes kanban show "$tid" --json | jq -r '(.result // .task.result // "") | .[0:600]')
  log "$label -> $st"
  printf '\n## %s · %s\n\n%s\n' "$label" "$st" "$res" >> "$OUT/resumen.md"
}

printf '# Tanda nocturna %s\n' "$(date -Is)" > "$OUT/resumen.md"

# Línea base por repo Laravel en el main de esta noche (una vez por repo; todas sus ramas parten de ahí)
declare -A MAIN
laravel_main() { # laravel_main <repo>  -> deja MAIN[repo] y su línea base
  local repo="$1" dir="$FC/$1"
  [ -n "${MAIN[$repo]:-}" ] && return 0
  git -C "$dir" fetch -q origin
  MAIN[$repo]=$(git -C "$dir" rev-parse origin/main)
  if [ ! -f "$HOME/pipeline/baselines/$repo-${MAIN[$repo]}.tsv" ]; then
    log "línea base $repo@${MAIN[$repo]:0:9}"
    git -C "$dir" reset -q --hard && git -C "$dir" clean -qfd -e back/.env -e back/compose.yml -e node_modules -e vendor
    git -C "$dir" checkout -q --detach "${MAIN[$repo]}"
    "$HOME/pipeline/suite-regression.sh" "$dir" "${MAIN[$repo]}" --baseline
  fi
}

for item in $1; do
  repo=${item%%:*}; n=${item#*:}
  pct=$(kiro_pct)
  if [ "$pct" -ge "$KIRO_STOP_PCT" ]; then log "créditos de Kiro al $pct%: corto la tanda"; echo -e "\nTanda cortada: Kiro al $pct%." >> "$OUT/resumen.md"; break; fi
  title=$(gh issue view "$n" -R "Funnelchat20/$repo" --json title --jq .title | cut -c1-80)
  log "$repo#$n $title"
  case "$repo" in
    nova)
      git -C "$NOVA" fetch -q origin
      wt="$HOME/repos/nova-wt/issue-$n"
      [ -d "$wt" ] || git -C "$NOVA" worktree add -q -B "agent/nova-$n" "$wt" origin/main
      body nova "$n" "$wt" origin/main "Push autorizado: rama agent/nova-$n + PR en borrador." > "$OUT/card-$repo-$n.md"
      tid=$(hermes kanban create "[nova#$n] $title" --assignee kiro-coder --workspace "dir:$wt" \
            --body-file "$OUT/card-$repo-$n.md" --max-runtime 3h --idempotency-key "noche-nova-$n-$(date +%F)" --json | jq -r '.id // .task_id // .task.id')
      ;;
    conversations|accounts|communities)
      dir="$FC/$repo"; laravel_main "$repo"; base="${MAIN[$repo]}"
      git -C "$dir" reset -q --hard && git -C "$dir" clean -qfd -e back/.env -e back/compose.yml -e node_modules -e vendor
      git -C "$dir" checkout -q -B "agent/$repo-$n" "$base" || { log "no pude crear la rama"; continue; }
      body "$repo" "$n" "$dir" "$base" "SIN PUSH: deja el commit en la rama actual agent/$repo-$n (no crees otra rama, no cambies de rama, no hagas push)." > "$OUT/card-$repo-$n.md"
      tid=$(hermes kanban create "[$repo#$n] $title" --assignee kiro-coder --workspace "dir:$dir" \
            --body-file "$OUT/card-$repo-$n.md" --max-runtime 3h --idempotency-key "noche-$repo-$n-$(date +%F)" --json | jq -r '.id // .task_id // .task.id')
      ;;
    super-agents)
      git -C "$FC/super-agents" fetch -q origin
      wt="$HOME/repos/sa-wt/issue-$n"; mkdir -p "$HOME/repos/sa-wt"
      [ -d "$wt" ] || git -C "$FC/super-agents" worktree add -q -B "agent/sa-$n" "$wt" origin/main
      body super-agents "$n" "$wt" origin/main "SIN PUSH: deja el commit en la rama actual agent/sa-$n (no hagas push)." > "$OUT/card-$repo-$n.md"
      tid=$(hermes kanban create "[super-agents#$n] $title" --assignee kiro-coder --workspace "dir:$wt" \
            --body-file "$OUT/card-$repo-$n.md" --max-runtime 3h --idempotency-key "noche-sa-$n-$(date +%F)" --json | jq -r '.id // .task_id // .task.id')
      ;;
    *) log "repo $repo sin entorno de pruebas en el VPS: salto"; continue ;;
  esac
  [ -n "$tid" ] && [ "$tid" != null ] || { log "no pude crear la tarjeta"; continue; }
  run_card "$tid" "$repo#$n $title"
done
for r in "${!MAIN[@]}"; do git -C "$FC/$r" checkout -q main 2>/dev/null; done
log "fin de la tanda"
