#!/usr/bin/env bash
# mergear-pr.sh <N> [repo] — 23-nov: el ÚNICO camino de merge de Jerry 2.0 en el monorepo (decisión 1 de Juan).
# Corre el revisor independiente (revisar-pr.py: Kiro gpt-5.6-sol por claude-tarea) sobre el head actual y mergea con
# --squash --match-head-commit <sha>, para que lo mergeado sea exactamente lo revisado.
# EN SOMBRA (existe ~/pipeline/state/revisor-sombra, puesto el 23-nov por 2-3 días): mergea como antes pase lo que pase y
#   solo ANOTA en state/veredictos/sombra.jsonl lo que el revisor o la regla de críticos habrían frenado.
# SIN SOMBRA: exige veredicto «aprobado» para ese sha; si el PR toca migraciones, .github, wapi-go, wapi-gateway,
#   platform-gate o varias apps, no mergea y lo deja a Juan (etiqueta espera-juan). Salida 0 mergeado, 3 frenado, 2 error.
# 28-nov (atacante): un «cambios» del revisor cuenta como aprobado si atacar-pr.py --revisor dejó el aval de ESE sha
#   (state/veredictos/aval-pr-<N>-<sha12>.json: ningún hallazgo se pudo demostrar con un test ni en el código, y ningún
#   hallazgo alto de seguridad quedó sin refutar). Nunca para «bloqueo». Con state/atacante-off no se mira el aval.
# 29-nov (segundo revisor, decisión 1 de Juan): un «cambios» también cuenta como aprobado si el segundo revisor
#   (revisar-pr.py --segundo, Claude Opus) aprobó ESE sha sin dejar nada para Juan y había revisado ese «cambios»
#   (state/veredictos/segundo-pr-<N>-<sha12>.json). Nunca para «bloqueo». Con state/segundo-revisor-off no se mira.
set -uo pipefail
N="${1:?uso: mergear-pr.sh <N> [repo]}"; REPO="${2:-Funnelchat20/Funnelchat}"
ST="$HOME/pipeline/state"; mkdir -p "$ST/veredictos"
SHA=$(gh pr view "$N" -R "$REPO" --json headRefOid --jq .headRefOid) || { echo "no pude leer el PR $N"; exit 2; }
FILES=$(gh pr view "$N" -R "$REPO" --json files --jq '.files[].path') || exit 2
critico=""
echo "$FILES" | grep -qE '(^|/)(migrations|database/migrations)/' && critico="$critico migraciones"
echo "$FILES" | grep -qE '^\.github/' && critico="$critico .github"
echo "$FILES" | grep -qE '^(apps/wapi-go|packages/wapi-gateway|packages/platform-gate)/' && critico="$critico crítico(wapi/platform-gate)"
napps=$(echo "$FILES" | grep -oE '^(apps|packages)/[^/]+' | sort -u | wc -l)
[ "$napps" -gt 1 ] && critico="$critico varias-apps($napps)"
python3 "$HOME/pipeline/revisar-pr.py" "$N" --repo "$REPO" > "$ST/veredictos/ultimo-$N.txt" 2>&1; rv=$?
ver=$(python3 -c "import json,sys;print(json.load(open(sys.argv[1])).get('veredicto','?'))" "$ST/veredictos/pr-$N-${SHA:0:12}.json" 2>/dev/null || echo "sin-veredicto")
if [ "$ver" = "cambios" ] && [ ! -e "$ST/atacante-off" ] && python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("aval") is True and d.get("sha") == sys.argv[2] and d.get("veredicto_revisor") == "cambios" else 1)
' "$ST/veredictos/aval-pr-$N-${SHA:0:12}.json" "$SHA" 2>/dev/null; then
  echo "revisor: «cambios», pero el atacante no pudo demostrar ninguno de sus hallazgos (aval para ${SHA:0:12}): sigue"
  ver="aprobado"
fi
if [ "$ver" = "cambios" ] && [ ! -e "$ST/segundo-revisor-off" ] && python3 -c '
import json, sys
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("veredicto") == "aprobado" and not d.get("solo_juan") and d.get("sha") == sys.argv[2]
         and d.get("veredicto_revisor") == "cambios" else 1)
' "$ST/veredictos/segundo-pr-$N-${SHA:0:12}.json" "$SHA" 2>/dev/null; then
  echo "revisor: «cambios», pero el segundo revisor aprobó ${SHA:0:12}: sigue"
  ver="aprobado"
fi
if [ -e "$ST/revisor-sombra" ]; then
  printf '{"at":"%s","pr":%s,"sha":"%s","veredicto":"%s","critico":"%s"}\n' "$(date -u +%FT%TZ)" "$N" "$SHA" "$ver" "${critico# }" >> "$ST/veredictos/sombra.jsonl"
  echo "revisor (sombra): $ver${critico:+ · críticos:$critico} — mergeo igual (modo sombra)"
else
  if [ -n "$critico" ]; then
    gh pr edit "$N" -R "$REPO" --add-label espera-juan >/dev/null 2>&1
    echo "NO mergeo #$N: toca${critico} → queda para Juan (espera-juan)"; exit 3
  fi
  if [ "$ver" != "aprobado" ]; then
    echo "NO mergeo #$N: el revisor dio «$ver» para $SHA (detalle en $ST/veredictos/pr-$N-${SHA:0:12}.json)"; exit 3
  fi
fi
gh pr merge "$N" -R "$REPO" --squash --match-head-commit "$SHA" || { echo "falló gh pr merge"; exit 2; }
echo "mergeado #$N ($SHA)"
