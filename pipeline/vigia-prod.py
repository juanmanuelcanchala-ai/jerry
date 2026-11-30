#!/usr/bin/env python3
"""Vigía de producción (Centinela, nivel 1): cada minuto comprueba que cada parte del sistema RESPONDA, sin agentes ni LLM.

- APIs: su ruta de salud con el texto esperado. Front: el index.html y el JS principal que referencia (detecta deploys rotos).
- Caída = 2 fallos seguidos (unos 2 min). Antes de avisar, si falla casi todo a la vez, prueba internet del propio VPS:
  si el VPS está sin red no acusa a producción.
- Avisa en #infra mencionando a Juan, avisa cuando vuelve (con la duración) y deja cada caída en el informe (hallazgo).
- Guarda la disponibilidad por día en state/vigia-prod-dias.json.
Estado en ~/pipeline/state/vigia-prod.json. Lo corre el timer fischer-vigia-prod (cada minuto). Solo hace GET.
"""
import fcntl, json, re, sys, time, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
EST_F, DIAS_F = ST / "vigia-prod.json", ST / "vigia-prod-dias.json"
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))

TIMEOUT = 10
FALLOS_CAIDA = 2          # fallos seguidos para dar algo por caído
LENTO_S = 6               # respuesta más lenta que esto, 3 veces seguidas, es "lento" (aviso sin mención)
UA = "FunnelchatCentinela/1.0 (+vigia-prod)"
CONTROL = ("https://www.google.com/generate_204", "https://1.1.1.1/")

# (nombre, url, qué tiene que traer el cuerpo; None = solo código 2xx)
APIS = [
    ("conversations-api", "https://conversations-api.funnelchat.app/up", "Application up"),
    ("flows-api", "https://flows-api.funnelchat.app/up", "Application up"),
    ("accounts-api", "https://accounts-api.funnelchat.app/up", "Application up"),
    ("communities-api", "https://communities-api.funnelchat.app/api/health", '"status":"ok"'),
    ("super-agents (ai-agent-api)", "https://ai-agent-api-python.funnelchat.app/", "is running"),
    ("nova-mcp", "https://mcp.funnelchat.app/health", "ok"),
    ("wapi (webhooks de WhatsApp)", "https://wapi.funnelchat.app/", "Works!"),
    # 27-nov: pay y ads pasaron al monorepo (lo mismo que comprueba cada deploy)
    ("pay (checkout)", "https://pay.funnelchat.app/api/health", '"ok":true'),
    ("ads", "https://ads.funnelchat.app/sin-acceso", None),
]
FRONTS = [
    ("chat", "https://chat-v2.funnelchat.app/"),
    ("agent-chat", "https://agent-chat-v2.funnelchat.app/"),
    ("conversations", "https://conversations.funnelchat.app/"),
    ("communities", "https://communities.funnelchat.app/"),
    ("dashboard", "https://dashboard.funnelchat.app/"),
    ("login", "https://login.funnelchat.app/"),
    ("accounts", "https://accounts.funnelchat.app/"),
    ("stats", "https://stats.funnelchat.app/"),
    ("backoffice", "https://backoffice.funnelchat.io/"),
    ("nova (assistant)", "https://assistant.funnelchat.app/"),
    ("aiagents", "https://aiagents.funnelchat.app/"),
]


