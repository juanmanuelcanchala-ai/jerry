#!/usr/bin/env bash
# Suite backend en N grupos paralelos. Cada grupo usa copias propias de las bases _testing
# (<db>_p<k>) y su propia base de Redis, asi no chocan las 3 conexiones transaccionales.
# Uso: fctest-par.sh <dominio> <N> <junit-salida-en-el-host>
# Une los JUnit de cada grupo en uno solo. Sale != 0 si algun grupo fallo.
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
DOM="$1"; N="$2"; OUT="$3"
eval "$(python3 "$HOME/pipeline/slot.py" env "$PWD")"
ROOT="$FC_ROOT"
LOGS="$ROOT/storage/logs"
DBS=$(grep -oE '<env name="DB_DATABASE[A-Z_]*" value="[^"]*"' "$ROOT/phpunit.xml" | sed -E 's/.*value="([^"]*)"/\1/' | grep -v '^:memory:$' | sort -u)
my() { docker exec -i "$FC_MYSQL" sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" 2>/dev/null' ; }
dump() { docker exec "$FC_MYSQL" sh -c "mysqldump -uroot -p\"\$MYSQL_ROOT_PASSWORD\" --single-transaction --routines --triggers $1 2>/dev/null"; }
# 1) Copias frescas de las bases _testing por grupo (son chicas: segundos)
for k in $(seq 1 "$N"); do
  for db in $DBS; do
    echo "DROP DATABASE IF EXISTS \`${db}_p$k\`; CREATE DATABASE \`${db}_p$k\`;" | my
    dump "$db" | docker exec -i "$FC_MYSQL" sh -c "mysql -uroot -p\"\$MYSQL_ROOT_PASSWORD\" ${db}_p$k 2>/dev/null"
  done
done
# 2) Reparto de archivos por tamano (greedy al grupo mas liviano)
mapfile -t FILES < <(cd "$ROOT" && find tests -name '*Test.php' -printf '%s %p\n' | sort -rn)
declare -a LOAD; for k in $(seq 1 "$N"); do LOAD[$k]=0; : > "/tmp/shard-$$-$k.txt"; done
for line in "${FILES[@]}"; do
  sz=${line%% *}; f=${line#* }; best=1
  for k in $(seq 2 "$N"); do [ "${LOAD[$k]}" -lt "${LOAD[$best]}" ] && best=$k; done
  LOAD[$best]=$(( LOAD[best] + sz )); echo "$f" >> "/tmp/shard-$$-$best.txt"
done
# 3) Grupos en paralelo (cada uno con su JUnit)
# 21-oct (mejora 8): communities también va en grupos (con cpu-turbo) y comparte fc-redis con los grupos de conversations del
# slot 0. fctest usa REDIS_DB=k+2 y REDIS_CACHE_DB=k+8: conversations k=1..3 -> 3-5 y 9-11. communities corre con k+3
# (6-7 y 12-13, todas < 16) para no pisarlos. Sus bases son :memory:, así que el número de grupo no cambia ninguna base.
OFF=0; [ "$DOM" = communities ] && OFF=3
RC=0; PIDS=()
for k in $(seq 1 "$N"); do
  mapfile -t T < "/tmp/shard-$$-$k.txt"
  FCTEST_SHARD=$((k + OFF)) fctest "$DOM" --log-junit "/var/www/storage/logs/junit-par-$$-$k.xml" "${T[@]}" > "/tmp/shard-$$-$k.log" 2>&1 &
  PIDS+=($!)
done
for p in "${PIDS[@]}"; do wait "$p" || RC=1; done
# 4) Unir JUnit
python3 - "$OUT" $(for k in $(seq 1 "$N"); do echo "$LOGS/junit-par-$$-$k.xml"; done) <<'PY'
import sys, xml.etree.ElementTree as ET
root = ET.Element("testsuites")
for f in sys.argv[2:]:
    try:
        root.append(ET.parse(f).getroot())
    except Exception as e:
        print(f"[fctest-par] sin JUnit de {f}: {e}", file=sys.stderr)
ET.ElementTree(root).write(sys.argv[1])
PY
for k in $(seq 1 "$N"); do echo "--- grupo $k"; grep -E "Tests:|Duration:" "/tmp/shard-$$-$k.log" | tail -2; done
# 18-oct (lección A20): las líneas base de conversations salían con 4.000-16.000 tests de ~21.000 (un grupo se perdía) y
# lo que faltaba contaba como «test nuevo en rojo». Se compara, por grupo, lo que dijo el resumen con lo que trae su JUnit.
for k in $(seq 1 "$N"); do
  res=$(grep -E "Tests:" "/tmp/shard-$$-$k.log" | tail -1 | grep -oE "[0-9]+ (passed|failed|risky|skipped|incomplete|todos?|warnings?)" | awk '{s+=$1} END {print s+0}')
  jun=$(grep -o "<testcase " "$LOGS/junit-par-$$-$k.xml" 2>/dev/null | wc -l)
  echo "[fctest-par] grupo $k: resumen $res tests, JUnit $jun casos"
  if [ "$res" -gt 0 ] && [ "$jun" -lt $(( res * 95 / 100 )) ]; then
    echo "[fctest-par] JUnit INCOMPLETO en el grupo $k ($jun de $res)"; RC=3
    cp "/tmp/shard-$$-$k.log" "$HOME/pipeline/baselines/incompleto-$DOM-grupo$k-$(date +%m%d%H%M).log" 2>/dev/null
    cp "$LOGS/junit-par-$$-$k.xml" "$HOME/pipeline/baselines/incompleto-$DOM-grupo$k-$(date +%m%d%H%M).xml" 2>/dev/null   # para diagnosticar (A20)
  fi
done
rm -f /tmp/shard-$$-* "$LOGS"/junit-par-$$-*.xml
exit $RC
