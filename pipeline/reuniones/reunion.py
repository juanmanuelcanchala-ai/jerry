#!/usr/bin/env python3
"""Una reunión de punta a punta (lo lanza pedidos-watch con systemd-run, en segundo plano):
1. Si la fuente es un link de Meet: entra con meet-bot.js dentro de Xvfb y cuenta en el hilo cada paso (pedí entrar,
   entré, salí). Si es un archivo: audio/video se transcribe; .txt/.vtt/.srt/.md/.docx se toma como transcripción.
2. Transcribe (transcribir.py) y sube transcripcion.txt al hilo.
3. Junta el contexto (roadmap de Notion + issues abiertos) y crea la tarjeta [reunion] para el runner: el PO saca
   los requerimientos y cada uno va a #specs-fischer para el ✅ de Juan. La tarjeta queda autorizada (corre con el freno).
   Desde el 18-nov, con el tablero de la Torre prendido (sin state/requerimientos-off), van al tablero de requerimientos y
   los decide Ana (requerimientos.py los toma de requerimientos.json; el runner ya no los manda a #specs-fischer).

18-nov (Juan: «haz que el hermes también vea las transcripciones de las llamadas de las reuniones»): si la fuente son las
notas de Gemini (notas-gemini.txt, de correo-jerry.py), se baja la transcripción completa de la pestaña «Transcripción» del
documento de notas con la sesión propia de Jerry (notas_doc.py, solo lectura). transcripcion.txt queda con las notas arriba y
la transcripción completa abajo (el PO lee las dos); notas-gemini.txt no se toca. Sin sesión de Jerry, sin pestaña de
transcripción o con un error, todo sigue como antes: transcripcion.txt = las notas. En fuente.json queda de dónde salió
(gemini · transcripcion · bot), el título y la fecha de la reunión, sin el texto.
Las reuniones 1:1 o de RR. HH. (por el título: PRIVADA_RE) no se procesan: ni transcripción ni PO, porque el tablero lo ve
todo @funnelchat.com (lo mismo que hace notion-read con las 1:1 y las ausencias). Queda omitida.json y se avisa en el hilo.
Para procesar una igual: REUNION_FORZAR=1 reunion.py <id> <archivo> <hilo>.
28-nov (Juan: «apenas alguien arranque a presentar jerry tiene que ver lo que está haciendo»): en un Meet, el bot
guarda la pantalla compartida cada vez que cambia, ojo.py la describe y las descripciones entran a transcripcion.txt
como líneas PANTALLA, en su minuto (ver intercalar_pantalla). Las imágenes se borran al transcribir.
Uso: reunion.py <id> <url-meet|archivo> <hilo>   (hilo: id de Discord o local, p. ej. reunion:<id>)"""
import json, os, re, shutil, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
import fischer_discord as fd  # noqa: E402
import notion_ro as nro  # noqa: E402

AQUI = Path(__file__).resolve().parent
STATE = HOME / "pipeline" / "state"
TEXTO = (".txt", ".vtt", ".srt", ".md", ".docx")
REPOS = ("conversations", "accounts", "communities", "nova", "super-agents")
ENV = {**os.environ, "HOME": str(HOME), "PATH": f"{HOME}/.local/bin:/usr/local/bin:/usr/bin:/bin"}


def _post(hilo, texto):
    """26-nov (Jerry sin Discord): avisar en el hilo de la reunión (Discord y/o el diario de la Torre, según la bandera) nunca
    frena la reunión: si falla, queda en el log de la unidad (journalctl --user -u fischer-reunion-<id>)."""
    try:
        return fd.post(hilo, texto)
    except Exception as e:
        print(f"reunion: no pude avisar en el hilo {hilo}: {str(e)[:200]}", file=sys.stderr, flush=True)


def _post_file(hilo, archivo, texto=""):
    try:
        return fd.post_file(hilo, archivo, texto)
    except Exception as e:
        print(f"reunion: no pude subir {Path(archivo).name} al hilo {hilo}: {str(e)[:200]}", file=sys.stderr, flush=True)


