#!/usr/bin/env bash
# Suite backend completa de un dominio fcdev, juzgada contra la linea base del commit base:
# falla solo si hay tests que PASABAN en la base y ahora FALLAN (regresiones). Los fallos previos no cuentan.
# Uso: suite-regression.sh <repo> <base-sha>          (corre HEAD y compara)
#      suite-regression.sh <repo> <base-sha> --baseline (guarda la linea base; el checkout debe estar en la base)
set -uo pipefail
export PATH="$HOME/.local/bin:$PATH"
REPO="$1"; BASE=$(git -C "$1" rev-parse "$2"); MODE="${3:-}"
cd "$REPO" || exit 2
eval "$(python3 "$HOME/pipeline/slot.py" env "$PWD")"
DOM="$FC_DOM"; LR="$DOM"; [ "$FC_SLOT" != 0 ] && LR="$DOM-s$FC_SLOT"
# 17-oct (t_fe4ad2fb): si el runner está calculando una línea base de este dominio (prepare_shared tiene el lock), se espera
# a que termine ANTES de correr: puede ser justo la de esta base, y sin ella la comparación cae a una más vieja.
# Nunca en --baseline: lo llama prepare_shared con el lock tomado.
if [ "$MODE" != "--baseline" ] && [ ! -f "$HOME/pipeline/baselines/$DOM-$BASE.tsv" ]; then
  exec {BLF}>"$HOME/pipeline/state/baseline-$DOM.lock"; flock -w 7200 "$BLF"; exec {BLF}>&-
fi
# Como mucho SUITE_MAX suites completas a la vez en el VPS (4 vCPU): cada una ya corre en 3 grupos paralelos
TURBO=0; [ -f "$HOME/pipeline/state/cpu-turbo" ] && TURBO=1   # créditos de CPU de sobra (creditos.py)
SUITE_MAX="${SUITE_MAX:-$([ $TURBO = 1 ] && echo 3 || echo 2)}"; SUITE_LOAD_MAX="${SUITE_LOAD_MAX:-$([ $TURBO = 1 ] && echo 11 || echo 5)}"
SEM=""; while [ -z "$SEM" ]; do for i in $(seq 1 "${SUITE_MAX:-2}"); do
  exec {SFD}>"$HOME/pipeline/state/suite-sem-$i.lock"; if flock -n "$SFD"; then SEM=$i; break; fi; exec {SFD}>&-; done
  [ -z "$SEM" ] && sleep 20; done
# y si el VPS ya está cargado (load de 1 min > 5: Hostinger cobra créditos de CPU por encima de 4,8 vCPU sostenidas), espera antes de arrancar
while [ "$(cut -d. -f1 /proc/loadavg)" -gt "${SUITE_LOAD_MAX:-5}" ]; do sleep 30; done
# modo ahorro de créditos de CPU (creditos.py): la suite espera a que se recuperen
while [ -f "$HOME/pipeline/state/cpu-ahorro" ]; do sleep 60; done
CACHE="$HOME/pipeline/baselines"; mkdir -p "$CACHE"
J="back/storage/logs/junit-$$.xml"
# Bases de test con el esquema EXACTO de las migraciones de este checkout (base o rama): sin esto, una base de test
# vieja hace fallar tests que llegaron desde main y aparecen como regresiones falsas.
"$HOME/pipeline/testdb-sync.sh" "$DOM" || { echo "no pude preparar las bases de test de $DOM"; exit 2; }
# Grupos paralelos solo donde las bases de test estan aisladas por grupo (conversations); el resto en serie
SHARDS_DEF=1; [ "$DOM" = conversations ] && SHARDS_DEF=2   # 2 grupos (créditos de CPU de Hostinger: base 60% = 4,8 vCPU)
# 21-oct (auditoría de Horacio, mejora 8): con los créditos al máximo (cpu-turbo, 34560 = 100%) el uso real era 3,1-3,8 vCPU de
# 4,8 y los créditos que se ganaban se perdían. Con turbo: 3 grupos en conversations (bases <db>_p3, las arma fctest-par) y 2 en
# communities (sqlite :memory:, se aísla sin costo). Sin turbo, como antes; creditos.py pone cpu-ahorro si el saldo baja.
if [ $TURBO = 1 ]; then
  # 21-oct (tarde): communities vuelve a 1 grupo. Sus tests declaran helpers globales en un archivo y los usan en otros
  # (Call to undefined function al repartir): 15 y 22 regresiones falsas en #532 y #1405. conversations sigue con 3.
  # 21-oct (noche): conversations vuelve a 2. Los grupos comparten las bases _testing (los tests escriben en las bases sin
  # sufijo; RestoresSchemaSnapshot lo dice) y con 3 los down()/up() de migraciones de un grupo rompían a los otros:
  # 202 rojos en vez de 82 (21-oct 08:49). Con turbo no se agregan grupos hasta aislar de verdad las bases.
  :
