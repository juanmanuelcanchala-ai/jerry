#!/usr/bin/env python3
"""Vigía de la salud de Jerry 2.0 (23-nov, al ordenar los VPS): dos huecos de vigilancia en hermes que nadie miraba.

(a) Fotos de los VPS. Cada máquina deja su foto cada minuto en state/flota/<host>.json (timer jerry-estado; campos «ts» y,
    en las de los satélites, «recibido»). Si una tiene más de 10 min, o falta la de un VPS de state/reparto.json: aviso p1
    a Juan (#infra con mención, como vigia-prod y centinela-alarmas), una vez por incidente, y «volvió» sin mención cuando
    llega de nuevo. vps3 estuvo 38 h caído (22-nov 01:36 a 23-nov 16:51) sin que nadie avisara.
(b) Vigilantes que fallan en silencio. Sus unidades salen en «success», así que ni el journal ni la foto lo ven. VIGILANTES
    dice, para cada uno, cómo saber si falla: un campo de falla en su estado, un patrón en la cola de su log, o que su
    estado (o su log) dejó de cambiar. Si uno lleva más de 24 h fallando: aviso en #infra sin mención, como mucho uno por
    día por vigilante, y «volvió» cuando se arregla. El reporte diario (daily-report.py) suma seccion_reporte().

Sumar un vigilante: una entrada en VIGILANTES o, sin reinstalar, en state/vigia-salud-tabla.json:
  {"vigilantes": [{"nombre": "x", "log": "logs/x.log", "falla": "no pude"}], "flota_ignorar": ["jerry-9"]}
Una entrada con el nombre de una que ya existe se mezcla con ella: {"nombre": "agenda-jerry", "callar_hasta": "2026-12-01"}
la calla hasta esa fecha (sigue en el reporte diario).
Interruptor: state/vigia-salud-off. «--seco» muestra lo que avisaría sin mandar ni guardar nada; «--resumen» imprime la
sección del reporte diario. Estado en state/vigia-salud.json. Timer jerry-vigia-salud (cada 5 min). Solo lee archivos.
"""
import fcntl, json, re, sys, time
from datetime import datetime, timezone
from pathlib import Path

SECO = "--seco" in sys.argv
FOTO_VIEJA_S = 10 * 60          # foto con más de 10 min: VPS caído, sin red o sin jerry-estado
FALLA_AVISO_S = 24 * 3600       # un vigilante que falla hace más que esto se avisa
REAVISO_S = 24 * 3600 - 15 * 60  # uno por día como mucho (el margen evita que la hora del aviso se corra con el timer)
COLA_BYTES = 512 * 1024         # cuánto se lee del final de cada log
HUECO_S = 3 * 3600              # sin patrón «ok»: fallas más separadas que esto son incidentes distintos
APODOS = {"jerry-2": "hermes", "jerry-3": "vps2", "jerry-4": "vps3"}   # como en jerry-console/puente/puente.py
HOST_RE = re.compile(r"jerry-\d{1,2}")