def _como_salir():
    try:
        if fd.solo_github():
            return "Para que salga, usa «Sacar a Jerry» en Reuniones de la Torre."
    except Exception:
        pass
    return "Para que salga, escribe `sal` en este hilo."


def docx_a_texto(f, out):
    import zipfile
    xml = zipfile.ZipFile(f).read("word/document.xml").decode("utf-8", "ignore")
    out.write_text(re.sub(r"<[^>]+>", "", re.sub(r"</w:p>", "\n", xml)))


# ---- 18-nov: transcripción completa de las notas de Gemini, fuente.json y reuniones privadas
MESES = {"ene": 1, "feb": 2, "mar": 3, "abr": 4, "may": 5, "jun": 6, "jul": 7, "ago": 8, "sep": 9, "set": 9, "oct": 10,
         "nov": 11, "dic": 12, "jan": 1, "apr": 4, "aug": 8, "dec": 12}
# Se compara sin tildes y en minúsculas: «1:1», «1 a 1», «uno a uno», RR. HH., nómina, sueldos, desempeño, despidos,
# entrevistas de trabajo. A propósito NO entran «personal», «médicos» ni «entrevista» sola: hay clientes del sector salud y
# entrevistas con clientes que sí traen requerimientos.
PRIVADA_RE = re.compile(r"(\b1\s?(:|a|-|x|on)\s?1\b|\bone[\s-]on[\s-]one\b|\buno a uno\b|\bcara a cara\b|\brr\.?\s?hh\b|"
                        r"\brecursos humanos\b|\bhr\b|\btalento humano\b|\bnomina\b|\bsalari|\bsueldo|\bdesempeno\b|"
                        r"\bfeedback (personal|individual)\b|\bevaluacion (personal|individual|de desempeno)\b|\bdespido|"
                        r"\brenuncia|\bentrevista (de trabajo|laboral|tecnica)\b|\bcandidat[oa]s?\b|\bseleccion de personal\b|"
                        r"\bincapacidad\b)")
ESPERAS_TRANSCRIPCION = (90, 180)   # si el documento todavía no tiene la pestaña, se vuelve a mirar (Meet a veces tarda)


def _sin_tildes(s):
    import unicodedata
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def es_privada(titulo):
    return bool(titulo) and bool(PRIVADA_RE.search(_sin_tildes(titulo)))


def datos_notas(texto):
    """(título, fecha ISO o None, link del documento o None) de la cabecera que escribe correo-jerry.py:
    «Notas de Gemini de la reunión «T» (17 nov 2026). …» y «Documento: https://docs.google.com/document/d/…»."""
    m = re.search(r"^Notas de Gemini de la reunión «(.+?)» \(([^)]*)\)", texto or "", re.M)
    titulo, fecha_txt = (m.group(1), m.group(2)) if m else (None, "")
    fecha = None
    f = re.search(r"(\d{1,2})\s+([A-Za-z]{3})[a-z]*\.?\s+(\d{4})", _sin_tildes(fecha_txt))
    if f and f.group(2)[:3] in MESES:
        fecha = f"{int(f.group(3)):04d}-{MESES[f.group(2)[:3]]:02d}-{int(f.group(1)):02d}"
    doc = re.search(r"^Documento: (https://docs\.google\.com/document/d/[A-Za-z0-9_-]+)", texto or "", re.M)
    return titulo, fecha, doc.group(1) if doc else None


def guardar_fuente(d, **datos):
    """fuente.json: de dónde salió la transcripción (gemini · transcripcion · bot), título y fecha. Sin texto de la reunión."""
    f = d / "fuente.json"
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(datos, ensure_ascii=False, indent=1))
    tmp.replace(f)


def omitir(d, hilo, titulo):
    (d / "omitida.json").write_text(json.dumps({"motivo": "privada", "titulo": titulo, "at": int(time.time())}, ensure_ascii=False))
    _post(hilo, "No proceso esta reunión: por el título parece una 1:1 o de RR. HH. (no bajo la transcripción ni saco "
                  "requerimientos; el tablero de la Torre lo ve todo el equipo). Si sí tiene requerimientos de producto, el "
                  "operador la puede lanzar con REUNION_FORZAR=1.")