fi
# 29-oct (B41): en accounts, #1370 dejó dos archivos de test que declaran la misma función global (wccOwner) y la suite
# completa muere al cargarlos («Cannot redeclare», JUnit vacío): ninguna línea base ni rama con main arrancaba. Mientras haya
# funciones globales repetidas en tests/, la corrida serial usa una copia de phpunit.xml que excluye los archivos de test
# repetidos (deja el primero), igual en la base que en la rama: no aparecen regresiones falsas. Se apaga sola cuando main
# lo arregla. La copia va en back/ (mismas rutas relativas) y .git/info/exclude la ignora, así nadie la commitea.
CONF=(); DEDUPF=""
if [ "$DOM" = accounts ] && [ -f back/phpunit.xml ] && [ "${FCTEST_SHARDS:-$SHARDS_DEF}" -le 1 ]; then
  DEDUPF="back/phpunit.fcdedup-$$.xml"
  EXC=$(python3 - back "$DEDUPF" <<'PY'
import re, sys, pathlib, xml.etree.ElementTree as ET
root, out = pathlib.Path(sys.argv[1]), sys.argv[2]
decl = {}
for f in sorted((root / "tests").rglob("*.php")):
    txt = f.read_text(errors="replace")
    ns = re.search(r"(?m)^namespace\s+([^;\s]+)\s*;", txt)
    for m in re.finditer(r"(?m)^function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(", txt):
        key = ((ns.group(1) + "\\") if ns else "") + m.group(1)
        decl.setdefault(key.lower(), set()).add(f.relative_to(root).as_posix())
excl = set()
for fs in decl.values():
    if len(fs) < 2:
        continue
    tests = sorted(x for x in fs if x.endswith("Test.php"))
    excl.update(tests if len(tests) < len(fs) else tests[1:])   # un helper que no es test se queda siempre
if not excl:
    sys.exit(0)
ET.register_namespace("xsi", "http://www.w3.org/2001/XMLSchema-instance")
tree = ET.parse(root / "phpunit.xml")
for ts in tree.getroot().iter("testsuite"):
    for x in sorted(excl):
        e = ET.SubElement(ts, "exclude"); e.text = x
tree.write(out, encoding="UTF-8", xml_declaration=True)
print(" ".join(sorted(excl)))
PY
)
  if [ -n "$EXC" ] && [ -s "$DEDUPF" ]; then
    CONF=(--configuration "$(basename "$DEDUPF")")
    X="$(git rev-parse --git-common-dir)/info/exclude"; grep -qx 'back/phpunit.fcdedup-*.xml' "$X" 2>/dev/null || echo 'back/phpunit.fcdedup-*.xml' >> "$X"
    trap 'rm -f "$DEDUPF"' EXIT
    echo "[suite] funciones globales repetidas en tests/ (B41): excluyo de la corrida completa $EXC" >&2
  else
    rm -f "$DEDUPF"; DEDUPF=""
  fi
fi
# En paralelo por grupos con bases propias (FCTEST_SHARDS=1 vuelve a la corrida serial)
if [ "${FCTEST_SHARDS:-$SHARDS_DEF}" -gt 1 ]; then
  "$HOME/pipeline/fctest-par.sh" "$DOM" "${FCTEST_SHARDS:-$SHARDS_DEF}" "$J" > "$CACHE/last-run-$LR.log" 2>&1
else
  fctest "$DOM" "${CONF[@]}" --log-junit "/var/www/storage/logs/junit-$$.xml" > "$CACHE/last-run-$LR.log" 2>&1
fi
[ -n "$DEDUPF" ] && rm -f "$DEDUPF"
python3 - "$J" > "$CACHE/run-$$.tsv" <<'EOF'
import sys, xml.etree.ElementTree as ET
for tc in ET.parse(sys.argv[1]).iter("testcase"):
    bad = tc.find("failure") is not None or tc.find("error") is not None
    print(f'{"FAIL" if bad else "PASS"}\t{tc.get("classname") or tc.get("file")}::{tc.get("name")}')
