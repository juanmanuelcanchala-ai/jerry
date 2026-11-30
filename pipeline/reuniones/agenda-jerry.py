#!/home/hermes/pipeline/reuniones/.venv/bin/python
"""Agenda de Jerry (17-nov, Juan: «haz que Jerry se sume a las reuniones de Google Meet»).

Cada 10 min (timer fischer-agenda-jerry) lee el calendario de jerry@funnelchat.com con su sesión de Google
(~/.hermes/meet-sesion-jerry.json, solo cookies), y por cada reunión con link de Meet que empiece en las próximas 3 h
(o que haya empezado hace menos de 20 min) programa la entrada del bot con programar.py: abre el hilo en #reuniones y
entra a la hora. Así basta con invitar a jerry@funnelchat.com a la reunión.

- No entra a las reuniones que Jerry rechazó ni a las canceladas.
- Cada reunión (UID + hora de inicio) se programa una sola vez (state/agenda-jerry.json).
- Si la sesión venció, avisa en #reuniones como mucho una vez por día y no hace nada más.
- Interruptor: state/agenda-jerry-off.
Uso: agenda-jerry.py [--seco]   (--seco: solo muestra qué programaría)
"""
import io
import json
import re
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import icalendar
import recurring_ical_events

HOME = Path.home()
STATE = HOME / "pipeline" / "state"
ESTADO = STATE / "agenda-jerry.json"
SESION = HOME / ".hermes" / "meet-sesion-jerry.json"
PROGRAMAR = HOME / "pipeline" / "reuniones" / "programar.py"
CUENTA = "jerry@funnelchat.com"
MEET_RE = re.compile(r"https://meet\.google\.com/[a-z]{3}-[a-z]{4}-[a-z]{3}")
ADELANTE = timedelta(hours=3)
TARDE = timedelta(minutes=20)  # si la reunión empezó hace menos que esto, igual entra
SECO = "--seco" in sys.argv
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + msg, flush=True)


def leer_estado():
    try:
        return json.loads(ESTADO.read_text())
    except Exception:
        return {"programadas": {}, "aviso_sesion": 0}


def guardar_estado(st):
    if SECO:
        return
    corte = time.time() - 14 * 86400
    st["programadas"] = {k: v for k, v in st["programadas"].items() if v.get("inicio", 0) > corte}
    tmp = ESTADO.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    tmp.replace(ESTADO)


def avisar(texto):
    if SECO:
        log(f"[seco] avisaría en #reuniones: {texto}")
        return
    try:
        import fischer_discord as fd

        canal = json.loads((STATE / "discord-channels.json").read_text())["reuniones"]
        # 26-nov (Jerry sin Discord): por fd.post, que lo deja también en el diario de la Torre (p2: hay que hacer algo)
        fd.post(canal, texto, severidad="p2")
    except Exception as e:
        log(f"no pude avisar en #reuniones: {e}")


def cookie_header():
    d = json.loads(SESION.read_text())
    partes = []
    for c in d.get("cookies") or []:
        dom = (c.get("domain") or "").lstrip(".")
        if dom in ("google.com", "calendar.google.com") and (c.get("path") or "/") == "/":
            partes.append(f"{c['name']}={c['value']}")
    return "; ".join(partes)


def bajar_ics():
    """Devuelve la lista de textos .ics del calendario de Jerry, o None si la sesión no sirve."""
    req = urllib.request.Request(
        "https://calendar.google.com/calendar/exporticalzip",
        headers={
            "Cookie": cookie_header(),
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as r:
        cuerpo = r.read()
    if not cuerpo.startswith(b"PK"):
        return None  # una página de login: la sesión venció
    z = zipfile.ZipFile(io.BytesIO(cuerpo))
    return [z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".ics")]


def link_meet(ev):
    for campo in ("X-GOOGLE-CONFERENCE", "LOCATION", "DESCRIPTION"):
        m = MEET_RE.search(str(ev.get(campo) or ""))
        if m:
            return m.group(0)
    return None


def jerry_rechazo(ev):
    att = ev.get("ATTENDEE")
    for a in att if isinstance(att, list) else ([att] if att else []):
        if str(a).lower().endswith(CUENTA) and str(a.params.get("PARTSTAT", "")).upper() == "DECLINED":
            return True
    return False


def a_utc(x):
    if isinstance(x, datetime):
        return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    return None  # evento de día entero: no es una reunión


def main():
    if (STATE / "agenda-jerry-off").exists():
        return
    if not SESION.exists():
        log("todavía no hay sesión de Jerry (~/.hermes/meet-sesion-jerry.json): no hago nada")
        return
    st = leer_estado()
    try:
        ics = bajar_ics()
    except Exception as e:
        log(f"no pude leer el calendario: {e}")
        return
    if ics is None:
        log("la sesión de Google de Jerry venció o no sirve para el calendario")
        if time.time() - st.get("aviso_sesion", 0) > 86400:
            avisar("⚠️ La sesión de Google de Jerry (jerry@funnelchat.com) venció: no puedo leer su calendario ni entrar a las "
                   "reuniones. Juan: hay que volver a iniciar sesión con `meet-login-jerry.js`.")
            st["aviso_sesion"] = time.time()
            guardar_estado(st)
        return
    ahora = datetime.now(timezone.utc)
    vistos = 0
    for texto in ics:
        cal = icalendar.Calendar.from_ical(texto)
        for ev in recurring_ical_events.of(cal).between(ahora - TARDE, ahora + ADELANTE):
            inicio, fin = a_utc(ev.get("DTSTART").dt), a_utc(ev.get("DTEND").dt if ev.get("DTEND") else None)
            url = link_meet(ev)
            if not inicio or not url or str(ev.get("STATUS", "")).upper() == "CANCELLED" or jerry_rechazo(ev):
                continue
            if fin and fin <= ahora:
                continue
            vistos += 1
            clave = f"{ev.get('UID')}|{inicio.isoformat()}"
            if clave in st["programadas"]:
                continue
            titulo = str(ev.get("SUMMARY") or "Reunión")[:120]
            cuando = max(inicio - timedelta(minutes=1), ahora + timedelta(seconds=30))
            cuando_txt = cuando.strftime("%Y-%m-%d %H:%M:%S")
            if SECO:
                log(f"[seco] programaría «{titulo}» {url} para {cuando_txt} UTC")
                continue
            r = subprocess.run(["python3", str(PROGRAMAR), url, cuando_txt, titulo], capture_output=True, text=True, timeout=120)
            if r.returncode:
                log(f"no pude programar «{titulo}»: {(r.stderr or r.stdout)[-300:]}")
                continue
            st["programadas"][clave] = {"titulo": titulo, "url": url, "inicio": inicio.timestamp(), "rid": r.stdout.strip()[:80]}
            log(f"programé «{titulo}» ({url}) para {cuando_txt} UTC: {r.stdout.strip()[:80]}")
    guardar_estado(st)
    log(f"calendario leído: {len(ics)} calendario(s), {vistos} reunión(es) con Meet en las próximas 3 h")


if __name__ == "__main__":
    main()