def transcripcion_de_notas(d, notas_f, doc, espera=None, bajar=None):
    """transcripcion.txt a partir de las notas de Gemini: con la transcripción completa del documento si se pudo bajar
    (notas arriba, transcripción abajo), y si no, las notas solas (lo de antes). -> info de notas_doc (sin el texto)."""
    notas = notas_f.read_text()
    espera = espera or time.sleep
    info = {"estado": "sin_documento", "palabras": 0}
    if doc:
        if bajar is None:
            sys.path.insert(0, str(AQUI))
            import notas_doc
            bajar = notas_doc.transcripcion_del_doc
        for i in range(len(ESPERAS_TRANSCRIPCION) + 1):
            info = bajar(doc)
            if info.get("estado") != "sin_pestana" or i == len(ESPERAS_TRANSCRIPCION):
                break
            espera(ESPERAS_TRANSCRIPCION[i])
    tr = d / "transcripcion.txt"
    if info.get("estado") == "ok" and info.get("texto"):
        tr.write_text(notas.rstrip() + "\n\n==== TRANSCRIPCIÓN COMPLETA (pestaña «" + str(info.get("pestana") or "Transcripción")
                      + "» del mismo documento; la escribe Meet: los nombres son los que muestra Meet y las marcas de tiempo "
                        "van cada pocos minutos) ====\n\n" + info["texto"].strip() + "\n")
    else:
        shutil.copy(notas_f, tr)
    return {k: v for k, v in info.items() if k != "texto"}


# 17-nov (Juan): el bot entra con la cuenta propia de Jerry (jerry@funnelchat.com). La de Juan quedó solo de respaldo
# hasta que exista la de Jerry; después se borra.
SESION_GOOGLE = next((f for f in (HOME / ".hermes" / "meet-sesion-jerry.json", HOME / ".hermes" / "meet-sesion.json") if f.exists()),
                     HOME / ".hermes" / "meet-sesion-jerry.json")


# ---- 28-nov: pantalla compartida (Juan: «apenas alguien arranque a presentar jerry tiene que ver lo que está haciendo
# para tener contexto junto a la transcripción»). meet-bot.js guarda una captura cada vez que cambia lo que se presenta
# (<dir>/pantalla/), ojo.py la describe con Gemini (<dir>/pantalla.jsonl) y acá esas descripciones entran a
# transcripcion.txt en su minuto, como líneas PANTALLA. Las imágenes se borran al terminar; quedan solo los textos.
# Interruptor: state/pantalla-jerry-off (el bot no mira la pantalla ni corre ojo.py).
def _hms(s):
    s = int(max(0, s))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def _epoch(iso):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(iso).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def inicio_audio(d, fuente_audio):
    """Hora (epoch) del segundo 0 del audio que se transcribió: sistema.ogg arranca con parec (audio-t0, lo escribe
    entrar_al_meet); las pistas WebRTC, más o menos cuando el bot entró a la llamada (entro_at)."""
    if fuente_audio:
        try:
            return float((d / "audio-t0").read_text().strip())
        except (OSError, ValueError):
            pass
    try:
        return _epoch(json.loads((d / "meta.json").read_text()).get("entro_at"))
    except (OSError, ValueError):
        return None