EOF
rm -f "$J"
if [ "$MODE" = "--baseline" ]; then
  # 18-oct (lección A20): una línea base con un grupo incompleto se guarda IGUAL (si no, conversations se queda sin ninguna y
  # nada se puede comparar), pero queda anotada y el JUnit guardado en baselines/incompleto-* para encontrar la causa
  if grep -q "JUnit INCOMPLETO" "$CACHE/last-run-$LR.log" 2>/dev/null; then
    grep "fctest-par\]" "$CACHE/last-run-$LR.log"
    echo "$(date +%F_%T) $DOM@${BASE:0:9} $(grep -c . "$CACHE/run-$$.tsv") tests" >> "$CACHE/incompletas.log"
    echo "ATENCIÓN: linea base $DOM@${BASE:0:9} INCOMPLETA (ver baselines/incompleto-*): se guarda igual"
  fi
  # 22-oct: una línea base calculada con el entorno roto (vendor 0.7.1 contra lock 0.8.0: todo test HTTP en 500) se guardaba
  # igual, con 6-8 mil rojos, y desde ahí esos rojos «ya fallaban»: dos PRs pasaron con verde falso. Si los rojos se disparan
  # contra la última línea base buena del dominio, se guarda aparte (sospechosa-*) y se avisa: el pipeline la recalcula.
  NFAIL=$(grep -c ^FAIL "$CACHE/run-$$.tsv"); PREV=""; PFAIL=0
  for f in $(ls -t "$CACHE/$DOM"-*.tsv 2>/dev/null); do
    s=$(basename "$f" .tsv); s=${s#"$DOM"-}; [[ "$s" =~ ^[0-9a-f]{40} ]] || continue
    PREV="$f"; PFAIL=$(grep -c ^FAIL "$f"); break
  done
  LIM=$(( PFAIL * 4 > 400 ? PFAIL * 4 : 400 ))
  if [ -n "$PREV" ] && [ "$NFAIL" -gt "$LIM" ]; then
    mv "$CACHE/run-$$.tsv" "$CACHE/sospechosa-$DOM-$BASE.tsv"
    MSG="⚠️ Línea base de $DOM@${BASE:0:9} descartada: $NFAIL rojos contra $PFAIL de la anterior ($(basename "$PREV" .tsv | tail -c 41 | head -c 9)). Suele ser entorno (vendor desalineado con composer.lock, base de test vieja). Quedó en baselines/sospechosa-*; se recalcula en la próxima tarea."
    echo "$MSG"
    python3 -c "import json,sys; sys.path.insert(0,'$HOME/.hermes/scripts'); import fischer_discord as fd; fd.post(json.load(open('$HOME/pipeline/state/discord-channels.json'))['infra'], sys.argv[1])" "$MSG" 2>/dev/null
    exit 4
  fi
  if grep -q "JUnit INCOMPLETO" "$CACHE/last-run-$LR.log" 2>/dev/null; then
    python3 -c "import json,sys; sys.path.insert(0,'$HOME/.hermes/scripts'); import fischer_discord as fd; fd.post(json.load(open('$HOME/pipeline/state/discord-channels.json'))['infra'], sys.argv[1])" "⚠️ Línea base de $DOM@${BASE:0:9} INCOMPLETA ($(grep -c . "$CACHE/run-$$.tsv") tests): los tests que faltan cuentan como nuevos y pueden dar regresiones falsas. Ver baselines/incompleto-*." 2>/dev/null
  fi
  mv "$CACHE/run-$$.tsv" "$CACHE/$DOM-$BASE.tsv"
  echo "linea base $DOM@${BASE:0:9}: $(grep -c ^PASS "$CACHE/$DOM-$BASE.tsv") pasan, $NFAIL fallan"
  exit 0
fi
B="$CACHE/$DOM-$BASE.tsv"
# 17-oct (t_fe4ad2fb): una rama vieja trae como base su merge-base, que casi nunca tiene línea base cacheada, y la suite
# completa (hasta 80 min) se tiraba con exit 3. Si no hay línea base exacta, se usa la más nueva que la rama ya contiene
# (es la más cercana a HEAD: menos cambios de main en el medio). Los falsos positivos que queden los filtra
# regresion_conocida.py (la misma falla en otra rama = conocida).
if [ ! -f "$B" ]; then
  MEJOR=""; MEJOR_T=0
  for f in "$CACHE/$DOM"-*.tsv; do
    s=$(basename "$f" .tsv); s=${s#"$DOM"-}
    [[ "$s" =~ ^[0-9a-f]{40}$ ]] || continue
    git merge-base --is-ancestor "$s" HEAD 2>/dev/null || continue
    ts=$(git log -1 --format=%ct "$s" 2>/dev/null || echo 0)
    [ "$ts" -gt "$MEJOR_T" ] && { MEJOR="$f"; MEJOR_T=$ts; }
  done
  if [ -n "$MEJOR" ]; then
    s=$(basename "$MEJOR" .tsv); s=${s#"$DOM"-}
    echo "sin linea base para ${BASE:0:9}: comparo contra ${s:0:9}, la más nueva que la rama ya contiene"
    B="$MEJOR"
  else
    echo "sin linea base para ${BASE:0:9} ni ninguna que la rama contenga: corre primero --baseline en ese commit"; grep -c ^FAIL "$CACHE/run-$$.tsv"; exit 3
  fi
fi
NEWFAIL=$(comm -12 <(grep ^PASS "$B" | cut -f2 | sort) <(grep ^FAIL "$CACHE/run-$$.tsv" | cut -f2 | sort))
# Regresiones que dependen del ORDEN: hay tests que corren el down()/up() de una migración y dejan la base de test sin
# columnas de migraciones posteriores (el DDL no se deshace con la transacción). Según cómo caen los archivos en los grupos,
# otros tests fallan después. Antes de culpar al cambio: bases de test reconstruidas y esas clases otra vez, solas.
if [ -n "$NEWFAIL" ] && [ "${SUITE_AISLAR:-1}" = 1 ]; then
  echo "[aislar] $(echo "$NEWFAIL" | grep -c .) regresiones: las vuelvo a correr solas con bases de test recién reconstruidas"
  "$HOME/pipeline/testdb-sync.sh" "$DOM" --force > /dev/null
  mapfile -t FILES < <(echo "$NEWFAIL" | sed -E 's/::.*//' | sort -u | sed -E 's#^Tests\.#tests/#; s#\.#/#g; s#$#.php#' \
                       | while read -r f; do [ -f "back/$f" ] && echo "$f"; done)
  if [ ${#FILES[@]} -gt 0 ]; then
    JA="back/storage/logs/junit-aislar-$$.xml"
    fctest "$DOM" --log-junit "/var/www/storage/logs/junit-aislar-$$.xml" "${FILES[@]}" > "$CACHE/aislar-$LR.log" 2>&1
    if [ -s "$JA" ]; then
      SIGUEN=$(python3 - "$JA" <<'EOF'
import sys, xml.etree.ElementTree as ET
for tc in ET.parse(sys.argv[1]).iter("testcase"):
    if tc.find("failure") is not None or tc.find("error") is not None:
        print(f'{tc.get("classname") or tc.get("file")}::{tc.get("name")}')
EOF
)
      ANTES=$(echo "$NEWFAIL" | grep -c .)
      NEWFAIL=$(comm -12 <(echo "$NEWFAIL" | sort) <(echo "$SIGUEN" | sort))
      echo "[aislar] $ANTES -> $(echo -n "$NEWFAIL" | grep -c .) (las demás pasan solas: fallaban por el orden de la suite, no por el cambio)"
      rm -f "$JA"
    else
      echo "[aislar] no hubo resultado de la corrida aislada; cuento las regresiones tal cual"
    fi
  fi
fi
if [ -n "$NEWFAIL" ]; then   # la misma "regresión" en otra rama del repo (48 h) = entorno o main, no este cambio (17-oct)
  RAMA=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo "?")
  NEWFAIL=$(echo "$NEWFAIL" | python3 "$HOME/pipeline/regresion_conocida.py" "$DOM" "$RAMA")
fi
FIXED=$(comm -12 <(grep ^FAIL "$B" | cut -f2 | sort) <(grep ^PASS "$CACHE/run-$$.tsv" | cut -f2 | sort) | wc -l)
echo "suite: $(grep -c ^PASS "$CACHE/run-$$.tsv") pasan, $(grep -c ^FAIL "$CACHE/run-$$.tsv") fallan | regresiones: $(echo -n "$NEWFAIL" | grep -c . ) | arreglados vs base: $FIXED"
rm -f "$CACHE/run-$$.tsv"
if [ -n "$NEWFAIL" ]; then echo "REGRESIONES (pasaban en la base):"; echo "$NEWFAIL" | head -40; exit 1; fi
exit 0
