#!/usr/bin/env python3
"""Bandeja al instante (17-nov, Juan: «¿por qué no lo hace apenas le mandan un mensaje? No debería ser por pasadas: apenas
llega un mensaje, darle de una»).

Antes la bandeja (dm_bandeja.py) corría solo dentro de pedidos-watch, cada ~6 min. Este servicio (jerry-bandeja-al-instante,
Restart=always) corre la MISMA pasada (`dm_bandeja.py --pasada`, con su lock no bloqueante: nunca dos a la vez, ni con la del
cron):
- apenas llega algo a WhatsApp: el servicio wacli-jerry reescribe HEARTBEAT con cada evento; se espera DEBOUNCE_S para que
  el mensaje, la foto y el link de una misma persona entren juntos;
- mientras haya trabajo en curso (mensajes sin decidir, decisiones sin mandar, la cola de WhatsApp de Juan, ráfagas o casos
  de grupo abiertos) o durante EN_CURSO_S después del último evento: cada CADA_TRABAJO_S, hasta mandar la respuesta;
- sin actividad, cada CADA_REPOSO_S (los DMs de Discord no avisan).
La espera entre dos envíos de WhatsApp (90-130 s) la sigue poniendo la bandeja: no se toca. Apagar: state/bandeja-al-instante-off
(vuelve a ser solo la del cron). Log: ~/pipeline/logs/bandeja-al-instante.log (solo las pasadas que hicieron algo).
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
HB = HOME / ".local" / "state" / "wacli-jerry" / "HEARTBEAT"
BANDEJA = HOME / ".hermes" / "scripts" / "dm_bandeja.py"
LOG = HOME / "pipeline" / "logs" / "bandeja-al-instante.log"
OFF = STATE / "bandeja-al-instante-off"
DEBOUNCE_S = 6
CADA_TRABAJO_S = 12
EN_CURSO_S = 15 * 60
CADA_REPOSO_S = 60
PASADA_MAX_S = 300
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin",
       "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}


def log(m):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open("a") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + m + "\n")


def marca_hb():
    try:
        st = HB.stat()
        return (st.st_mtime_ns, st.st_size)
    except Exception:
        return None


def leer(f):
    try:
        return json.loads((STATE / f).read_text())
    except Exception:
        return {}


def hay_trabajo():
    d = leer("dm-bandeja.json")
    if d.get("pendientes") or d.get("decisiones") or ((d.get("juan_wa") or {}).get("cola")):
        return True
    g = leer("wa-grupos-estado.json")
    if g.get("rafagas"):
        return True
    ahora = time.time()
    for c in (g.get("casos") or {}).values():
        if isinstance(c, dict) and c.get("estado") != "hecho" and ahora - float(c.get("at") or 0) < 2 * 3600:
            return True
    return False


def pasada():
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(BANDEJA), "--pasada"], capture_output=True, text=True, env=ENV,
                           timeout=PASADA_MAX_S, cwd=str(BANDEJA.parent))
        salida = ((r.stdout or "") + (r.stderr or "")).strip()
        lineas = [l for l in salida.splitlines() if l.strip() and not l.startswith("**")]
        if r.returncode or lineas:
            log(f"pasada ({time.time() - t0:.1f} s, rc={r.returncode}): " + " | ".join(lineas)[:3000])
    except subprocess.TimeoutExpired:
        log(f"pasada cortada a los {PASADA_MAX_S} s")
    except Exception as e:
        log(f"pasada falló: {str(e)[:300]}")
    return time.time()


def main():
    visto, ultimo_evento, ultima = marca_hb(), 0.0, 0.0
    log("arranco")
    while True:
        time.sleep(2)
        if OFF.exists() or (STATE / "dm-bandeja-off").exists():
            time.sleep(10)
            continue
        ahora = time.time()
        hb = marca_hb()
        if hb != visto:
            visto, ultimo_evento = hb, ahora
        nuevo = ultimo_evento > ultima and ahora - ultimo_evento >= DEBOUNCE_S
        en_curso = ahora - ultimo_evento < EN_CURSO_S or hay_trabajo()
        if nuevo or (en_curso and ahora - ultima >= CADA_TRABAJO_S) or ahora - ultima >= CADA_REPOSO_S:
            ultima = time.time()
            pasada()


if __name__ == "__main__":
    main()