def intercalar_pantalla(d, t0):
    """Mete las descripciones de pantalla.jsonl en transcripcion.txt, cada una en su minuto. -> cuántas descripciones
    entraron (0 = la transcripción queda igual)."""
    f, tr = d / "pantalla.jsonl", d / "transcripcion.txt"
    if t0 is None or not f.exists() or not tr.exists():
        return 0
    eventos = []
    for linea in f.read_text().splitlines():
        try:
            e = json.loads(linea)
        except ValueError:
            continue
        t = _epoch(e.get("t")) if isinstance(e, dict) else None
        if t is None:
            continue
        quien = e.get("presentador") or "alguien"
        if e.get("evento") == "inicio":
            texto = f"PANTALLA: {quien} empieza a compartir pantalla."
        elif e.get("evento") == "fin":
            texto = f"PANTALLA: {quien} deja de compartir pantalla."
        elif e.get("texto"):
            texto = f"PANTALLA (lo que se ve en la pantalla que comparte {quien}): {e['texto']}"
        else:
            continue
        eventos.append((max(0.0, t - t0), "evento" not in e, texto))
    n = sum(1 for e in eventos if e[1])
    if not n:
        return 0
    eventos.sort(key=lambda e: e[0])
    salida, i = [], 0
    for linea in tr.read_text().splitlines():
        m = re.match(r"\[(\d+):(\d\d):(\d\d)\]", linea)
        if m:
            s = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            while i < len(eventos) and eventos[i][0] <= s:
                salida.append(f"[{_hms(eventos[i][0])}] {eventos[i][2]}")
                i += 1
        salida.append(linea)
    salida += [f"[{_hms(e[0])}] {e[2]}" for e in eventos[i:]]
    tmp = tr.with_suffix(".tmp")
    tmp.write_text("\n".join(salida) + "\n")
    tmp.replace(tr)
    return n


def borrar_capturas(d):
    """Borra las imágenes de la pantalla (pueden mostrar datos de clientes); quedan los textos. -> cuántas borró."""
    n = 0
    for f in (d / "pantalla").glob("*.jpg") if (d / "pantalla").is_dir() else ():
        f.unlink(missing_ok=True)
        n += 1
    return n


