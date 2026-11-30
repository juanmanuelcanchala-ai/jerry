#!/usr/bin/env bash
# Instala una versión nueva de un archivo del pipeline SIN que el control de integridad la revierta: registra su huella
# en state/integridad/permitidos.json (el runner acepta esos cambios) y la mueve de forma atómica.
# Uso: operador-instala.sh <archivo-nuevo> <destino>   (lo usa el operador humano/Claude, nunca el programador del pipeline)
set -euo pipefail
src="$1"; dst="$(realpath -m "$2")"
rel="${dst#$HOME/}"
# 18-nov (modo operador por WhatsApp): desde un encargo solo instala uno en modo operador (modo_operador() de encargo.py).
# El encargo se reconoce por la variable JERRY_ENCARGO (aunque esté vacía) o por la unidad jerry-encargo-<id> de su cgroup;
# si las dos dicen algo distinto, no. Es un freno para errores honestos, no una frontera (todo corre como hermes).
cg_id="$(grep -o 'jerry-encargo-[A-Za-z0-9._-]*\.service' /proc/self/cgroup 2>/dev/null | head -1 | sed 's/^jerry-encargo-//; s/\.service$//')" || cg_id=""
if [ -n "${JERRY_ENCARGO+x}" ] || [ -n "$cg_id" ]; then
  enc="${JERRY_ENCARGO:-$cg_id}"
  if [ -n "$cg_id" ] && [ "$enc" != "$cg_id" ]; then
    echo "NO instalado: JERRY_ENCARGO no coincide con el encargo de este proceso" >&2; exit 1
  fi
  if ! python3 - "$enc" <<'PY'
import importlib.util, json, re, sys
from pathlib import Path
e = sys.argv[1]
if not e or re.sub(r"[^A-Za-z0-9._-]", "", e) != e:
    sys.exit(1)
try:
    st = json.loads((Path.home() / "encargos" / e / "estado.json").read_text())
    sp = importlib.util.spec_from_file_location("encargo_chk", Path.home() / "pipeline" / "encargo.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
except Exception:
    sys.exit(1)
sys.exit(0 if st.get("id") == e and m.modo_operador(st) else 1)
PY
  then
    echo "NO instalado: el encargo ${enc:-?} no es de Juan en modo operador (solo así se cambia a Jerry)" >&2
    exit 1
  fi
fi
# 18-nov (revisión): un solo instalador a la vez, y con BASE_SHA1 (o 3.er argumento) no se pisa un vivo que cambió desde
# que se copió (dos encargos sobre el mismo archivo, o una propuesta vieja que se instala con «dale»)
mkdir -p "$HOME/pipeline/state/integridad"
exec 8>"$HOME/pipeline/state/integridad/instala.lock"
flock -w 120 8 || { echo "NO instalado: otra instalación sigue en curso" >&2; exit 1; }
base="${3:-${BASE_SHA1:-}}"
if [ -n "$base" ] && [ -e "$dst" ] && [ "$(sha1sum "$dst" | cut -d' ' -f1)" != "$base" ]; then
  echo "NO instalado: $rel cambió desde tu copia (sha1 base $base, vivo $(sha1sum "$dst" | cut -c1-12)): rehaz el cambio sobre el vivo" >&2
  exit 1
fi
# 19-oct (Evaluador): el Auditor, el Gatekeeper y la política de riesgo se instalan solo si el set de evaluación no encuentra
# un caso conocido que empeore. FORZAR=1 lo saltea (decisión explícita del operador).
case "$rel" in
  pipeline/auditor.py) eval_tipo=auditor ;;
  pipeline/gatekeeper.py) eval_tipo=gatekeeper ;;
  pipeline/risk-policy.yml) eval_tipo=politica ;;
  *) eval_tipo= ;;
esac
if [ -n "$eval_tipo" ] && [ -z "${FORZAR:-}" ] && ! python3 "$HOME/pipeline/evaluador.py" "$eval_tipo" "$src"; then
  echo "NO instalado: el set de evaluación dice que $rel empeora un caso conocido o no pudo correr (FORZAR=1 para instalar igual)" >&2
  exit 1
fi
h=$(sha1sum "$src" | cut -d" " -f1)
P="$HOME/pipeline/state/integridad/permitidos.json"; mkdir -p "$(dirname "$P")"
python3 - "$P" "$rel" "$h" <<'PY'
import json, sys
from pathlib import Path
p, rel, h = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
d = json.loads(p.read_text()) if p.exists() else {}
d[rel] = (d.get(rel) or [])[-4:] + [h]
t = p.with_suffix(".tmp"); t.write_text(json.dumps(d, indent=1)); t.replace(p)
PY
# 6-nov (B87): la fecha se calcula una vez (antes eran dos `date`: con el minuto cambiando entre una y otra se perdía el +x o
# se pisaba un respaldo), y junto al archivo quedan solo los RESPALDOS_JUNTO más nuevos: los demás van a
# ~/pipeline/archivo-bak/<carpeta>/ (había 104 respaldos de kiro-runner.py al lado del vivo). Los .bak no entran en la foto de
# integridad, así que moverlos no dispara nada.
ts=$(date +%m%d%H%M%S)
if [ -e "$dst" ]; then
  cp -p "$dst" "$dst.bak-$ts"
  cp "$src" "$dst.tmp-op"; chmod --reference="$dst" "$dst.tmp-op"
else
  cp "$src" "$dst.tmp-op"
  if [ -x "$src" ] || [[ "$dst" == *.sh ]]; then chmod 755 "$dst.tmp-op"; fi   # 18-nov (revisión): un .sh nuevo, ejecutable
fi
mv "$dst.tmp-op" "$dst"
arch="$HOME/pipeline/archivo-bak/$(basename "$(dirname "$dst")")"
{ ls -1t "$dst".bak-* 2>/dev/null || true; } | tail -n +$(( ${RESPALDOS_JUNTO:-3} + 1 )) | while read -r v; do
  mkdir -p "$arch" && mv -n "$v" "$arch/" 2>/dev/null && touch -h "$arch/$(basename "$v")"   # la papelera cuenta desde hoy
done
mkdir -p "$HOME/pipeline/logs"
echo "$(date -u '+%F %T') ${JERRY_ENCARGO:-operador} $rel $h" >> "$HOME/pipeline/logs/operador-instala.log"
echo "instalado $rel ($h), registrado como cambio del operador"
