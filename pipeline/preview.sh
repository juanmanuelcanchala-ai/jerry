#!/usr/bin/env bash
# Entorno de prueba (preview) de una spec: worktree fcdev aislado con TODAS las ramas de la spec en ese repo juntas,
# su back en un contenedor propio y los fronts tocados con vite, uno con sesión de dueño y otro de agente sin admin.
# Uso: preview.sh up <slug> <dominio> <rama1> [rama2 ...]   -> imprime un JSON con puertos y cómo entrar
#      preview.sh down <slug> <dominio>
# Acceso privado por túnel SSH (nada queda expuesto a internet). Datos: la base local de desarrollo y sus usuarios de
# prueba (TestUsersSeeder), nunca producción.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
ACC="$1"; SLUG="$2"; DOM="$3"; shift 3 || true
BR="preview/$SLUG"
WT="$HOME/Funnelchat/$DOM-worktrees/preview-$SLUG"
ST="$HOME/pipeline/state/previews"; mkdir -p "$ST"
LOG="$ST/$SLUG.log"

# 21-oct (auditoría de Horacio, mejora 4): el down no mataba nada. El .pid guardaba el bash intermedio del `&` (p. ej. 573055),
# pero vite corría en otra sesión (573056), así que `kill -- -573055` fallaba y quedaban ~3,3 GB de vite/esbuild de previews
# ya desarmados. Ahora el .pid es el líder de la sesión de vite (lo escribe él mismo, ver el lanzamiento) y se mata el grupo.
# Con un .pid viejo se matan los grupos de sus hijos. Antes de matar se comprueba que el pid siga siendo de este preview (un
# pid reciclado podría ser de otro proceso, p. ej. del runner). Red de seguridad: los vite que corren desde este worktree.
es_de_preview() { tr '\0' ' ' < "/proc/$1/cmdline" 2>/dev/null | grep -qE "vite --port $2 |preview\.sh up $SLUG "; }   # <pid> <puerto>
parar_fronts() {
  local f p c port
  for f in "$ST/$SLUG".vite.*.pid; do
    [ -f "$f" ] || continue
    p=$(tr -dc '0-9' < "$f"); port=${f%.pid}; port=${port##*.}
    if [ -n "$p" ] && es_de_preview "$p" "$port"; then
      kill -- -"$p" 2>/dev/null || { for c in $(pgrep -P "$p"); do es_de_preview "$c" "$port" && { kill -- -"$c" 2>/dev/null || kill "$c"; }; done; kill "$p" 2>/dev/null; }
    fi
    rm -f "$f"
  done
  pkill -u "$USER" -f -- "-worktrees/preview-$SLUG/front/[^ ]*vite" 2>/dev/null
  return 0
}

if [ "$ACC" = "down" ]; then
  parar_fronts
  (cd "$WT" 2>/dev/null && fcdev down "$DOM" >/dev/null 2>&1)
  fcdev worktree rm "$BR" --force >/dev/null 2>&1 || fcdev worktree rm "$DOM" "$BR" --force >/dev/null 2>&1
  git -C "$HOME/Funnelchat/$DOM" worktree remove --force "$WT" 2>/dev/null; git -C "$HOME/Funnelchat/$DOM" branch -D "$BR" 2>/dev/null
  rm -f "$ST/$SLUG.json"; echo '{"estado": "abajo"}'; exit 0
fi

RAMAS=("$@")
[ ${#RAMAS[@]} -gt 0 ] || { echo '{"error": "sin ramas"}'; exit 2; }
exec 9>"$ST/$SLUG.lock"; flock -w 1800 9 || { echo '{"error": "otro preview de esta spec en curso"}'; exit 2; }
git -C "$HOME/Funnelchat/$DOM" fetch -q origin "${RAMAS[@]}" 2>>"$LOG"
# Reconstrucción limpia (si ya existía, p. ej. llegaron ajustes de una v2)
"$0" down "$SLUG" "$DOM" >/dev/null 2>&1
(cd "$HOME/Funnelchat/$DOM" && fcdev worktree new "$DOM" "$BR" --base "origin/${RAMAS[0]}" --no-copy-prod-config --no-launch) >>"$LOG" 2>&1 \
  || { echo '{"error": "no pude crear el worktree"}'; exit 1; }
for r in "${RAMAS[@]:1}"; do
  git -C "$WT" merge --no-edit -q "origin/$r" >>"$LOG" 2>&1 || {
    git -C "$WT" merge --abort 2>/dev/null; echo "{\"error\": \"conflicto al juntar $r con las otras ramas\"}"; exit 1; }
done
(cd "$WT" && fcdev up "$DOM") >>"$LOG" 2>&1 || { echo '{"error": "no levantó el contenedor"}'; exit 1; }
docker update --cpus=1 "fc-$DOM-preview-$SLUG" >/dev/null 2>&1 || true   # techo de CPU: el entorno de prueba no compite con los tests
BACK=$(fcdev worktree ls 2>/dev/null | grep -F "preview-$SLUG" | grep -oE "│ *[0-9]{4,5} *│" | tr -dc '0-9' | head -c 5)
[ -n "$BACK" ] || BACK=$(docker port "fc-$DOM-preview-$SLUG" 80 2>/dev/null | head -1 | sed 's/.*://')

token() { curl -s -m 15 -X POST localhost:8003/api/login -H "Content-Type: application/json" -H "Accept: application/json" \
  -d "{\"email\":\"$1\",\"password\":\"test123\"}" | python3 -c "
import sys,json
try: d=json.load(sys.stdin)
except Exception: print(''); sys.exit()
def f(x):
    if isinstance(x,dict):
        for k,v in x.items():
            if k in ('token','access_token','plainTextToken') and isinstance(v,str): return v
            r=f(v)
            if r: return r
print(f(d) or '')"; }
TOK_DUENO=$(token pago@test.com); TOK_AGENTE=$(token agente@test.com)
for i in $(seq 1 90); do
  c=$(curl -s -o /dev/null -w "%{http_code}" -m 5 -H "Authorization: Bearer $TOK_DUENO" -H "Accept: application/json" "http://127.0.0.1:$BACK/api/v1/user" 2>/dev/null)
  [ "$c" != "000" ] && [ "$c" != "502" ] && break; sleep 5
done

# Fronts tocados por las ramas (los que tienen package.json)
mapfile -t FRONTS < <(for r in "${RAMAS[@]}"; do git -C "$WT" diff --name-only "$(git -C "$WT" merge-base origin/main "origin/$r")" "origin/$r"; done \
  | sed -nE 's#^(front/[^/]+)/.*#\1#p' | sort -u | while read -r a; do [ -f "$WT/$a/package.json" ] && echo "$a"; done)
USADOS=" "
libre() { for p in $(seq 5200 5299); do
  [[ "$USADOS" == *" $p "* ]] && continue
  (echo > /dev/tcp/127.0.0.1/$p) 2>/dev/null && continue
  grep -qs "\"$p\"" "$ST"/*.json && continue
  echo $p; return
done; }
SALIDA="[]"
for app in "${FRONTS[@]}"; do
  [ -d "$WT/$app/node_modules" ] || ln -s "$HOME/Funnelchat/$DOM/$app/node_modules" "$WT/$app/node_modules"
  for quien in dueno agente; do
    P=$(libre); [ -n "$P" ] || break
    USADOS="$USADOS$P "
    TOK=$([ $quien = dueno ] && echo "$TOK_DUENO" || echo "$TOK_AGENTE")
    (
      while IFS= read -r l; do export "$l"; done < <(sed -nE 's/^#? ?(VITE_[A-Z0-9_]+=https?:\/\/localhost[^ ]*).*/\1/p' "$WT/$app/.env.example")
      # las URLs del propio dominio apuntan al back aislado del preview
      case "$DOM" in conversations) PB=8002;; accounts) PB=8003;; communities) PB=8001;; *) PB="";; esac
      [ -n "$PB" ] && for v in $(env | grep -E "^VITE_[A-Z0-9_]+=http://localhost:$PB" | cut -d= -f1); do export "$v=http://localhost:$BACK"; done
      export VITE_DEV_TOKEN="$TOK"
      # 21-oct (mejora 4): el bash de `setsid bash -c` es el líder de la sesión y escribe SU pid ($$, que después es npm por el exec):
      # así el down mata el grupo entero (npm, sh, node vite y esbuild). 9>&- cierra el lock del up: antes vite lo heredaba y lo
      # tenía tomado para siempre, y el siguiente up de la misma spec fallaba con «otro preview de esta spec en curso» (pd-4).
      export PIDF="$ST/$SLUG.vite.$P.pid" P
      cd "$WT/$app" && setsid bash -c 'echo $$ > "$PIDF"; exec nohup npx vite --port "$P" --strictPort --host 127.0.0.1' >> "$LOG" 2>&1 < /dev/null 9>&- &
    )
    SALIDA=$(python3 -c "import json,sys; l=json.loads(sys.argv[1]); l.append({'app':sys.argv[2],'quien':sys.argv[3],'puerto':sys.argv[4]}); print(json.dumps(l))" "$SALIDA" "$app" "$quien" "$P")
  done