def entrar_al_meet(d, url, hilo):
    """Corre el bot y avisa en el hilo cada cambio de estado. Devuelve True si quedó audio para transcribir."""
    pantalla = not (STATE / "pantalla-jerry-off").exists()
    disp = next(f":{n}" for n in range(90, 120) if not Path(f"/tmp/.X11-unix/X{n}").exists())
    # con pantalla, ventana de 1920×1080: Meet manda la presentación con más resolución si se ve más grande
    xvfb = subprocess.Popen(["Xvfb", disp, "-screen", "0", "1920x1080x24" if pantalla else "1280x800x24", "-nolisten",
                             "tcp"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)
    # Altavoz virtual propio (PulseAudio null sink): sin altavoz Meet no manda audio. Se graba su monitor con parec.
    sink = "fx_" + re.sub(r"\W", "_", d.name)
    subprocess.run(["pulseaudio", "--start", "--exit-idle-time=-1"], env=ENV, capture_output=True)
    mod = subprocess.run(["pactl", "load-module", "module-null-sink", f"sink_name={sink}"], env=ENV,
                         capture_output=True, text=True).stdout.strip()
    # Voz de Jerry (26-nov, Juan: «dale la habilidad de desactivar el micrófono y que hable»): un micrófono virtual
    # (sink voz_<id> → fuente mic_voz_<id>) y oido.py, que escucha la llamada y contesta en voz cuando le dicen
    # «Okey Jerry, …»; el bot prende el micrófono solo mientras habla. Nada va a Discord. Interruptor: state/voz-jerry-off.
    vsink, vmods = "voz_" + re.sub(r"\W", "_", d.name), []
    if mod and not (STATE / "voz-jerry-off").exists():
        for args in (["module-null-sink", f"sink_name={vsink}"],
                     ["module-remap-source", f"master={vsink}.monitor", f"source_name=mic_{vsink}"]):
            r = subprocess.run(["pactl", "load-module", *args], env=ENV, capture_output=True, text=True).stdout.strip()
            if not r:
                break
            vmods.append(r)
        if len(vmods) < 2:  # no se armó el micrófono: entra mudo, como antes
            for m in reversed(vmods):
                subprocess.run(["pactl", "unload-module", m], env=ENV, capture_output=True)
            vmods = []
    voz = {"MEET_VOZ": "1", "PULSE_SOURCE": f"mic_{vsink}"} if vmods else {}
    # 28-nov: la grabación del altavoz arranca DESPUÉS de armar el micrófono de Jerry. Si arranca antes, PulseAudio la pasa
    # al micrófono virtual cuando este aparece y graba la voz de Jerry en vez de la llamada (pasó del 26 al 28-nov).
    rec = subprocess.Popen(["parec", "-d", f"{sink}.monitor", "--format=s16le", "--rate=16000", "--channels=1"],
                           env=ENV, stdout=open(d / "sistema.raw", "wb"), stderr=subprocess.DEVNULL) if mod else None
    if rec:  # el segundo 0 de sistema.ogg: para poner la pantalla en su minuto de la transcripción
        (d / "audio-t0").write_text(f"{time.time():.3f}\n")
    bot = subprocess.Popen(["node", "meet-bot.js", url, str(d)], cwd=AQUI, stdout=open(d / "bot.out", "a"), stderr=subprocess.STDOUT,
                           env={**ENV, "DISPLAY": disp, "MEET_SESION": str(SESION_GOOGLE), "PULSE_SINK": sink, **voz,
                                **({"MEET_PANTALLA": "1"} if pantalla else {})})
    oido = subprocess.Popen([str(AQUI / ".venv" / "bin" / "python"), str(AQUI / "oido.py"), str(d), f"{sink}.monitor",
                             vsink], cwd=AQUI, stdout=open(d / "oido.out", "a"), stderr=subprocess.STDOUT,
                            env=ENV) if vmods else None
    # ojo.py: revisa que no sea una 1:1 o de RR. HH. (sin su visto bueno el bot no mira) y describe cada pantalla
    ojo = subprocess.Popen([str(AQUI / ".venv" / "bin" / "python"), str(AQUI / "ojo.py"), str(d)], cwd=AQUI,
                           stdout=open(d / "ojo.out", "a"), stderr=subprocess.STDOUT, env=ENV) if pantalla else None
    avisos = {"esperando_admision": "Pedí entrar. Admítanme desde el Meet (tengo 15 min).",
              "en_llamada": "Entré y estoy grabando. Avisé en el chat del Meet que grabo. " + _como_salir()}
    visto = None
    try:
        while bot.poll() is None:
            time.sleep(5)
            try:
                est = json.loads((d / "meta.json").read_text()).get("estado")
            except Exception:
                continue
            if est != visto and est in avisos:
                _post(hilo, avisos[est])
            visto = est
    finally:
        xvfb.terminate()
        if oido:  # sale solo al ver la reunión terminada; si el bot murió sin decirlo, se corta
            try:
                oido.wait(40)
            except subprocess.TimeoutExpired:
                oido.terminate()
                oido.wait(10)
        if ojo:  # termina de describir lo que le quedó en cola y sale; si se pasa de 90 s, se corta
            try:
                ojo.wait(90)
            except subprocess.TimeoutExpired:
                ojo.terminate()
                ojo.wait(10)
        for m in reversed(vmods):
            subprocess.run(["pactl", "unload-module", m], env=ENV, capture_output=True)
        if rec:
            rec.terminate()
            rec.wait(10)
        if mod:
            subprocess.run(["pactl", "unload-module", mod], env=ENV, capture_output=True)
    raw = d / "sistema.raw"
    if raw.exists() and raw.stat().st_size > 32000:
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "s16le", "-ar", "16000", "-ac", "1", "-i", str(raw),
                        "-c:a", "libopus", "-b:a", "24k", str(d / "sistema.ogg")])
        raw.unlink()
    m = json.loads((d / "meta.json").read_text())
    if m.get("estado") != "terminada" or (m.get("audio_bytes") or 0) < 20_000:
        motivo = {"rechazado": "Meet no me dejó entrar o no me admitieron", "sin_admision": "nadie me admitió en 15 min",
                  "no_pude_entrar": "no encontré el botón para pedir entrar"}.get(m.get("estado"), m.get("estado"))
        if m.get("estado") == "terminada":
            motivo = "salí pero no grabé audio (¿nadie habló o no me llegó el sonido?)"
        _post(hilo, f"No pude grabar la reunión: {motivo}. Detalle: {str(m.get('motivo'))[:300]}")
        for img in ("error.png", "antes-de-entrar.png"):
            if (d / img).exists():
                _post_file(hilo, d / img, "Lo que veía el bot:")
                break
        return False
    mins = 0
    if m.get("entro_at") and m.get("salio_at"):
        from datetime import datetime
        mins = round((datetime.fromisoformat(m["salio_at"].replace("Z", "+00:00"))
                      - datetime.fromisoformat(m["entro_at"].replace("Z", "+00:00"))).total_seconds() / 60)
    _post(hilo, f"Salí de la reunión ({m.get('motivo')}). Grabé {mins} min. Transcribo…")
    return True


