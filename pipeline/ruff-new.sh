#!/usr/bin/env bash
# ruff solo sobre lo nuevo: compara violaciones por (archivo, regla) entre HEAD y el merge-base.
# Falla si alguna (archivo, regla) tiene mas violaciones que en la base. La deuda previa no cuenta.
# Uso (desde la raiz del repo): ruff-new.sh <merge-base> <archivos.py...>
set -uo pipefail
MB="$1"; shift
[ $# -eq 0 ] && exit 0
TMP=$(mktemp -d)
# B35 (29-oct, t_1c06ed68): ruff corre desde la raiz y, sin [tool.ruff], `app`/`tests` de nova/backend contaban como terceros
# (I001 falsos). Se suma a `src` (clave de primer nivel; NO lint.src, que no existe en 0.16) la carpeta con pyproject.toml
# mas cercana de cada archivo.
SRC=$(python3 - "$@" <<'SRCPY'
import os, sys
dirs = {"."}
for f in sys.argv[1:]:
    d = os.path.dirname(f)
    while d and d != ".":
        if os.path.exists(os.path.join(d, "pyproject.toml")):
            dirs.add(d)
            break
        d = os.path.dirname(d)
print("src = [" + ", ".join(f'"{x}"' for x in sorted(dirs)) + "]")
SRCPY
)
ruff check --no-cache --config "$SRC" --output-format json "$@" > "$TMP/cur.json" 2>"$TMP/cur.err"
RCC=$?
if [ "$RCC" -gt 1 ]; then echo "[ruff] ruff falló (exit $RCC): $(head -c 400 "$TMP/cur.err")"; rm -rf "$TMP"; exit 2; fi
echo "[]" > "$TMP/base.json"
# 17-nov (plan v3 §4.4): `<rev>:./<ruta>`, relativa a la carpeta actual (en el monorepo los gates corren desde apps/<app>)
for f in "$@"; do
  git cat-file -e "$MB:./$f" 2>/dev/null || continue
  git show "$MB:./$f" | ruff check --no-cache --config "$SRC" --output-format json --stdin-filename "$f" - > "$TMP/b1.json" 2>/dev/null
  python3 - "$TMP/base.json" "$TMP/b1.json" <<'UNIR'
import json, sys
a = json.load(open(sys.argv[1]))
t = open(sys.argv[2]).read().strip()
json.dump(a + (json.loads(t) if t else []), open(sys.argv[1], "w"))
UNIR
done
python3 - "$TMP/cur.json" "$TMP/base.json" "$PWD" "$PWD" <<'PY'
import json, os, sys
from collections import Counter
def load(p, root):
    try:
        d = json.load(open(p))
    except Exception:
        d = []
    return d, Counter((os.path.relpath(x["filename"], root), x["code"]) for x in d)
cur, cc = load(sys.argv[1], sys.argv[3])
_, bc = load(sys.argv[2], sys.argv[4])
new = {k: v - bc.get(k, 0) for k, v in cc.items() if v > bc.get(k, 0)}
print(f"[ruff] {sum(cc.values())} violaciones en los archivos tocados, {sum(bc.values())} ya estaban en la base, {sum(new.values())} nuevas")
for x in cur:
    k = (os.path.relpath(x["filename"], sys.argv[3]), x["code"])
    if k in new:
        print(f'  {k[0]}:{x["location"]["row"]} {x["code"]} {x["message"]}')
sys.exit(1 if new else 0)
PY
RC=$?
rm -rf "$TMP"
exit $RC