# Cómo saber si falla cada vigilante. Rutas relativas a ~/pipeline. Claves:
#   estado + fallas: JSON con campos {"desde": ISO o epoch, "n": corridas} que el vigilante pone mientras falla y saca al
#     volver (como _falla de salud-mensajeria).
#   log + falla (+ ok): patrón (regex) de la falla en la cola del log; cada línea empieza con su hora (las que no, como un
#     traceback, son de la última que la tuvo). Con «ok», la falla va desde la primera después del último «ok». Sin «ok»,
#     son las fallas seguidas sin huecos de más de 3 h («hueco_h»), y la última, de hace menos de eso.
#   silencio_h: el estado (o el log, si no tiene estado) no cambió en ese tiempo: el vigilante no corre.
#   que: para qué sirve (va en el aviso).   callar_hasta: "AAAA-MM-DD" o epoch; hasta entonces no se avisa.
VIGILANTES = [
    {"nombre": "salud-mensajeria", "que": "salud de la mensajería de WhatsApp: insights y Z-API",
     "estado": "state/salud-mensajeria.json", "fallas": ["_falla", "_zapi_falla"], "log": "logs/salud-mensajeria.log",
     "silencio_h": 2},
    {"nombre": "agenda-jerry", "que": "entrada de Jerry a las reuniones de Meet", "log": "logs/agenda-jerry.log",
     "falla": r"todavía no hay sesión de Jerry|la sesión de Google de Jerry venció|no pude leer el calendario",
     "ok": r"calendario leído:", "silencio_h": 1},
    {"nombre": "sentry-activo", "que": "errores de Sentry a issues y encargos", "log": "logs/sentry-activo.log",
     "falla": r"no pude relanzar su encargo \(|Traceback \(most recent call last\)",
     "ok": r"issues de producción en 24 h", "silencio_h": 2},
    {"nombre": "prod-mono", "que": "anotar lo que sale a producción del monorepo", "log": "logs/prod-mono.log",
     "falla": r"no pude leer los deploys|no sé qué deploy mirar", "ok": r"mergeado y desplegado"},
    {"nombre": "verificar-prod", "que": "verificar en producción lo desplegado", "log": "logs/verificar-prod.log",
     "falla": r" sin_superficie \S+ no hay copia de ", "ok": r"^\S+ (verificado|no_aparece|antiguo) |^\S+ sin_superficie \S+ (?!no hay copia de )"},
    {"nombre": "vigia-prod", "que": "caídas de producción (cada minuto)", "estado": "state/vigia-prod.json", "silencio_h": 0.5},
    {"nombre": "centinela-alarmas", "que": "alarmas centinela-* de AWS", "estado": "state/centinela-alarmas.json",
     "silencio_h": 0.5},
    {"nombre": "centinela-aws", "que": "logs de AWS cada 5 min", "estado": "state/centinela-aws.json", "silencio_h": 1},
    {"nombre": "vigia-main-mono", "que": "commits de main sin PR", "estado": "state/vigia-main-mono.json", "silencio_h": 1},
    {"nombre": "dominios", "que": "DNS y certificados de los dominios", "estado": "state/dominios.json", "silencio_h": 13},
]


def _rutas(home):
    """Rutas a partir del HOME (las pruebas lo cambian por una carpeta temporal)."""
    global HOME, PIPE, ST, FLOTA_D, EST_F, TABLA_F, OFF_F, REPARTO_F
    HOME = Path(home)
    PIPE = HOME / "pipeline"
    ST = PIPE / "state"
    FLOTA_D = ST / "flota"            # foto por minuto de cada VPS (jerry-console/agente/estado-flota.py)
    EST_F, TABLA_F, OFF_F = ST / "vigia-salud.json", ST / "vigia-salud-tabla.json", ST / "vigia-salud-off"
    REPARTO_F = ST / "reparto.json"


_rutas(Path.home())