def contexto(d):
    """Roadmap y issues abiertos, para que el PO no proponga lo que ya está en curso."""
    ctx = {"roadmap": [], "issues": []}
    try:
        ctx["roadmap"] = [{"tarea": r.get("Tarea"), "estado": r.get("Estado"), "url": r.get("_url")}
                          for r in nro.consultar("roadmap", maximo=500)]
    except Exception as e:
        ctx["roadmap_error"] = str(e)[:200]
    for repo in REPOS:
        o = subprocess.run(["gh", "issue", "list", "-R", f"Funnelchat20/{repo}", "--state", "open", "--limit", "200",
                            "--json", "number,title"], capture_output=True, text=True, env=ENV).stdout
        try:
            ctx["issues"] += [f"{repo}#{i['number']} {i['title']}" for i in json.loads(o or "[]")]
        except Exception:
            pass
    (d / "contexto.json").write_text(json.dumps(ctx, ensure_ascii=False))


def volumen_max(f):
    """Pico de volumen en dB (-91 = silencio digital)."""
    o = subprocess.run(["ffmpeg", "-i", str(f), "-af", "volumedetect", "-f", "null", "-"], capture_output=True, text=True).stderr
    m = re.search(r"max_volume: (-?[\d.]+) dB", o)
    return float(m.group(1)) if m else -91.0


def elegir_audio(d):
    """Qué audio se transcribe: [] = las pistas WebRTC (cada voz que llega de Meet; transcribir.py las mezcla),
    [sistema.ogg] = el altavoz virtual, None = todo en silencio. 28-nov: primero las pistas, que no pasan por PulseAudio.
    Del 26 al 28-nov sistema.ogg grabó la voz de Jerry en vez de la llamada (PulseAudio le pasaba la grabación al
    micrófono virtual de Jerry) y las transcripciones quedaron solo con lo que dijo Jerry."""
    if any(volumen_max(p) > -60 for p in d.glob("pista-*.webm")):
        return []
    sis = d / "sistema.ogg"
    if sis.exists() and volumen_max(sis) > -60:
        return [str(sis)]
    return None


def autorizar(card):
    f = STATE / "autorizadas.json"
    a = json.loads(f.read_text()) if f.exists() else {"specs": [], "cards": []}
    if card not in a.setdefault("cards", []):
        a["cards"].append(card)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(a, indent=1, ensure_ascii=False))
        tmp.replace(f)