def get(url, limite=400_000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Cache-Control": "no-cache"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:   # sigue redirecciones (backoffice, aiagents)
        cuerpo = r.read(limite).decode("utf-8", "replace")
        return r.status, cuerpo, time.time() - t0, r.geturl()


def probar_api(nombre, url, esperado):
    try:
        st, cuerpo, dt, _ = get(url)
    except urllib.error.HTTPError as e:
        return {"ok": False, "motivo": f"HTTP {e.code}", "s": None}
    except Exception as e:
        return {"ok": False, "motivo": type(e).__name__ + ": " + str(e)[:80], "s": None}
    if esperado and esperado not in cuerpo:
        return {"ok": False, "motivo": f"HTTP {st} sin «{esperado}» en la respuesta", "s": round(dt, 2)}
    return {"ok": True, "s": round(dt, 2)}


def probar_front(nombre, url):
    """index.html y el JS principal que referencia: si el bundle no está, la página carga en blanco aunque dé 200."""
    try:
        st, html, dt, final = get(url)
    except urllib.error.HTTPError as e:
        return {"ok": False, "motivo": f"HTTP {e.code}", "s": None}
    except Exception as e:
        return {"ok": False, "motivo": type(e).__name__ + ": " + str(e)[:80], "s": None}
    host = urllib.parse.urlsplit(final).netloc
    propios = [u for u in re.findall(r'<script[^>]+src="([^"]+\.js)"', html)
               if not u.startswith(("http:", "https:", "//")) or urllib.parse.urlsplit(u).netloc == host]
    m = propios[0] if propios else None   # el JS de la app (no el de terceros: analytics, chat de soporte)
    if m and "__next" not in html:
        js = urllib.parse.urljoin(final, m)
        try:
            st2, cuerpo_js, dt2, _ = get(js, limite=2048)
            if cuerpo_js.lstrip()[:1] == "<":   # el CDN devolvió el index (fallback de SPA): el bundle no existe
                return {"ok": False, "motivo": f"el JS principal ({m[-40:]}) no existe (el CDN devuelve HTML): la página quedaría en blanco",
                        "s": round(dt, 2)}
        except urllib.error.HTTPError as e:
            return {"ok": False, "motivo": f"el JS principal ({m[-40:]}) da HTTP {e.code}: la página quedaría en blanco", "s": round(dt, 2)}
        except Exception as e:
            return {"ok": False, "motivo": f"el JS principal no carga: {type(e).__name__}", "s": round(dt, 2)}
    return {"ok": True, "s": round(dt, 2)}


def hay_internet():
    for u in CONTROL:
        try:
            get(u, limite=64)
            return True
        except urllib.error.HTTPError:
            return True    # respondió algo: hay red
        except Exception:
            continue
    return False


def avisar(texto, mencion=True):
    try:
        import fischer_discord as fd
        ch = json.loads((ST / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def anotar(titulo, detalle, accion="", impacto=""):
    try:
        import hallazgo
        hallazgo.anotar("vigia", titulo, detalle, accion, impacto)
    except Exception as e:
        print("no pude anotar:", e)


def dur(seg):
    seg = int(seg)
    return f"{seg // 3600} h {seg % 3600 // 60} min" if seg >= 3600 else f"{seg // 60} min {seg % 60} s" if seg >= 60 else f"{seg} s"


def main():
    lock = open(ST / "vigia-prod.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return
    ahora = time.time()
    est = json.loads(EST_F.read_text()) if EST_F.exists() else {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        fut = {n: ex.submit(probar_api, n, u, e) for n, u, e in APIS}
        fut.update({n: ex.submit(probar_front, n, u) for n, u in FRONTS})
        res = {n: f.result() for n, f in fut.items()}
    urls = {n: u for n, u, *_ in APIS + FRONTS}
    malos = [n for n, r in res.items() if not r["ok"]]
    if len(malos) >= 0.7 * len(res) and not hay_internet():
        est["_vps_sin_red"] = est.get("_vps_sin_red") or int(ahora)
        EST_F.write_text(json.dumps(est, ensure_ascii=False, indent=1))
        print(datetime.now(timezone.utc).isoformat(timespec="seconds"), "VPS sin red: no se evalúa producción")
        return
    est.pop("_vps_sin_red", None)
    caidas_nuevas = []
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    dias = json.loads(DIAS_F.read_text()) if DIAS_F.exists() else {}
    d = dias.setdefault(hoy, {})
    for n, r in res.items():
        e = est.setdefault(n, {"fallos": 0, "caido_desde": None, "lentos": 0, "lento_avisado": False})
        c = d.setdefault(n, {"ok": 0, "total": 0, "caido_s": 0})
        c["total"] += 1
        if r["ok"]:
            c["ok"] += 1
            if e.get("caido_desde"):
                t = ahora - e["caido_desde"]
                avisar(f"🟢 **Volvió: {n}** después de {dur(t)} caído. {urls[n]}", mencion=False)
                anotar(f"Caída de {n} ({dur(t)})", f"{n} no respondió entre {datetime.fromtimestamp(e['caido_desde'], timezone.utc):%d/%m %H:%M} y "
                       f"{datetime.now(timezone.utc):%H:%M} UTC. Último motivo: {e.get('motivo', '-')}. {urls[n]}",
                       impacto="Parte del sistema caída en producción")
            e.update(fallos=0, caido_desde=None)
            e["lentos"] = e["lentos"] + 1 if (r["s"] or 0) > LENTO_S else 0
            if e["lentos"] >= 3 and not e.get("lento_avisado"):
                e["lento_avisado"] = True
                avisar(f"🟡 **Lento: {n}** tarda más de {LENTO_S} s en responder hace 3 minutos ({r['s']} s). {urls[n]}", mencion=False)
            elif e["lentos"] == 0:
                e["lento_avisado"] = False
        else:
            e["fallos"] += 1
            e["motivo"] = r["motivo"]
            if e["fallos"] >= FALLOS_CAIDA:
                c["caido_s"] += 60
                if not e.get("caido_desde"):
                    e["caido_desde"] = int(ahora - 60 * (FALLOS_CAIDA - 1))
                    c["caido_s"] += 60 * (FALLOS_CAIDA - 1)   # el primer minuto fallido también contó
                    caidas_nuevas.append(n)
    if caidas_nuevas:
        lineas = "\n".join(f"- **{n}**: {res[n]['motivo']} · {urls[n]}" for n in caidas_nuevas)
        general = " Es casi todo a la vez: probablemente algo compartido (AWS, DNS, CloudFront)." if len(caidas_nuevas) >= 5 else ""
        avisar(f"🔴 **Caído en producción** (2 pruebas seguidas, desde hace ~2 min):{general}\n{lineas}")
    # se guardan 35 días de disponibilidad
    for k in sorted(dias)[:-35]:
        dias.pop(k)
    est["_ultima"] = int(ahora)
    for f, data in ((EST_F, est), (DIAS_F, dias)):
        t = f.with_suffix(".tmp")
        t.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        t.replace(f)
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), f"{len(res) - len(malos)}/{len(res)} ok",
          ("fallan: " + ", ".join(f"{n} ({res[n]['motivo']})" for n in malos)) if malos else "")


if __name__ == "__main__":
    main()
