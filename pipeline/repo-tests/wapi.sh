#!/usr/bin/env bash
# Tests de repos PHP sin fcdev (wapi-gateway: SDK con sqlite en memoria; wapi: servicio Laravel con MySQL de test propio).
# Uso (lo llama gates.sh): <repo>.sh <worktree> <base> <affected|full>   — este archivo se instala como wapi.sh y wapi-gateway.sh.
# PHPUnit corre en un contenedor efímero (PHP 8.3 de la imagen de fc-accounts, CPU y memoria acotadas). Solo cuentan
# REGRESIONES: la misma suite se corre en el merge-base (cacheada por sha). 17-oct: servicios críticos, extremo cuidado.
set -uo pipefail
WT="$(cd "$1" && pwd)" || exit 2; BASE="$2"
REPO=$(basename "$0" .sh)
cd "$WT" || exit 2
MB=$(git merge-base "$BASE" HEAD 2>/dev/null || git rev-parse "$BASE")
CACHE="$HOME/pipeline/baselines"; mkdir -p "$CACHE" "$HOME/.cache/composer-php"
IMG=$(docker inspect fc-accounts --format '{{.Config.Image}}' 2>/dev/null)
[ -n "$IMG" ] || { echo "no encuentro la imagen PHP (fc-accounts)"; exit 2; }

DBENV=()
if [ "$REPO" = "wapi" ]; then   # MySQL de test propio en fc-mysql (una base por corrida, se borra al terminar)
  PW=$(docker inspect fc-mysql --format '{{range .Config.Env}}{{println .}}{{end}}' | sed -n 's/^MYSQL_ROOT_PASSWORD=//p')
  DB="wapi_t_$$"
  docker exec -e MYSQL_PWD="$PW" fc-mysql mysql -uroot -e "CREATE DATABASE IF NOT EXISTS \`$DB\`" || { echo "no pude crear la base de test"; exit 2; }
  trap 'docker exec -e MYSQL_PWD="$PW" fc-mysql mysql -uroot -e "DROP DATABASE IF EXISTS \`$DB\`" >/dev/null 2>&1' EXIT
  DBENV=(-e DB_CONNECTION=mysql -e DB_HOST=fc-mysql -e DB_PORT=3306 -e "DB_DATABASE=$DB" -e DB_USERNAME=root -e "DB_PASSWORD=$PW"
         -e "APP_KEY=base64:$(head -c 32 /dev/urandom | base64)" -e APP_ENV=testing)
fi

correr() {  # <dir> <tsv-salida>: composer install + phpunit con junit; escribe PASS/FAIL por test
  local dir="$1" out="$2"
  [ "$REPO" = "wapi" ] && [ -f "$dir/.env.example" ] && [ ! -f "$dir/.env" ] && cp "$dir/.env.example" "$dir/.env"
  docker run --rm --cpus 1.5 --memory 2g --network fc-shared-net --entrypoint sh -u "$(id -u):$(id -g)" \
    -e HOME=/tmp -e COMPOSER_HOME=/tmp/composer -e COMPOSER_CACHE_DIR=/cache "${DBENV[@]}" \
    -v "$dir":/app -v "$HOME/.cache/composer-php":/cache -w /app "$IMG" -c \
    'composer install -q --no-interaction --no-progress --prefer-dist >/tmp/ci.log 2>&1 || { tail -20 /tmp/ci.log; exit 90; }
     R=vendor/bin/phpunit; [ -x vendor/bin/pest ] && R=vendor/bin/pest   # wapi usa Pest
     $R --log-junit /app/.junit-fischer.xml >/tmp/pu.log 2>&1; tail -30 /tmp/pu.log; exit 0'
  local rc=$?
  [ $rc -eq 90 ] && { echo "composer install falló en $dir"; return 90; }
  python3 - "$dir/.junit-fischer.xml" > "$out" <<'PY'
import sys, xml.etree.ElementTree as ET
try:
    root = ET.parse(sys.argv[1]).getroot()
except Exception:
    sys.exit(0)
for tc in root.iter("testcase"):
    if tc.find("skipped") is not None:
        continue
    bad = tc.find("failure") is not None or tc.find("error") is not None
    print(f'{"FAIL" if bad else "PASS"}\t{tc.get("class") or tc.get("classname")}::{tc.get("name")}')
PY
  rm -f "$dir/.junit-fischer.xml"
}

HEAD_TSV=$(mktemp); correr "$WT" "$HEAD_TSV" || exit 1
[ -s "$HEAD_TSV" ] || { echo "phpunit no dejó resultados"; exit 1; }
B="$CACHE/$REPO-$MB.tsv"
if [ ! -s "$B" ]; then
  T=$(mktemp -d); git worktree add -q --detach "$T/base" "$MB" >/dev/null 2>&1 || { echo "no pude armar la base"; exit 1; }
  correr "$T/base" "$B" >/dev/null || true
  git worktree remove --force "$T/base" >/dev/null 2>&1; rm -rf "$T"
fi
NEWFAIL=$(comm -23 <(grep ^FAIL "$HEAD_TSV" | cut -f2 | sort) <(grep ^FAIL "$B" 2>/dev/null | cut -f2 | sort))
echo "$REPO: $(grep -c ^PASS "$HEAD_TSV") pasan, $(grep -c ^FAIL "$HEAD_TSV") fallan | en la base fallaban $(grep -c ^FAIL "$B" 2>/dev/null || echo 0)"
rm -f "$HEAD_TSV"
if [ -n "$NEWFAIL" ]; then echo "REGRESIONES o tests nuevos en rojo:"; echo "$NEWFAIL" | head -40; exit 1; fi
exit 0
