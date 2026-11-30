#!/usr/bin/env python3
"""salud-plataforma.py [--json] [--host <dominio>]... — revisión EN EL ACTO de toda la plataforma (sin LLM, solo lecturas).

28-nov (Juan: «en caso de sospecha de caída debe ser la prioridad máxima y validar que todo esté bien en la plataforma»).
El 28-nov a las 00:31 UTC Francisco preguntó en ERRORES «¿se cayó la plataforma?» y la bandeja lo tomó como un error más
(issue + «te aviso cuando esté en producción, unas 12 h»). Ahora la bandeja corre esto apenas sospecha una caída y contesta
con lo que encontró. Tarda ~10-15 s:
- cada API y cada front de vigia-prod.py, con las mismas pruebas (la salud de la API; el index y el JS principal del front);
- el DNS de cada dominio (y de los que pase --host) en 3 resolvedores públicos (1.1.1.1, 8.8.8.8 y 9.9.9.9);
- lo que ya sabe el Centinela: caídas abiertas del vigía (state/vigia-prod.json), alarmas P1/P2 en ALARM
  (state/centinela-alarmas.json; solo una P1 cuenta como falla, las P2 van en «otras_alarmas») y los deploys a producción de los últimos 60 min (state/deploy-ledger.jsonl).
Si el VPS no tiene internet, "sin_red": true y "ok": null (no se acusa a producción).
Salida: JSON con --json (si no, el resumen en una línea). Código: 0 todo bien, 1 algo falla, 2 no se pudo revisar.
"""
import calendar
import importlib.util
import json
import re
import subprocess
import sys
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
RESOLVEDORES = ("1.1.1.1", "8.8.8.8", "9.9.9.9")
DEPLOYS_MIN = 60
HOST_RE = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.funnelchat\.(app|io|com)$")
# nombre del vigía -> cómo se lo decimos a una persona del equipo
LEGIBLE = {"chat": "chat web", "agent-chat": "chat de agentes", "conversations": "panel de conversaciones",
           "communities": "comunidades", "dashboard": "dashboard", "login": "login", "accounts": "cuentas",
           "stats": "estadísticas", "backoffice": "backoffice", "nova (assistant)": "Nova", "aiagents": "superagentes",
           "conversations-api": "API de conversaciones", "flows-api": "API de flujos", "accounts-api": "API de cuentas",
           "communities-api": "API de comunidades", "super-agents (ai-agent-api)": "API de superagentes",
           "nova-mcp": "MCP de Nova", "wapi (webhooks de WhatsApp)": "webhooks de WhatsApp", "pay (checkout)": "pagos",
           "ads": "ads"}


