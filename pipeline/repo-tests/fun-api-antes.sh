#!/usr/bin/env bash
# Tests de fun-api (fork de whatsmeow en Go + servidor api/; lo opera Guilherme). Variante de wha-link.sh.
# Uso (lo llama gates.sh): fun-api.sh <worktree> <base> <affected|full>
#      prueba puntual: fun-api.sh <worktree> <base> puntual dir/x_test.go [...]   (corre los paquetes de esos archivos)
# MODO_PUNTUAL: sale 1 si algún test falla y 2 si no pudo correr (entorno).
# 28-oct (Juan): fun-api es SOLO LOCAL; este script no publica nada. Corre `go build` y `go test -json` en un contenedor
# golang efímero (GOTOOLCHAIN=local, como el go.yml del repo) con un Redis efímero (TEST_REDIS_ADDR). Solo cuentan las
# REGRESIONES: la misma corrida en el merge-base queda cacheada por sha en ~/pipeline/baselines.
set -uo pipefail
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"; SCOPE="${3:-affected}"; shift 3 2>/dev/null || shift $#
REPO=fun-api
cd "$WT" || exit 2
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CACHE="$HOME/pipeline/baselines"; GOC="$HOME/.cache/fun-api-go"; mkdir -p "$CACHE" "$GOC/mod" "$GOC/build"
IMG="${FUNAPI_GO_IMG:-golang:1.27.2}"
docker image inspect "$IMG" >/dev/null 2>&1 || { echo "no está la imagen $IMG"; exit 2; }
NET="funapi_t_$$"; RED="funapi_redis_$$"; CONT="funapi_t_$$"; T=""
limpiar() {  # contenedores, red y worktree de la línea base, también si cortan la corrida (timeout del runner)
  docker rm -fv "$CONT" "$RED" >/dev/null 2>&1   # 23-nov: -v, o el volumen anónimo del Redis (--rm) queda colgado
  docker network rm "$NET" >/dev/null 2>&1
  [ -n "$T" ] && { git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; }
}
trap limpiar EXIT
trap 'exit 143' TERM INT HUP
docker network create "$NET" >/dev/null || { echo "no pude crear la red de test"; exit 2; }
docker run -d --rm --name "$RED" --network "$NET" --cpus 0.5 --memory 256m redis:7-alpine >/dev/null \
  || { echo "no pude levantar Redis"; exit 2; }

# Paquetes a probar: full = ./...; affected = los directorios con .go cambiados (si cambian go.mod/go.sum, todo).
paquetes() {
  if [ "$SCOPE" = "full" ]; then echo "./..."; return; fi
  local cambios; cambios=$({ git diff --name-only "$MB"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } 2>/dev/null | sort -u)
  if echo "$cambios" | grep -qE '(^|/)go\.(mod|sum)$'; then echo "./..."; return; fi
  echo "$cambios" | grep -E '\.go$' | grep -vE '^(deploy|docs|scripts|manager-funnelchat)/' | xargs -r -n1 dirname | sort -u \
    | while read -r d; do [ -d "$d" ] && echo "./$d"; done
}

correr() {  # <dir> <tsv-salida> <paquetes...>: go build + go test -json; escribe PASS/FAIL por test (y por paquete que no compila)
  local dir="$1" out="$2"; shift 2
  docker run --rm --name "$CONT" --network "$NET" --cpus "${FUNAPI_CPUS:-2.5}" --memory 6g -u "$(id -u):$(id -g)" \
    -e HOME=/tmp -e GOTOOLCHAIN=local -e GOFLAGS=-mod=readonly -e GOMODCACHE=/gomod -e GOCACHE=/gocache \
    -e FC_DISPOSABLE_TEST_DATABASES=1 -e "TEST_REDIS_ADDR=$RED:6379" \
    -v "$dir":/src -v "$GOC/mod":/gomod -v "$GOC/build":/gocache -w /src "$IMG" \
    sh -c 'go build ./... > /tmp/build.log 2>&1 || { echo "### go build falló"; tail -40 /tmp/build.log; }
           go test -json -count=1 -p 2 -timeout 25m "$@" 2>/tmp/test.err; echo "### rc=$?"; tail -20 /tmp/test.err' sh "$@" \
    > "$out.raw" 2>&1
  python3 - "$out.raw" > "$out" <<'PY'
import json, sys
res = {}
for l in open(sys.argv[1], errors="replace"):
    try:
        e = json.loads(l)
    except Exception:
        continue
    a, pkg, test = e.get("Action"), e.get("Package") or "?", e.get("Test")
    if a not in ("pass", "fail"):
        continue
    if test:
        res[f"{pkg}::{test}"] = a
    elif a == "fail":   # paquete que no compila o que falla fuera de un test (TestMain, timeout, panic)
        res.setdefault(f"{pkg}::[paquete]", "fail")
for k, a in sorted(res.items()):
    print(f'{"FAIL" if a == "fail" else "PASS"}\t{k}')
PY
  grep -q '^### go build falló' "$out.raw" && sed -n '/^### go build falló/,/^### rc=/p' "$out.raw" | head -45
  [ -s "$out" ] || { echo "go test no dejó resultados:"; tail -30 "$out.raw"; rm -f "$out.raw"; return 1; }
  rm -f "$out.raw"
}

