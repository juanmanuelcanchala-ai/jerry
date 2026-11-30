#!/usr/bin/env python3
"""Programa la entrada del bot a una reunión a una hora dada: abre el hilo en #reuniones ya y lanza reunion.py a esa hora
(timer de systemd del usuario). Uso: programar.py <url-meet> <AAAA-MM-DD HH:MM:SS en UTC> <título>
26-nov (Jerry sin Discord): el hilo es reunion:<id> en el diario de la Torre; si abrirlo falla, la reunión se programa igual
con el hilo local reunion:<id> (queda en stderr). Una reunión privada (1:1, RR. HH.: es_privada de reunion.py) no lleva su
título al diario (la Torre la ve todo el equipo): ahí dice «Reunión privada»; Discord sigue igual."""
import json, re, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".hermes" / "scripts"))
import fischer_discord as fd


def es_privada(titulo):
    """La regla de reunion.py. Si no se puede cargar, se trata como privada (solo cambia lo que va al diario)."""
    try:
        import importlib.util
        sp = importlib.util.spec_from_file_location("reunion_regla", Path(__file__).resolve().parent / "reunion.py")
        m = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(m)
        return bool(m.es_privada(titulo))
    except Exception:
        return True


url, cuando, titulo = sys.argv[1], sys.argv[2], sys.argv[3]
codigo = re.search(r"[a-z]{3}-[a-z]{4}-[a-z]{3}", url).group(0)
ts = int(datetime.strptime(cuando, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc).timestamp())
rid = datetime.fromtimestamp(ts, timezone.utc).strftime("%m%d-%H%M%S") + "-" + codigo
hilo = f"reunion:{rid}"
try:
    canal = json.loads((Path.home() / "pipeline" / "state" / "discord-channels.json").read_text())["reuniones"]
    salir = ("Para que salga, usa «Sacar a Jerry» en Reuniones de la Torre." if fd.solo_github()
             else "Para que salga, escribe `sal` en este hilo.")
    priv = {}
    if es_privada(titulo):
        priv = {"titulo_diario": "Reunión privada",
                "texto_diario": f"**Reunión privada** ({url}). Entro a las {datetime.fromtimestamp(ts, timezone.utc):%H:%M} UTC "
                                "con la cuenta de Jerry (jerry@funnelchat.com). " + salir}
    _, th = fd.hilo(canal, f"**{titulo}** ({url}). Entro a las <t:{ts}:t> con la cuenta de Jerry (jerry@funnelchat.com). "
                    + salir, f"Reunión: {titulo}", clave=hilo, **priv)
    hilo = th["id"]
except Exception as e:
    print(f"programar: no pude abrir el hilo ({str(e)[:200]}); sigo con el hilo local {hilo}", file=sys.stderr)
try:
    with fd.estado("reuniones") as st:
        st.setdefault("reuniones", {})[rid] = {"thread": hilo, "fuente": url, "user": "1000000000000000304", "at": ts,
                                               "visto": hilo}
except Exception as e:
    print(f"programar: no pude anotarla en reuniones.json: {str(e)[:200]}", file=sys.stderr)
r = subprocess.run(["systemd-run", "--user", "--collect", f"--unit=fischer-reunion-{rid}", f"--on-calendar={cuando} UTC",
                    "--timer-property=AccuracySec=1s", "python3", str(Path.home() / "pipeline" / "reuniones" / "reunion.py"),
                    rid, url, hilo], capture_output=True, text=True)
print(rid, r.returncode, r.stderr.strip())