def main():
    rid, fuente, hilo = sys.argv[1], sys.argv[2], sys.argv[3]
    pantallas = 0
    d = AQUI / rid
    d.mkdir(parents=True, exist_ok=True)
    try:
        if fuente.startswith("https://meet.google.com/"):
            if not entrar_al_meet(d, fuente, hilo):
                return
            fuente_audio = elegir_audio(d)
            if fuente_audio is None:
                _post(hilo, "Grabé la reunión pero el audio quedó en silencio (no me llegó el sonido). No transcribo; lo reviso.")
                return
            r = subprocess.run([sys.executable, str(AQUI / "transcribir.py"), str(d), *fuente_audio], capture_output=True, text=True)
            guardar_fuente(d, fuente="bot", titulo=None, fecha=time.strftime("%Y-%m-%d"))
            if not r.returncode:
                try:
                    pantallas = intercalar_pantalla(d, inicio_audio(d, fuente_audio))
                except Exception as e:  # la transcripción sigue sin la pantalla
                    print(f"reunion: no pude intercalar la pantalla: {e!r}"[:300], file=sys.stderr, flush=True)
                borrar_capturas(d)
        else:
            f = Path(fuente)
            notas = f.suffix.lower() == ".txt" and f.name == "notas-gemini.txt"
            texto_notas = f.read_text(errors="replace") if notas else ""
            if notas and texto_notas.startswith("Notas de Gemini"):
                titulo, fecha, doc = datos_notas(texto_notas)
                if es_privada(titulo) and not os.environ.get("REUNION_FORZAR"):
                    guardar_fuente(d, fuente="gemini", titulo=titulo, fecha=fecha, omitida=True)
                    omitir(d, hilo, titulo)
                    return
                tinfo = transcripcion_de_notas(d, f, doc)
                guardar_fuente(d, fuente="transcripcion" if tinfo.get("estado") == "ok" else "gemini", titulo=titulo,
                               fecha=fecha, doc=doc, transcripcion=tinfo)
                r = subprocess.run(["true"], capture_output=True, text=True)
            elif f.suffix.lower() in TEXTO:
                docx_a_texto(f, d / "transcripcion.txt") if f.suffix.lower() == ".docx" else shutil.copy(f, d / "transcripcion.txt")
                r = subprocess.run(["true"], capture_output=True, text=True)
                guardar_fuente(d, fuente="transcripcion", titulo=None, fecha=time.strftime("%Y-%m-%d"))
            else:
                _post(hilo, "Transcribo el archivo…")
                r = subprocess.run([sys.executable, str(AQUI / "transcribir.py"), str(d), str(f)], capture_output=True, text=True)
                guardar_fuente(d, fuente="transcripcion", titulo=None, fecha=time.strftime("%Y-%m-%d"))
        tr = d / "transcripcion.txt"
        if r.returncode or not tr.exists() or len(tr.read_text().split()) < 30:
            _post(hilo, f"No pude transcribir (o quedó casi vacía): {(r.stderr or r.stdout)[-400:]}")
            return
        info = {}
        try:
            info = json.loads(r.stdout.strip().splitlines()[-1])
        except Exception:
            pass
        palabras = len(tr.read_text().split())
        try:
            fte = json.loads((d / "fuente.json").read_text())
        except Exception:
            fte = {}
        if fte.get("fuente") == "transcripcion" and (fte.get("transcripcion") or {}).get("estado") == "ok":
            como = (f"Son las notas de Gemini y, abajo, la transcripción completa de la reunión "
                    f"({fte['transcripcion'].get('palabras')} palabras, del mismo documento). ")
        elif tr.read_text().startswith("Notas de Gemini"):
            como = "Son las notas de Gemini de la reunión (resumen y próximos pasos con responsable). "
        else:
            como = "Los hablantes van como A, B, C… "
            if pantallas:
                como += (f"Las {pantallas} líneas PANTALLA cuentan lo que se veía en la pantalla compartida en ese "
                         "momento. ")
        _post_file(hilo, tr, f"Transcripción: {round((info.get('duracion_s') or 0) / 60)} min, {palabras} palabras. "
                               + como + "El PO ahora saca los requerimientos.")
        contexto(d)
        o = subprocess.run(["hermes", "kanban", "create", f"[reunion] {rid}", "--assignee", "kiro-coder", "--workspace",
                            f"dir:{HOME / 'repos' / 'ro'}", "--body-file", "-", "--idempotency-key", f"reunion-{rid}",
                            "--max-runtime", "2h", "--json"], input=f"MODO REUNION\nREUNION: {d}\nHILO: {hilo}\n",
                           capture_output=True, text=True, env=ENV).stdout
        j = json.loads(o[o.find("{"):])
        card = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
        autorizar(card)
        (d / "card").write_text(card)
    except Exception as e:
        _post(hilo, f"Se me cayó el proceso de la reunión: {str(e)[:300]}")
        raise


if __name__ == "__main__":
    main()
