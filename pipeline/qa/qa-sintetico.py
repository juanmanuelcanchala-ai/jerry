#!/usr/bin/env python3
"""QA sintético de Jerry 2.0 (mapa de agentes, 28-nov): prueba a diario los flujos críticos de FunnelChat EN PRODUCCIÓN con la
cuenta de QA (robot) y avisa a Juan cuando uno que andaba deja de andar.

Cada flujo es un guion de ~/pipeline/qa/sintetico/<flujo>.js (paso/ver, como qa-prod.sh) con una cabecera de comentarios:
«// flujo:», «// nombre:», «// apps:» (las del monorepo que toca, para --app), «// url:» (pantalla inicial), «// escribe:»
(lo que se espera que escriba, para marcar escrituras raras) y «// crea:». El corredor le antepone QA_SELLO, QA_NUM y
sintetico/_comun.js (ayudas: todo lo creado se llama «QA Jerry sint … <sello>» y se borra al final, aunque falle a la mitad).

Uso: qa-sintetico.py --todos | --flujo X[,Y] | --app <app>   [--seco] [--sin-avisos] [--forzar] [--listar]
  --app        los flujos de esa app (conversations, accounts, … o «Funnelchat:conversations» como en el registro de deploys):
               sirve de humo después de un deploy. Sale 1 si algún flujo falla (con --todos sale 0: el timer no se marca
               como caído por una falla del producto; eso se avisa aparte).
  --seco       no entra a producción: muestra el plan y revisa que cada guion arme y compile (node --check).
  --sin-avisos corre de verdad y guarda el estado, pero no avisa a Juan ni escribe en incidentes.jsonl (pruebas a mano).
  --forzar     corre aunque esté puesto el interruptor state/qa-sintetico-off o state/stop-all.

Cómo corre: en serie, un flujo por vez y cada uno con su propio login, por qa-prod.sh, que toma el lock de la cuenta
(state/qa-prod.lock) solo mientras corre ese guion: entre flujo y flujo puede entrar la verificación de un deploy, así el QA
diario no frena el camino a producción. Un flujo que falla se reintenta una vez para descartar algo intermitente
(falla + pasa = «intermitente», no se avisa). Si el login falla dos veces, el resto queda «sin dato».

Avisos (sin repetirse): si un flujo que anduvo alguna vez falla DOS INTENTOS SEGUIDOS (el intento y su reintento, o el
último de una corrida y el primero de la siguiente), va un aviso a Juan por WhatsApp (la captura del paso que falló, el paso,
el error y el último deploy de esa app según state/deploy-ledger.jsonl) y una línea en state/incidentes.jsonl con el formato
del Centinela (fuente «qa-sintetico», estado «falla») para el Investigador. No se vuelve a avisar hasta que ande: entonces
va una línea «normalizado» y un aviso corto. Un flujo que nunca anduvo no avisa (es el guion): queda en el resumen.

Estado en state/qa-sintetico/: estado.json (último estado por flujo), historial.jsonl (una línea por flujo y corrida),
ultima.json (resumen de la última corrida) y corridas/<fecha>/<flujo>/ con la evidencia SOLO de lo que falló (captura del
paso, video y resultado.json); lo que pasó se borra al terminar y las corridas de más de GUARDAR_DIAS días se borran solas.
Timer jerry-qa-sintetico (10:30 UTC). Interruptor: state/qa-sintetico-off.
"""
import argparse
import fcntl
import tempfile
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
QA = PIPE / "qa"
GUIONES = QA / "sintetico"
QA_PROD = QA / "qa-prod.sh"
ST = PIPE / "state"
D = ST / "qa-sintetico"
OFF = ST / "qa-sintetico-off"
STOP = ST / "stop-all"
LEDGER = ST / "deploy-ledger.jsonl"
INCIDENTES = ST / "incidentes.jsonl"
LOCK = ST / "qa-sintetico.lock"
GUARDAR_DIAS = 14
HIST_MAX = 5000
INTENTOS = 2
TOPE_FLUJO_S = 1800          # qa-prod.sh espera el lock hasta 15 min y le da 10 min al navegador
LOCK_ESPERA_S = 1500         # otro corredor (p. ej. un humo de --app) corriendo: se espera hasta 25 min
AVISOS_CON_IMAGEN = 3        # más caídas a la vez van juntas en un texto
ORDEN = ["login", "chat", "contactos", "etiquetas", "campos", "flujos", "difusiones", "whalinks", "comunidades",
         "superagentes", "nova", "estadisticas", "configuracion", "ads"]