done
for p in $(python3 -c "import json,sys; print(' '.join(x['puerto'] for x in json.loads(sys.argv[1])))" "$SALIDA"); do
  for i in $(seq 1 60); do curl -s -o /dev/null -m 3 "http://127.0.0.1:$p/" && break; sleep 2; done
done
PUERTOS=$(python3 -c "import json,sys; print(' '.join(x['puerto'] for x in json.loads(sys.argv[1])))" "$SALIDA")
TUNEL="ssh -N$(for p in $PUERTOS $BACK 8003 8001 8002; do printf ' -L %s:127.0.0.1:%s' $p $p; done) hermes"
python3 - "$SLUG" "$DOM" "$BACK" "$SALIDA" "$TUNEL" "$(IFS=,; echo "${RAMAS[*]}")" "$ST/$SLUG.json" <<'PY'
import json, sys, time
slug, dom, back, fronts, tunel, ramas, f = sys.argv[1:8]
d = {"slug": slug, "dominio": dom, "back": back, "fronts": json.loads(fronts), "tunel": tunel, "ramas": ramas.split(","),
     "usuarios": {"dueno": "pago@test.com", "agente": "agente@test.com (sin admin)"}, "clave": "test123", "ts": int(time.time())}
open(f, "w").write(json.dumps(d, ensure_ascii=False, indent=1))
print(json.dumps(d, ensure_ascii=False))
PY