def _vigia():
    spec = importlib.util.spec_from_file_location("vigia_prod", str(PIPE / "vigia-prod.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def _leer(p, defecto):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return defecto


def dns(host):
    """{"host", "ok", "resolvedores": {ip_resolvedor: [respuestas] | "error"}}: ok si al menos 2 de 3 lo resuelven."""
    res = {}
    for r in RESOLVEDORES:
        try:
            out = subprocess.run(["dig", "+short", "+time=2", "+tries=1", f"@{r}", host, "A"], capture_output=True,
                                 text=True, timeout=6).stdout
            res[r] = [x for x in out.split() if x][:4]
        except Exception as e:
            res[r] = f"error: {type(e).__name__}"
    bien = sum(1 for v in res.values() if isinstance(v, list) and v)
    return {"host": host, "ok": bien >= 2, "resolvedores": res}


def estado_centinela(ahora):
    vig = _leer(ST / "vigia-prod.json", {})
    caidas = [{"parte": k, "desde": v.get("caido_desde"), "motivo": v.get("motivo")} for k, v in vig.items()
              if isinstance(v, dict) and v.get("caido_desde")]
    al = (_leer(ST / "centinela-alarmas.json", {}).get("alarmas") or {})
    alarmas = [{"alarma": k, "sev": v.get("sev")} for k, v in al.items()
               if isinstance(v, dict) and v.get("estado") == "ALARM" and v.get("sev") in ("P1", "P2")]
    deploys = []
    try:
        for linea in (ST / "deploy-ledger.jsonl").read_text().splitlines()[-200:]:
            try:
                d = json.loads(linea)
            except Exception:
                continue
            if d.get("ambiente") != "produccion":
                continue
            fin = d.get("fin") or d.get("inicio") or ""
            try:
                t = calendar.timegm(time.strptime(fin[:19], "%Y-%m-%dT%H:%M:%S"))
            except Exception:
                continue
            if ahora - t <= DEPLOYS_MIN * 60:
                deploys.append({"app": str(d.get("repo", "")).split(":")[-1], "fin": fin[:16], "conclusion": d.get("conclusion"),
                                "sha": str(d.get("sha") or "")[:8]})
    except Exception:
        pass
    return caidas, alarmas, deploys


def revisar(hosts_extra=()):
    ahora = time.time()
    v = _vigia()
    if not v.hay_internet():
        return {"ok": None, "sin_red": True, "at": int(ahora), "resumen": "el servidor de Jerry no tiene internet ahora: no pude revisar"}
    objetivos = [("api", n, u, e) for n, u, e in v.APIS] + [("front", n, u, None) for n, u in v.FRONTS]
    hosts = []
    for _, _, u, _ in objetivos:
        h = urllib.parse.urlsplit(u).netloc
        if h not in hosts:
            hosts.append(h)
    for h in hosts_extra:
        h = str(h or "").strip().lower()
        if HOST_RE.match(h) and h not in hosts:
            hosts.insert(0, h)
    with ThreadPoolExecutor(max_workers=24) as ex:
        fut_p = [(t, n, u, ex.submit(v.probar_api, n, u, e) if t == "api" else ex.submit(v.probar_front, n, u))
                 for t, n, u, e in objetivos]
        fut_d = [ex.submit(dns, h) for h in hosts]
        partes = []
        for t, n, u, f in fut_p:
            try:
                r = f.result(timeout=30)
            except Exception as e:
                r = {"ok": False, "motivo": f"no terminó: {type(e).__name__}", "s": None}
            partes.append({"tipo": t, "parte": n, "legible": LEGIBLE.get(n, n), "url": u, **r})
        dnss = []
        for f in fut_d:
            try:
                dnss.append(f.result(timeout=30))
            except Exception as e:
                dnss.append({"host": "?", "ok": False, "resolvedores": {}, "error": type(e).__name__})
    caidas, alarmas, deploys = estado_centinela(ahora)
    fallas = [p for p in partes if not p.get("ok")]
    dns_mal = [d for d in dnss if not d.get("ok")]
    p1 = [a for a in alarmas if a.get("sev") == "P1"]   # una P2 (p. ej. un scheduler parado) no es una caída: se informa
    ok = not fallas and not dns_mal and not p1
    if ok:
        resumen = (f"las {len(partes)} partes de la plataforma responden bien (chat web, panel, dashboard, login, Nova, "
                   f"superagentes y las APIs) y los {len(dnss)} dominios resuelven en 3 DNS públicos")
    else:
        trozos = []
        if fallas:
            trozos.append("no responde bien: " + "; ".join(f"{p['legible']} ({p.get('motivo')})" for p in fallas[:6]))
        if dns_mal:
            trozos.append("no resuelve el DNS de " + ", ".join(d["host"] for d in dns_mal[:6]))
        if p1:
            trozos.append("alarmas P1 activas: " + ", ".join(a["alarma"].replace("centinela-", "") for a in p1[:6]))
        resumen = ". ".join(trozos)
    otras = [a["alarma"].replace("centinela-", "") for a in alarmas if a.get("sev") != "P1"]
    return {"ok": ok, "sin_red": False, "otras_alarmas": otras, "at": int(ahora), "seg": round(time.time() - ahora, 1), "resumen": resumen,
            "fallas": [{"parte": p["parte"], "legible": p["legible"], "motivo": p.get("motivo")} for p in fallas],
            "dns_mal": [d["host"] for d in dns_mal], "alarmas": alarmas, "caidas_vigia": caidas, "deploys": deploys,
            "partes": partes, "dns": dnss}


def main(argv):
    hosts = [argv[i + 1] for i, a in enumerate(argv) if a == "--host" and i + 1 < len(argv)]
    try:
        r = revisar(hosts)
    except Exception as e:
        r = {"ok": None, "error": f"{type(e).__name__}: {str(e)[:200]}", "resumen": "no pude revisar la plataforma"}
    print(json.dumps(r, ensure_ascii=False) if "--json" in argv else r.get("resumen"))
    return 0 if r.get("ok") is True else (1 if r.get("ok") is False else 2)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