HEAD_TSV=$(mktemp)
if [ "$SCOPE" = "puntual" ]; then
  [ $# -gt 0 ] || { echo "uso: fun-api.sh <worktree> <base> puntual dir/x_test.go [...]"; exit 2; }
  mapfile -t PK < <(printf '%s\n' "$@" | xargs -r -n1 dirname | sort -u | sed 's#^#./#; s#^\./\.$#.#')
  correr "$WT" "$HEAD_TSV" "${PK[@]}" || exit 2
  echo "$REPO (puntual): $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan"
  grep ^FAIL "$HEAD_TSV" | head -40
  ! grep -q ^FAIL "$HEAD_TSV"; rc=$?; rm -f "$HEAD_TSV"; exit $rc
fi
mapfile -t PK < <(paquetes)
if [ ${#PK[@]} -eq 0 ]; then echo "$REPO: el cambio no toca código Go: no hay tests que correr"; exit 0; fi
correr "$WT" "$HEAD_TSV" "${PK[@]}" || exit 1
B="$CACHE/$REPO-$MB.tsv"
if [ ! -s "$B" ]; then
  # La línea base es siempre la suite completa del merge-base (sirve para affected y full) y se cachea solo si fue sana.
  T=$(mktemp -d -p "$HOME/pipeline/tmp-op" funapi-base.XXXX 2>/dev/null || mktemp -d)
  git worktree add -q --detach "$T/base" "$MB" >/dev/null 2>&1 || { echo "no pude armar la base"; exit 1; }
  if SCOPE=full correr "$T/base" "$T/base.tsv" ./... >/dev/null && [ -s "$T/base.tsv" ]; then
    mv "$T/base.tsv" "$B"
  else
    echo "[fun-api] la corrida de la línea base no fue sana: no la cacheo y no puedo separar regresiones de rojos previos"
    rm -f "$HEAD_TSV"; exit 1
  fi
  git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"; T=""
fi
NEWFAIL=$(comm -23 <(grep ^FAIL "$HEAD_TSV" | cut -f2 | sort) <(grep ^FAIL "$B" 2>/dev/null | cut -f2 | sort))
# Tests que pasaban en la base y ya no corren, en los paquetes que se corrieron (solo aviso: el PR pudo borrarlos o renombrarlos)
PKGS_CORRIDOS=$(cut -f2 "$HEAD_TSV" | sed 's/::.*//' | sort -u)
GONE=$(comm -23 <(grep ^PASS "$B" | cut -f2 | grep -F -f <(echo "$PKGS_CORRIDOS" | sed 's/$/::/') | sort -u) <(cut -f2 "$HEAD_TSV" | sort -u))
echo "$REPO ($SCOPE, ${#PK[@]} paquete(s)): $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan | en la base fallaban $(grep -c ^FAIL "$B" 2>/dev/null || echo 0) de $(grep -c . "$B")"
rm -f "$HEAD_TSV"
RC=0
if [ -n "$NEWFAIL" ]; then echo "REGRESIONES o tests nuevos en rojo:"; echo "$NEWFAIL" | head -40; RC=1; fi
if [ -n "$GONE" ]; then
  echo "aviso: $(echo "$GONE" | grep -c .) tests que pasaban en la base ya no corren (revisar si el cambio los borró o apagó):"
  echo "$GONE" | head -10
fi
exit $RC