# Escrituras que la app hace sola al navegar (telemetría, presencia, sockets, login): no cuentan como escrituras del guion
FONDO = re.compile(r"/api/(onboarding/status|presencia|panel-features/status|agent-nudge)\b|/broadcasting/auth\b|"
                   r"/agent-presence/heartbeat\b|/v1/login(/passkey/options)?$|/panel/usage/snapshot\b|"
                   r"/contacts/\d+/presence\b|/template/preview\b|/flows/risk-preflight\b|/contacts/import/analyze\b")


def ahora():
    return time.time()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None


def fecha(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%d/%m %H:%M UTC") if t else "?"


def leer_json(p, defecto):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def escribir_json(p, d):
    p = Path(p)
    p.parent.mkdir(parents=True, exist_ok=True)
    t = p.with_suffix(p.suffix + ".tmp")
    t.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    t.replace(p)


# ---------------------------------------------------------------- guiones

def cabecera(texto):
    """Los «// clave: valor» del comienzo de un guion (las líneas «//   …» siguen el valor anterior)."""
    meta, ultima = {}, None
    for linea in texto.splitlines():
        if not linea.startswith("//"):
            break
        m = re.match(r"//\s*([a-z_]+):\s*(.*)$", linea)
        if m:
            ultima = m.group(1)
            meta[ultima] = m.group(2).strip()
        elif ultima and linea.startswith("//  "):
            meta[ultima] += " " + linea[2:].strip()
    return meta


def flujos_disponibles(carpeta=None):
    """{flujo: meta} de los guiones de la carpeta (los que empiezan con «_» son ayudas, no flujos)."""
    carpeta = Path(carpeta or GUIONES)
    out = {}
    for f in sorted(carpeta.glob("*.js")):
        if f.name.startswith("_"):
            continue
        m = cabecera(f.read_text())
        if not m.get("flujo"):
            continue
        m["archivo"] = str(f)
        m["apps"] = [a.strip() for a in (m.get("apps") or "").split(",") if a.strip()]
        m["escribe"] = [e.strip() for e in (m.get("escribe") or "").split(",") if e.strip()]
        m.setdefault("nombre", m["flujo"])
        out[m["flujo"]] = m
    return out


def app_de(nombre):
    """«Funnelchat:conversations» (registro de deploys) o «conversations» -> «conversations»."""
    return str(nombre or "").strip().split(":")[-1].strip().lower()


def elegir(flujos, todos=False, nombres=None, app=None):
    if todos:
        elegidos = list(flujos)
    elif nombres:
        faltan = [n for n in nombres if n not in flujos]
        if faltan:
            raise SystemExit(f"no hay guion para: {', '.join(faltan)} (hay: {', '.join(sorted(flujos))})")
        elegidos = list(nombres)
    elif app:
        a = app_de(app)
        elegidos = [n for n, m in flujos.items() if a in m["apps"]]
        if not elegidos:
            raise SystemExit(f"ningún flujo toca la app «{a}» (apps con flujos: "
                             f"{', '.join(sorted({x for m in flujos.values() for x in m['apps']}))})")
    else:
        raise SystemExit("decime qué correr: --todos, --flujo X o --app A")
    rango = {n: i for i, n in enumerate(ORDEN)}
    return sorted(dict.fromkeys(elegidos), key=lambda n: (rango.get(n, len(ORDEN)), n))


def armar_guion(meta, sello, num, destino, comun=None):
    comun = Path(comun or Path(meta["archivo"]).parent / "_comun.js")
    texto = (f"const QA_SELLO = {json.dumps(sello)};\nconst QA_NUM = {json.dumps(num)};\n"
             + comun.read_text() + "\n" + Path(meta["archivo"]).read_text())
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(texto)
    return destino


def compila(guion):
    """(ok, error): node --check del guion envuelto en una función async (así lo corre qa-prod-run.js)."""
    t = Path(guion).with_suffix(".check.js")
    t.write_text("(async (page, base, paso, ver, api) => {\n" + Path(guion).read_text() + "\n})\n")
    try:
        r = subprocess.run(["node", "--check", str(t)], capture_output=True, text=True, timeout=60)
        return r.returncode == 0, (r.stderr or "").strip().splitlines()[-1:] or [""]
    finally:
        t.unlink(missing_ok=True)


# ---------------------------------------------------------------- correr

def correr_qa_prod(guion, salida, url):
    """Corre qa-prod.sh y devuelve (rc, stdout). Aparte por las pruebas."""
    try:
        r = subprocess.run(["bash", str(QA_PROD), str(guion), str(salida)] + ([url] if url else []),
                           capture_output=True, text=True, timeout=TOPE_FLUJO_S)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, f"qa-prod.sh no terminó en {TOPE_FLUJO_S} s"


def leer_resultado(salida):
    return leer_json(Path(salida) / "resultado.json", None)


def intento(meta, salida, sello, num, correr=None):
    """Un intento de un flujo. -> dict con veredicto ok | falla | login | sin_dato y el detalle."""
    correr = correr or correr_qa_prod
    salida = Path(salida)
    salida.mkdir(parents=True, exist_ok=True)
    guion = armar_guion(meta, sello, num, salida / "guion.js")
    t0 = ahora()
    rc, out = correr(guion, salida, meta.get("url"))
    dur = round(ahora() - t0, 1)
    r = leer_resultado(salida) or {}
    pasos = r.get("pasos") or []
    escrituras = r.get("escrituras") or []
    esperadas = [re.compile(e) for e in meta.get("escribe") or []]
    raras = sorted({e for e in escrituras if not FONDO.search(e.split(" ", 1)[-1])
                    and not any(x.search(e) for x in esperadas)})
    rechazos = [l.split("rechazo: ", 1)[1].strip() for l in out.splitlines() if "rechazo: " in l][-5:]
    base = {"rc": rc, "dur": dur, "salida": str(salida), "pasos": [{"nombre": p.get("nombre"), "ok": bool(p.get("ok")),
            **({"error": p.get("error")} if not p.get("ok") else {})} for p in pasos],
            "errores": (r.get("errores") or [])[:8], "raras": raras, "rechazos": rechazos,
            "video": (str(salida / "demo.mp4") if (salida / "demo.mp4").exists() else None)}
    if rc == 0 and pasos and all(p.get("ok") for p in pasos):
        return {**base, "veredicto": "ok"}
    if rc == 3:
        return {**base, "veredicto": "login", "paso": "Entrar con la cuenta de QA en login.funnelchat.app",
                "error": str(r.get("entorno") or out.strip()[-300:] or "no pudo entrar")[:400]}
    if rc == 1 or (rc == 0 and pasos):
        malo = next((p for p in pasos if not p.get("ok")), None)
        if malo:
            err = str(malo.get("error") or "")[:400]
            if rechazos and not any(x in err for x in rechazos):
                err += f" · el servidor rechazó: {rechazos[-1]}"
            return {**base, "veredicto": "falla", "paso": malo.get("nombre"), "error": err,
                    "captura": str(salida / malo["captura"]) if malo.get("captura") else None}
        corte = next((e for e in base["errores"] if "el guion se cortó" in e), None)
        return {**base, "veredicto": "falla", "paso": "(el guion se cortó)",
                "error": (corte or "qa-prod.sh salió 1 sin pasos fallidos")[:400], "captura": None}
    return {**base, "veredicto": "sin_dato", "error": (out.strip()[-300:] or f"qa-prod.sh salió {rc}")}


def correr_flujo(meta, carpeta, sello, num, correr=None, intentos=INTENTOS):
    """Hasta `intentos` intentos. -> resultado del flujo (estado ok | intermitente | falla | login | sin_dato)."""
    hechos = []
    for n in range(1, intentos + 1):
        it = intento(meta, Path(carpeta) / f"intento-{n}", sello, num, correr)
        hechos.append(it)
        if it["veredicto"] == "ok":
            break
    ultimo = hechos[-1]
    if ultimo["veredicto"] == "ok":
        estado = "ok" if len(hechos) == 1 else "intermitente"
    else:
        estado = ultimo["veredicto"]
    # intentos fallidos seguidos al final de la corrida (para el «dos veces seguidas» de los avisos)
    seguidas = 0
    for it in reversed(hechos):
        if it["veredicto"] in ("falla", "login"):
            seguidas += 1
        else:
            break
    malo = next((it for it in reversed(hechos) if it["veredicto"] in ("falla", "login")), None)
    return {"flujo": meta["flujo"], "nombre": meta.get("nombre"), "apps": meta.get("apps") or [], "estado": estado,
            "intentos": len(hechos), "fallas_al_final": seguidas, "dur": round(sum(i["dur"] for i in hechos), 1),
            "paso": (malo or {}).get("paso"), "error": (malo or {}).get("error") or (ultimo.get("error") if estado == "sin_dato" else None),
            "captura": (malo or {}).get("captura"), "video": (malo or {}).get("video"),
            "raras": sorted({e for i in hechos for e in i.get("raras") or []}),
            "errores_5xx": sorted({e for i in hechos for e in i.get("errores") or [] if re.match(r"5\d\d ", e)})[:5],
            "detalle": hechos}


def podar_evidencia(res, carpeta):
    """Deja solo lo que falló: de los intentos fallidos la captura del paso, el video y resultado.json (y el guion);
    lo que pasó se borra. Si el flujo pasó al primer intento, se borra su carpeta entera."""
    carpeta = Path(carpeta)
    for it in res["detalle"]:
        sal = Path(it["salida"])
        if it["veredicto"] == "ok" or not sal.exists():
            shutil.rmtree(sal, ignore_errors=True)
            it["salida"] = None
            continue
        guardar = {"resultado.json", "guion.js", "demo.mp4"}
        malo = next((p for p in leer_json(sal / "resultado.json", {}).get("pasos") or [] if not p.get("ok")), None)
        if malo and malo.get("captura"):
            guardar.add(malo["captura"])
        for f in sal.iterdir():
            if f.name not in guardar:
                if f.is_dir():
                    shutil.rmtree(f, ignore_errors=True)
                else:
                    f.unlink(missing_ok=True)
    if carpeta.exists() and not any(carpeta.rglob("*")):
        shutil.rmtree(carpeta, ignore_errors=True)
    elif carpeta.exists() and not any(p.is_file() for p in carpeta.rglob("*")):
        shutil.rmtree(carpeta, ignore_errors=True)


def limpiar_viejo(base=None, dias=GUARDAR_DIAS, hist=None, maximo=HIST_MAX):
    base = Path(base or D / "corridas")
    limite = ahora() - dias * 86400
    for c in base.glob("*") if base.exists() else []:
        try:
            if c.is_dir() and c.stat().st_mtime < limite:
                shutil.rmtree(c, ignore_errors=True)
        except FileNotFoundError:
            pass
    hist = Path(hist or D / "historial.jsonl")
    if hist.exists():
        lineas = hist.read_text().splitlines()
        if len(lineas) > maximo:
            t = hist.with_suffix(".tmp")
            t.write_text("\n".join(lineas[-maximo:]) + "\n")
            t.replace(hist)


# ---------------------------------------------------------------- estado y avisos

def ultimo_deploy(app, desde=None, ledger=None):
    """El último deploy de producción bien terminado de `app` en el registro (y cuántos hubo desde `desde`)."""
    ledger = Path(ledger or LEDGER)
    a = app_de(app)
    ultimos, despues = None, 0
    try:
        lineas = ledger.read_text().splitlines()
    except Exception:
        lineas = []
    for l in lineas:
        try:
            d = json.loads(l)
        except ValueError:
            continue
        if app_de(d.get("repo")) != a or not str(d.get("ambiente", "")).startswith("prod") or d.get("conclusion") != "success":
            continue
        if not ultimos or str(d.get("fin") or "") >= str(ultimos.get("fin") or ""):
            ultimos = d
        if desde and str(d.get("fin") or "") > (iso(desde) or ""):
            despues += 1
    if not ultimos:
        return None
    return {"app": a, "sha": str(ultimos.get("sha") or "")[:9], "fin": ultimos.get("fin"), "run_id": ultimos.get("run_id"),
            "workflow": ultimos.get("workflow"), "desde_ultimo_ok": despues}


def decidir(prev, res, t):
    """Estado nuevo de un flujo y el evento a avisar (None | "cae" | "vuelve"). Función pura: la prueban las pruebas."""
    e = dict(prev or {})
    e.setdefault("anduvo", False)
    e.setdefault("fallas_seguidas", 0)
    e.setdefault("avisado", False)
    estado = res["estado"]
    evento = None
    e["ultima"] = {"ts": int(t), "estado": estado, "paso": res.get("paso"), "error": (res.get("error") or "")[:300] or None,
                   "intentos": res.get("intentos"), "dur": res.get("dur")}
    if estado == "sin_dato":
        return e, None
    if estado in ("ok", "intermitente"):
        if e["avisado"]:
            evento = "vuelve"
        e.update(anduvo=True, fallas_seguidas=0, avisado=False, ultimo_ok=int(t))
        e["intermitencias"] = e.get("intermitencias", 0) + 1 if estado == "intermitente" else 0
        if e.get("estado") not in ("ok", "intermitente"):
            e["desde"] = int(t)
        e["estado"] = estado
        return e, evento
    # falla o login
    if e.get("estado") not in ("falla", "login"):
        e["desde"] = int(t)
    e["estado"] = estado
    e["fallas_seguidas"] = e["fallas_seguidas"] + max(1, res.get("fallas_al_final") or 1)
    if e["anduvo"] and e["fallas_seguidas"] >= 2 and not e["avisado"]:
        e["avisado"] = True
        # sin números largos (el Investigador toma 10 dígitos seguidos por un teléfono): qa-sintetico-<flujo>-AAAAMMDD-HHMM
        e["incidente"] = f"qa-sintetico-{res['flujo']}-" + datetime.fromtimestamp(e["desde"], timezone.utc).strftime("%Y%m%d-%H%M")
        evento = "cae"
    return e, evento


def linea_incidente(res, e, evento, t, deploy):
    """La línea de state/incidentes.jsonl, con las claves del Centinela (ts, fuente, issue, proyecto, repo, titulo, eventos,
    usuarios, link, razon) y el detalle del QA."""
    app = (res.get("apps") or ["?"])[0]
    if evento == "cae":
        dep = (f"último deploy de {deploy['app']}: {deploy['fin']} ({deploy['sha']}, run {deploy['run_id']})"
               + (f"; {deploy['desde_ultimo_ok']} deploy(s) desde el último OK" if deploy.get("desde_ultimo_ok") else "")
               if deploy else f"sin deploys de {app} en el registro")
        titulo = f"QA sintético: «{res.get('nombre')}» falla en «{res.get('paso')}»: {res.get('error') or ''}"
        razon = (f"flujo crítico que andaba (último OK {fecha(e.get('ultimo_ok'))}) y falló {e['fallas_seguidas']} veces "
                 f"seguidas en producción con la cuenta de QA; {dep}")
    else:
        titulo = f"QA sintético: «{res.get('nombre')}» volvió a andar"
        razon = f"falló desde {fecha(e.get('desde_falla') or e.get('desde'))} hasta {fecha(t)}"
    return {"ts": int(t), "fuente": "qa-sintetico", "issue": e.get("incidente") or f"qa-sintetico-{res['flujo']}",
            "proyecto": f"qa-sintetico-{res['flujo']}", "repo": app, "titulo": titulo[:400],
            "eventos": e.get("fallas_seguidas") or 0, "usuarios": 0, "link": res.get("captura") or res.get("video") or "",
            "razon": razon[:600], "estado": "falla" if evento == "cae" else "normalizado", "flujo": res["flujo"],
            "apps": res.get("apps") or [], "paso": res.get("paso"), "error": (res.get("error") or "")[:500] or None,
            "captura": res.get("captura"), "video": res.get("video"), "deploy": deploy, "ultimo_ok": iso(e.get("ultimo_ok"))}


def texto_cae(res, e, deploy, carpeta):
    app = (res.get("apps") or ["?"])[0]
    if deploy:
        dep = f"Último deploy de {deploy['app']}: {str(deploy['fin'] or '')[:16].replace('T', ' ')} UTC ({deploy['sha']})"
        if deploy.get("desde_ultimo_ok"):
            dep += f", {deploy['desde_ultimo_ok']} deploy(s) después del último OK ({fecha(e.get('ultimo_ok'))})"
        dep += "."
    else:
        dep = f"No hay deploys de {app} en el registro."
    extra = f"\nEl servidor rechazó: {', '.join(res.get('errores_5xx'))}." if res.get("errores_5xx") else ""
    return (f"🧪 QA sintético: «{res.get('nombre')}» dejó de andar en producción.\n"
            f"Falló {e.get('fallas_seguidas')} veces seguidas (con reintento) en el paso «{res.get('paso')}»: "
            f"{(res.get('error') or '')[:400]}{extra}\n{dep}\n"
            f"Video y detalle en hermes: {carpeta}. Quedó en incidentes.jsonl para el Investigador.")


def texto_vuelve(lista):
    partes = [f"«{r.get('nombre')}» (fallaba desde {fecha(e.get('desde_falla'))})" for r, e in lista]
    return "✅ QA sintético: volvió a andar " + "; ".join(partes) + "."


def avisar_juan(texto, imagen=None):
    """Por WhatsApp a Juan, con la captura si hay (como avisar_juan_fondo de pasada-prs.py: encargo.avisar_juan respeta la
    espera entre envíos de la bandeja; si WhatsApp no está, va por Discord)."""
    sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
    sys.path.insert(0, str(PIPE))
    import encargo
    if imagen and Path(imagen).exists():
        try:
            import dm_bandeja as db
            jid = encargo.juan_jid()
            if jid and db.wa_vivo() and not db.wa_off():
                time.sleep(encargo.espera_wa())
                try:
                    db.wa_enviar_archivo(jid, imagen, "image", caption=texto[:1000], timeout=180)
                    return "whatsapp con captura"
                except Exception as x:
                    if type(x).__name__ == "EnvioDudoso":   # pudo haber salido: no se repite
                        return "whatsapp dudoso"
                finally:
                    encargo.marcar_envio_wa()
        except Exception:
            pass
    encargo.avisar_juan(texto + (f"\nCaptura: {imagen}" if imagen else ""))
    return "texto"


def procesar(resultados, estado, t, carpeta_corrida, avisar=None, incidentes=None, ledger=None, con_avisos=True):
    """Actualiza el estado de cada flujo y avisa las caídas y vueltas. -> lista de eventos [(evento, flujo)]."""
    avisar = avisar or avisar_juan
    incidentes = Path(incidentes or INCIDENTES)
    flujos = estado.setdefault("flujos", {})
    caidas, vueltas, eventos = [], [], []
    for res in resultados:
        prev = flujos.get(res["flujo"]) or {}
        e, ev = decidir(prev, res, t)
        if ev == "cae":
            e["desde_falla"] = e.get("desde")
            caidas.append((res, e))
        elif ev == "vuelve":
            e["desde_falla"] = prev.get("desde")
            vueltas.append((res, e))
        flujos[res["flujo"]] = e
        if ev:
            eventos.append((ev, res["flujo"]))
    if not con_avisos:
        return eventos
    for ev, lista in (("cae", caidas), ("vuelve", vueltas)):
        for res, e in lista:
            deploy = ultimo_deploy((res.get("apps") or ["?"])[0], e.get("ultimo_ok"), ledger)
            res["deploy"] = deploy
            try:
                with open(incidentes, "a") as f:
                    f.write(json.dumps(linea_incidente(res, e, ev, t, deploy), ensure_ascii=False) + "\n")
            except Exception as x:
                print("no pude escribir en incidentes.jsonl:", x)
    for i, (res, e) in enumerate(caidas):
        carpeta = res.get("carpeta") or Path(carpeta_corrida) / res["flujo"]
        texto = texto_cae(res, e, res.get("deploy"), carpeta)
        if i < AVISOS_CON_IMAGEN or len(caidas) == AVISOS_CON_IMAGEN + 1:
            try:
                print("aviso a Juan:", avisar(texto, res.get("captura")))
            except Exception as x:
                print("no pude avisar a Juan:", x)
    if len(caidas) > AVISOS_CON_IMAGEN + 1:
        resto = caidas[AVISOS_CON_IMAGEN:]
        texto = ("🧪 QA sintético: además dejaron de andar " + "; ".join(
            f"«{r.get('nombre')}» en «{r.get('paso')}»: {(r.get('error') or '')[:120]}" for r, _ in resto)
            + f". Detalle en {carpeta_corrida}.")
        try:
            print("aviso a Juan:", avisar(texto, None))
        except Exception as x:
            print("no pude avisar a Juan:", x)
    if vueltas:
        try:
            print("aviso a Juan:", avisar(texto_vuelve(vueltas), None))
        except Exception as x:
            print("no pude avisar a Juan:", x)
    return eventos


# ---------------------------------------------------------------- principal

def correr_todo(elegidos, flujos, carpeta_corrida, sello, num, correr=None, intentos=INTENTOS, log=print):
    resultados = []
    sin_login = None
    for n in elegidos:
        meta = flujos[n]
        if sin_login:
            resultados.append({"flujo": n, "nombre": meta.get("nombre"), "apps": meta["apps"], "estado": "sin_dato",
                               "intentos": 0, "fallas_al_final": 0, "dur": 0, "error": sin_login, "detalle": [],
                               "raras": [], "errores_5xx": []})
            log(f"  {n}: sin dato ({sin_login})")
            continue
        res = correr_flujo(meta, Path(carpeta_corrida) / n, sello, num, correr, intentos)
        if res["estado"] == "login":
            sin_login = "no se pudo entrar con la cuenta de QA"
            if n != "login":
                # la falla es del login (accounts), no de este flujo
                res = {**res, "flujo": "login", "nombre": flujos.get("login", {}).get("nombre", "Login e inicio"),
                       "apps": flujos.get("login", {}).get("apps", ["accounts"]), "estado": "falla"}
                resultados.append({"flujo": n, "nombre": meta.get("nombre"), "apps": meta["apps"], "estado": "sin_dato",
                                   "intentos": res["intentos"], "fallas_al_final": 0, "dur": res["dur"], "error": sin_login,
                                   "detalle": [], "raras": [], "errores_5xx": []})
            else:
                res["estado"] = "falla"
        res["carpeta"] = str(Path(carpeta_corrida) / n)
        podar_evidencia(res, Path(carpeta_corrida) / n)
        resultados.append(res)
        extra = f" — «{res.get('paso')}»: {(res.get('error') or '')[:160]}" if res["estado"] not in ("ok",) else ""
        if res.get("raras"):
            extra += f" ⚠ escrituras no esperadas: {', '.join(res['raras'][:4])}"
        log(f"  {res['flujo']}: {res['estado']} en {res['dur']:.0f} s ({res['intentos']} intento(s)){extra}")
    return resultados


def main(argv=None):
    ap = argparse.ArgumentParser(description="QA sintético de Jerry 2.0 en producción (cuenta de QA)")
    ap.add_argument("--todos", action="store_true")
    ap.add_argument("--flujo")
    ap.add_argument("--app")
    ap.add_argument("--seco", action="store_true")
    ap.add_argument("--sin-avisos", action="store_true")
    ap.add_argument("--forzar", action="store_true")
    ap.add_argument("--listar", action="store_true")
    a = ap.parse_args(argv)
    flujos = flujos_disponibles()
    if a.listar:
        for n in elegir(flujos, todos=True):
            m = flujos[n]
            print(f"{n:14} {','.join(m['apps']):24} {m.get('nombre')}")
        return 0
    elegidos = elegir(flujos, a.todos, [x.strip() for x in a.flujo.split(",")] if a.flujo else None, a.app)
    t = ahora()
    sello = datetime.fromtimestamp(t, timezone.utc).strftime("%d%H%M")
    num = datetime.fromtimestamp(t, timezone.utc).strftime("%M")
    if a.seco:
        malos = 0
        tmp = Path(tempfile.mkdtemp(prefix="qa-sintetico-seco-"))
        for n in elegidos:
            m = flujos[n]
            g = armar_guion(m, sello, num, tmp / f"{n}.js")
            ok, err = compila(g)
            malos += not ok
            print(f"{'ok ' if ok else 'MAL'} {n:14} apps={','.join(m['apps']):24} url={m.get('url')}\n    crea: {m.get('crea') or '-'}"
                  + ("" if ok else f"\n    no compila: {err[0]}"))
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"en seco: {len(elegidos)} flujo(s), {malos} con errores; no entré a producción")
        return 1 if malos else 0
    if not a.forzar and (OFF.exists() or STOP.exists()):
        print(f"{iso(t)} apagado ({'state/qa-sintetico-off' if OFF.exists() else 'state/stop-all'}): no corro")
        return 0
    D.mkdir(parents=True, exist_ok=True)
    lock = open(LOCK, "w")
    fin_espera = ahora() + LOCK_ESPERA_S
    while True:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            if ahora() > fin_espera:
                print(f"{iso(ahora())} otro QA sintético sigue corriendo hace más de {LOCK_ESPERA_S // 60} min: no corro")
                return 0 if a.todos else 1
            time.sleep(10)
    carpeta = D / "corridas" / datetime.fromtimestamp(t, timezone.utc).strftime("%Y%m%d-%H%M%S")
    print(f"{iso(t)} QA sintético: {len(elegidos)} flujo(s) ({', '.join(elegidos)})")
    resultados = correr_todo(elegidos, flujos, carpeta, sello, num)
    t_fin = ahora()
    estado = leer_json(D / "estado.json", {})
    if a.sin_avisos:   # a mano, sin avisos: no toca el estado de los avisos (una caída real se avisa en la próxima corrida)
        eventos = procesar(resultados, json.loads(json.dumps(estado)), t_fin, carpeta, con_avisos=False)
    else:
        eventos = procesar(resultados, estado, t_fin, carpeta)
        estado["ultima_corrida"] = {"inicio": iso(t), "fin": iso(t_fin), "dur": round(t_fin - t, 1), "flujos": elegidos}
        escribir_json(D / "estado.json", estado)
    with open(D / "historial.jsonl", "a") as f:
        for r in resultados:
            f.write(json.dumps({"ts": int(t_fin), "corrida": carpeta.name, "flujo": r["flujo"], "estado": r["estado"],
                                "apps": r.get("apps") or [], "a_mano": bool(a.sin_avisos or a.flujo or a.app),
                                "dur": r["dur"], "intentos": r["intentos"], "paso": r.get("paso"),
                                "error": (r.get("error") or "")[:300] or None, "raras": r.get("raras") or [],
                                "errores_5xx": r.get("errores_5xx") or []}, ensure_ascii=False) + "\n")
    cuenta = {}
    for r in resultados:
        cuenta[r["estado"]] = cuenta.get(r["estado"], 0) + 1
    nunca = [r["flujo"] for r in resultados if r["estado"] in ("falla", "login")
             and not ((estado.get("flujos") or {}).get(r["flujo"]) or {}).get("anduvo")]
    escribir_json(D / "ultima.json", {"inicio": iso(t), "fin": iso(t_fin), "dur": round(t_fin - t, 1), "cuenta": cuenta,
                                      "eventos": eventos, "nunca_anduvieron": nunca, "evidencia": str(carpeta) if any(p.is_file() for p in carpeta.rglob("*")) else None,
                                      "flujos": [{k: v for k, v in r.items() if k != "detalle"} for r in resultados]})
    if carpeta.exists() and not any(p.is_file() for p in carpeta.rglob("*")):
        shutil.rmtree(carpeta, ignore_errors=True)   # todo pasó: la corrida no deja carpeta
    limpiar_viejo()
    print(f"{iso(t_fin)} fin en {t_fin - t:.0f} s: " + ", ".join(f"{v} {k}" for k, v in sorted(cuenta.items()))
          + (f"; avisos: {eventos}" if eventos else "") + (f"; nunca anduvieron (revisar el guion): {nunca}" if nunca else ""))
    falla = any(r["estado"] in ("falla", "login") for r in resultados)
    return 1 if falla and not a.todos else 0


if __name__ == "__main__":
    sys.exit(main())