def hora(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d-%m %H:%M")


def dur(seg):
    seg = int(seg)
    if seg >= 2 * 86400:
        return f"{seg // 86400} días {seg % 86400 // 3600} h"
    return f"{seg // 3600} h {seg % 3600 // 60} min" if seg >= 3600 else f"{seg // 60} min" if seg >= 60 else f"{seg} s"


def miles(n):
    return f"{int(n):,}".replace(",", ".")


def a_epoch(x):
    """epoch (número o texto) o fecha ISO (sin zona = UTC) → epoch; None si no se entiende."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    try:
        return float(s)
    except ValueError:
        pass
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).timestamp()


TS_RE = re.compile(r"^\[?(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d(?::\d\d)?)(?:[.,]\d+)?(Z|[+-]\d\d:?\d\d)?")


def hora_linea(linea):
    """La hora con que empieza una línea de log («2026-11-23 18:42:29», «2026-11-23T18:39:18», «…+00:00»), o None."""
    m = TS_RE.match(linea)
    if not m:
        return None
    zona = m[3] or "+00:00"
    return a_epoch(f"{m[1]}T{m[2]}" + ("+00:00" if zona == "Z" else zona))


BEARER_RE = re.compile(r"(?i)\b(bearer|basic)\s+[^\s,;&\"']+")
SECRETO_RE = re.compile(r"(?i)(token|key|secret|password|passwd|authorization|cookie)([\"']?\s*[=:]\s*[\"']?)[^\s,;&\"']+")


def limpio(texto, n=220):
    """Una línea de log para un aviso: sin valores que parezcan secretos (clave=valor, Bearer …) y corta."""
    t = BEARER_RE.sub(lambda m: m[1] + " ***", re.sub(r"\s+", " ", str(texto or "")).strip())
    t = SECRETO_RE.sub(lambda m: m[1] + m[2] + "***", t)
    return t if len(t) <= n else t[:n - 1] + "…"


def cola(ruta, n=None):
    """(líneas del final del archivo, ¿se cortó el principio?)."""
    n = n or COLA_BYTES
    with open(ruta, "rb") as fh:
        fh.seek(0, 2)
        tam = fh.tell()
        fh.seek(max(0, tam - n))
        datos = fh.read()
    lineas = datos.decode("utf-8", "replace").splitlines()
    return (lineas[1:] if tam > n else lineas), tam > n   # cortado, la primera línea puede estar a medias


def leer_json(ruta, defecto=None):
    try:
        return json.loads(Path(ruta).read_text())
    except (OSError, ValueError):
        return defecto


# ───────────────────────────── (a) fotos de los VPS ─────────────────────────────

def tabla_extra():
    d = leer_json(TABLA_F, {})
    return d if isinstance(d, dict) else {}


def hosts_esperados():
    """Los VPS del reparto (como cond_flota del puente)."""
    rep = leer_json(REPARTO_F, {})
    if not isinstance(rep, dict):
        return set()
    hs = {rep.get("principal"), rep.get("resto"), *((rep.get("repos") or {}).values())}
    for c in rep.get("compartir") or []:
        for v in ((c.get("repos") or {}) if isinstance(c, dict) else {}).values():
            hs.update(v if isinstance(v, list) else [v])
    return {h for h in hs if isinstance(h, str) and HOST_RE.fullmatch(h)}


def fotos(ahora):
    """{host: visto} de cada VPS esperado o con foto. visto = max(ts, recibido) de la foto; si no se puede leer, la hora
    del archivo; None si no hay foto."""
    try:
        con_foto = {p.stem for p in FLOTA_D.glob("jerry-*.json") if HOST_RE.fullmatch(p.stem)}
    except OSError:
        con_foto = set()
    ignorar = set(tabla_extra().get("flota_ignorar") or [])
    out = {}
    for h in sorted((con_foto | hosts_esperados()) - ignorar):
        f = FLOTA_D / f"{h}.json"
        d = leer_json(f)
        if isinstance(d, dict) and (a_epoch(d.get("ts")) or a_epoch(d.get("recibido"))):
            out[h] = max(a_epoch(d.get("ts")) or 0, a_epoch(d.get("recibido")) or 0)
        else:
            try:
                out[h] = f.stat().st_mtime
            except OSError:
                out[h] = None
    return out


def apodo(h):
    return f"{APODOS[h]} ({h})" if h in APODOS else h


def revisar_fotos(est, ahora):
    """Un aviso p1 por incidente (foto de más de 10 min o sin foto) y «volvió» cuando llega. Avisos que no salen se
    reintentan en la pasada siguiente."""
    reg = est.setdefault("fotos", {})
    vistos = fotos(ahora)
    nuevos, volvieron = [], []
    for h, visto in vistos.items():
        r = reg.get(h)
        if visto is None or ahora - visto > FOTO_VIEJA_S:
            if not r:
                r = reg[h] = {"desde": int(visto) if visto else int(ahora), "sin_archivo": visto is None}
            if not r.get("avisado"):
                nuevos.append(h)
        elif r:
            if r.get("avisado"):
                volvieron.append(h)
            else:
                reg.pop(h)   # se arregló antes de que el aviso saliera
    for h in [h for h in reg if h not in vistos]:   # ya no es un VPS de la flota (reparto o flota_ignorar)
        reg.pop(h)
    if nuevos:
        lineas = []
        for h in nuevos:
            r = reg[h]
            if r.get("sin_archivo"):
                lineas.append(f"- **{apodo(h)}**: no hay foto (falta state/flota/{h}.json y figura en el reparto)")
            else:
                lineas.append(f"- **{apodo(h)}**: sin foto hace {dur(ahora - r['desde'])} (última {hora(r['desde'])} UTC)")
        todos = len(vistos) > 1 and all(v is None or ahora - v > FOTO_VIEJA_S for v in vistos.values())
        txt = ("🔴 **VPS sin foto de estado** (cada uno manda una por minuto con el timer jerry-estado):\n" + "\n".join(lineas)
               + ("\nFaltan las de todos a la vez: lo más probable es que falle hermes (su jerry-estado o la recepción de las "
                  "fotos), no los VPS." if todos else
                  "\nPuede estar caído, sin red o con jerry-estado parado. Probar: "
                  + ", ".join(f"`ssh {APODOS.get(h, h)}`" for h in nuevos) + "."))
        if avisar(txt, mencion=True):
            for h in nuevos:
                reg[h]["avisado"] = int(ahora)
    if volvieron:
        txt = "\n".join(f"🟢 **Volvió la foto de {apodo(h)}** después de {dur(ahora - reg[h]['desde'])} sin foto."
                        for h in volvieron)
        if avisar(txt, mencion=False):
            for h in volvieron:
                reg.pop(h)
    return vistos


# ───────────────────────────── (b) vigilantes que fallan en silencio ─────────────────────────────

def vigilantes():
    """VIGILANTES + state/vigia-salud-tabla.json (mismo nombre: se mezcla; nombre nuevo: se suma)."""
    por_nombre = {v["nombre"]: dict(v) for v in VIGILANTES}
    for v in tabla_extra().get("vigilantes") or []:
        if isinstance(v, dict) and isinstance(v.get("nombre"), str) and v["nombre"]:
            por_nombre[v["nombre"]] = {**por_nombre.get(v["nombre"], {}), **v}
    return list(por_nombre.values())


def falla_estado(v):
    """La falla más vieja de los campos «fallas» del estado, o None."""
    d = leer_json(PIPE / v["estado"])
    if not isinstance(d, dict):
        return None
    out = None
    for c in v.get("fallas") or []:
        f = d.get(c)
        t = a_epoch(f.get("desde")) if isinstance(f, dict) else None
        if t and (out is None or t < out["desde"]):
            n = f.get("n")
            out = {"desde": t, "motivo": f"{c} en {v['estado']}" + (f", {miles(n)} corridas seguidas" if isinstance(n, int) else "")}
    if out and v.get("log"):
        try:
            ult = next((l for l in reversed(cola(PIPE / v["log"], 16 * 1024)[0]) if l.strip()), "")
            if ult:
                out["muestra"] = ult
        except OSError:
            pass
    return out


def falla_log(v, ahora):
    """La falla en curso según la cola del log, o None."""
    lineas, cortada = cola(PIPE / v["log"])
    falla = re.compile(v["falla"])
    ok = re.compile(v["ok"]) if v.get("ok") else None
    hechos, t = [], None   # (hora, es_falla, línea)
    for l in lineas:
        t = hora_linea(l) or t   # una línea sin hora (traceback, continuación) es de la última que la tuvo
        if t is None:
            continue
        if falla.search(l):
            hechos.append((t, True, l))
        elif ok and ok.search(l):
            hechos.append((t, False, l))
    if ok:
        i = max((k for k, h in enumerate(hechos) if not h[1]), default=-1)
        fallas = hechos[i + 1:]
        al_menos = i < 0 and cortada
    else:
        hueco = float(v.get("hueco_h") or HUECO_S / 3600) * 3600
        fallas = [h for h in hechos if h[1]]
        if fallas and ahora - fallas[-1][0] > hueco:
            fallas = []
        k = len(fallas) - 1
        while k > 0 and fallas[k][0] - fallas[k - 1][0] <= hueco:
            k -= 1
        fallas = fallas[max(k, 0):]
        al_menos = k <= 0 and cortada
    if not fallas:
        return None
    return {"desde": fallas[0][0], "motivo": f"{miles(len(fallas))} líneas de falla en {v['log']}"
            + (" (el log más viejo no se leyó: puede venir de antes)" if al_menos else ""), "muestra": fallas[-1][2]}


def falla_silencio(v, ahora):
    rutas = [PIPE / v["estado"]] if v.get("estado") else [PIPE / v["log"]]
    try:
        mt = max(r.stat().st_mtime for r in rutas)
    except (OSError, ValueError):
        return {"desde": None, "motivo": f"no existe {rutas[0].relative_to(PIPE)}"}
    if ahora - mt > float(v["silencio_h"]) * 3600:
        return {"desde": mt, "motivo": f"{rutas[0].relative_to(PIPE)} no cambia desde {hora(mt)} UTC: no corre"}
    return None


def falla_de(v, ahora):
    """{"desde", "motivo", "muestra"?} si el vigilante falla; None si está bien. Lanza si no se puede saber."""
    halladas = []
    if v.get("estado") and v.get("fallas"):
        halladas.append(falla_estado(v))
    if v.get("log") and v.get("falla"):
        try:
            halladas.append(falla_log(v, ahora))
        except FileNotFoundError:
            if not v.get("silencio_h"):
                halladas.append({"desde": None, "motivo": f"no existe {v['log']}"})
    if v.get("silencio_h"):
        halladas.append(falla_silencio(v, ahora))
    halladas = [h for h in halladas if h]
    if not halladas:
        return None
    return min(halladas, key=lambda h: h["desde"] if h["desde"] is not None else float("inf"))


def callado(v, ahora):
    t = a_epoch(v.get("callar_hasta"))
    return bool(t and ahora < t)


def estado_vigilantes(ahora, reg=None, rotos=None):
    """[(vigilante, falla, desde)] de los que fallan (sin efectos). `reg` = registro guardado: una falla sin hora o que
    parece más nueva que la registrada conserva el «desde» registrado. `rotos` (set) junta los que no se pudieron revisar."""
    reg = reg or {}
    out = []
    for v in vigilantes():
        try:
            f = falla_de(v, ahora)
        except Exception as e:   # un vigilante raro no tapa a los demás (y no cuenta como que volvió)
            print(f"{v.get('nombre')}: no pude revisarlo ({type(e).__name__}: {str(e)[:150]})")
            if rotos is not None:
                rotos.add(v.get("nombre"))
            continue
        if f:
            antes = (reg.get(v["nombre"]) or {}).get("desde")
            desde = min(x for x in (f["desde"], antes, ahora) if x is not None)
            out.append((v, f, desde))
    return out


def revisar_vigilantes(est, ahora):
    reg = est.setdefault("vigilantes", {})
    rotos = set()
    fallan = estado_vigilantes(ahora, reg, rotos)
    nombres = {v["nombre"] for v, _, _ in fallan}
    en_tabla = {v["nombre"] for v in vigilantes()}
    toca = []
    for v, f, desde in fallan:
        r = reg.setdefault(v["nombre"], {})
        r["desde"] = int(desde)
        r["motivo"] = f["motivo"][:300]
        if ahora - desde >= FALLA_AVISO_S and not callado(v, ahora) and ahora - (r.get("avisado") or 0) >= REAVISO_S:
            toca.append((v, f, desde))
    volvieron = [n for n in reg if n not in nombres and n not in rotos]
    for n in [n for n in volvieron if n not in en_tabla]:   # lo sacaron de la tabla: no «volvió», se olvida
        reg.pop(n)
        volvieron.remove(n)
    if toca:
        lineas = []
        for v, f, desde in toca:
            lineas.append(f"- **{v['nombre']}** ({v.get('que') or 'vigilante'}). Falla hace {dur(ahora - desde)}, desde el "
                          f"{hora(desde)} UTC. {f['motivo']}." + (f"\n  Última: «{limpio(f['muestra'])}»" if f.get("muestra") else ""))
        txt = ("🟡 **Vigilantes que fallan en silencio** (su unidad sale bien, pero no hacen su trabajo):\n" + "\n".join(lineas)
               + "\nTe lo recuerdo una vez por día mientras sigan así. Para callar uno: «callar_hasta» en "
                 "state/vigia-salud-tabla.json (ver vigia-salud.py).")
        if avisar(txt, mencion=False):
            for v, _, _ in toca:
                reg[v["nombre"]]["avisado"] = int(ahora)
    avisados = [n for n in volvieron if reg[n].get("avisado")]
    for n in volvieron:
        if not reg[n].get("avisado"):
            reg.pop(n)
    if avisados:
        txt = "\n".join(f"🟢 **Volvió a funcionar: {n}** (fallaba hace {dur(ahora - reg[n]['desde'])})." for n in avisados)
        if avisar(txt, mencion=False):
            for n in avisados:
                reg.pop(n)
    return fallan


# ───────────────────────────── avisos, reporte y pasada ─────────────────────────────

def avisar_wa_juan(texto):
    """p1 también al WhatsApp de Juan (el approver de personas.json), por wacli-jerry. Si falla, solo lo anota."""
    try:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import dm_bandeja as b
        p = json.loads((ST / "personas.json").read_text())
        jid = None
        for v in p.values():
            if isinstance(v, dict) and v.get("rol") == "approver":
                for w in v.get("whatsapp") or []:
                    w = re.sub(r"[^0-9]", "", str(w)) if str(w).startswith("+") else ""
                    if w:
                        jid = f"{w}@s.whatsapp.net"
                        break
            if jid:
                break
        if not jid:
            print("sin WhatsApp de Juan en personas.json")
            return False
        b.wa_enviar(jid, texto)
        print("avisé a Juan por WhatsApp")
        return True
    except Exception as e:
        print("no pude avisar por WhatsApp:", type(e).__name__)
        return False


def avisar(texto, mencion=True):
    """#infra, con mención de Juan (approver de specs) si es p1, como centinela-alarmas y vigia-prod. True si salió."""
    if SECO:
        print(("[seco, con mención] " if mencion else "[seco, sin mención] ") + texto)
        return True
    try:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
        print(datetime.now(timezone.utc).isoformat(timespec="seconds"), "avisé en #infra" + (" con mención" if mencion else "")
              + ":", texto.splitlines()[0][:150])
        if mencion:   # 23-nov (regla de Juan del 17-nov: lo urgente, también por WhatsApp)
            avisar_wa_juan(texto)
        return True
    except Exception as e:
        print("no pude avisar:", e)
        return False


def seccion_reporte(ahora=None):
    """Para el reporte diario: {"lineas": [...], "fallando": [vigilantes con más de 24 h], "sin_foto": [hosts]}.
    Calcula todo de nuevo y no toca nada."""
    ahora = ahora or time.time()
    vistos = fotos(ahora)
    sin_foto = [h for h, v in vistos.items() if v is None or ahora - v > FOTO_VIEJA_S]
    reg = (leer_json(EST_F, {}) or {}).get("vigilantes") or {}
    fallan = estado_vigilantes(ahora, reg)
    total = len(vigilantes())
    L = ["**Vigilancia de Jerry** (vigia-salud)"]
    if vistos:
        L.append("- Fotos de los VPS: " + " · ".join(
            f"{APODOS.get(h, h)} **sin foto" + (f" hace {dur(ahora - v)}" if v else "") + "**" if h in sin_foto
            else f"{APODOS.get(h, h)} al día" for h, v in vistos.items()))
    if not fallan:
        L.append(f"- Vigilantes: los {total} trabajan")
    else:
        L.append(f"- Vigilantes que fallan en silencio: **{len(fallan)} de {total}**")
        for v, f, desde in sorted(fallan, key=lambda x: x[2]):
            L.append(f"  - {v['nombre']}: hace {dur(ahora - desde)}" + (" (callado)" if callado(v, ahora) else "")
                     + (f" · «{limpio(f['muestra'], 120)}»" if f.get("muestra") else f" · {f['motivo'][:120]}"))
    return {"lineas": L, "fallando": [v["nombre"] for v, _, d in fallan if ahora - d >= FALLA_AVISO_S], "sin_foto": sin_foto}


def main():
    if "--resumen" in sys.argv:
        print("\n".join(seccion_reporte()["lineas"]))
        return
    if OFF_F.exists():
        print("state/vigia-salud-off: no hago nada")
        return
    if not SECO:   # en seco no escribe nada, ni el candado
        ST.mkdir(parents=True, exist_ok=True)
        lock = open(ST / "vigia-salud.lock", "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
    ahora = time.time()
    est = leer_json(EST_F, {})
    est = est if isinstance(est, dict) else {}
    antes = (sorted(est.get("fotos") or {}), sorted(est.get("vigilantes") or {}))
    vistos = revisar_fotos(est, ahora)
    fallan = revisar_vigilantes(est, ahora)
    despues = (sorted(est.get("fotos") or {}), sorted(est.get("vigilantes") or {}))
    if SECO or despues != antes:   # el log solo anota cambios (en seco, siempre)
        print(datetime.fromtimestamp(ahora, timezone.utc).isoformat(timespec="seconds"),
              "fotos:", ", ".join(f"{h} {'sin foto' if v is None else dur(max(0, ahora - v))}" for h, v in vistos.items()) or "-",
              "· vigilantes que fallan:", ", ".join(f"{v['nombre']} ({dur(ahora - d)})" for v, _, d in fallan) or "ninguno")
    est["_ultima"] = int(ahora)
    if not SECO:
        tmp = EST_F.with_suffix(".tmp")
        tmp.write_text(json.dumps(est, ensure_ascii=False, indent=1))
        tmp.replace(EST_F)


if __name__ == "__main__":
    main()
