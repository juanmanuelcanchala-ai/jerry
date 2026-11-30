"""Lectura de la salud de la mensajería para Fischer. SOLO lectura: métricas agregadas de insights y la API de Z-API.

Clave: ~/.hermes/salud-mensajeria.env (INSIGHTS_TOKEN, ZAPI_TOKEN, ZAPI_CLIENT_TOKEN), aparte de ~/.hermes/.env para que la use
solo el agente de Salud de mensajería. INSIGHTS_TOKEN es un Sanctum admin (login de Horacio, 20-oct); el gate can:admin de
metrics/devices/* lo exige. ZAPI_TOKEN es el token de integrador de Z-API: también sirve para crear y cancelar instancias, así
que acá la única ruta es listar instancias (en Z-API desconectar, reiniciar y cerrar sesión son GET: no se agregan rutas por
método). El token de la bóveda (20-oct) solo ve 15 instancias de prueba sin pagar ni conectar, no las de producción: sirve
para saber si Z-API responde. La salud de Z-API en producción sale de insights (proveedores 1 y 4).

Nunca se piden raw-errors, live-errors ni drill-down de insights: traen el payload de los mensajes y teléfonos. Los tokens de
cada instancia se descartan al leer la lista.
"""
import json, os, pwd, re, time, urllib.error, urllib.parse, urllib.request
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
CLAVE_F = HOME / ".hermes" / "salud-mensajeria.env"
INSIGHTS = "https://insights-api.funnelchat.app/api/v1/metrics/devices/"
ZAPI = "https://api.z-api.io"
# solo agregados sin PII
INSIGHTS_LECTURA = {"rollup-freshness", "provider-health", "possible-bans", "shadow-bans", "burning-chain", "session",
                    "client-reasons", "operation-mix", "provider-changes", "rotation"}
# 21-oct: el id 3 es FunApi desde el 9-mar (wapi-gateway 68d2f7a); insights todavía lo rotula «uazapi»
PROVEEDORES = {1: "Z-API", 2: "Meta", 3: "FunApi", 4: "Z-API Lite"}
SEGUROS = ("id", "created", "due", "paymentStatus", "whatsappConnected", "phoneConnected", "middleware")


def _clave():
    k = {n: v.strip().strip('"') for n, v in re.findall(r"^([A-Z_]+)=(.*)$", CLAVE_F.read_text(), re.M)}
    falta = [n for n in ("INSIGHTS_TOKEN", "ZAPI_TOKEN", "ZAPI_CLIENT_TOKEN") if not k.get(n)]
    if falta:
        raise RuntimeError(f"faltan {', '.join(falta)} en {CLAVE_F}")
    return k


def _get(url, cab, intentos=3, espera=20):
    for i in range(intentos):
        req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "fischer-salud-mensajeria", **cab})
        try:
            with urllib.request.urlopen(req, timeout=espera) as r:
                return json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            if e.code in (429, 502, 503, 504) and i < intentos - 1:
                time.sleep(3 * (i + 1))
                continue
            cuerpo = e.read()[:200].decode(errors="replace")
            raise RuntimeError(f"HTTP {e.code} en {url.split('?')[0].split('/token/')[0]}: {cuerpo}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            if i < intentos - 1:
                time.sleep(3 * (i + 1))
                continue
            raise RuntimeError(f"sin respuesta de {urllib.parse.urlsplit(url).netloc}: {e}") from None


def insights(ruta, **params):
    """GET de un agregado de insights (metrics/devices/<ruta>)."""
    if ruta not in INSIGHTS_LECTURA:
        raise ValueError(f"mensajeria_ro: {ruta} no está en la lista de lectura de insights")
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return _get(INSIGHTS + ruta + ("?" + q if q else ""), {"Authorization": "Bearer " + _clave()["INSIGHTS_TOKEN"]}, espera=60)


def instancias(por_pagina=100, max_paginas=20):
    """Instancias del integrador de Z-API, sin el token de cada una: [{id, created, due, paymentStatus, whatsappConnected, ...}].
    Sirve sobre todo para saber si la API de Z-API responde."""
    k = _clave()
    todas, pagina = [], 1
    while pagina <= max_paginas:
        r = _get(f"{ZAPI}/instances?page={pagina}&pageSize={por_pagina}", {"Authorization": "Bearer " + k["ZAPI_TOKEN"]})
        filas = (r or {}).get("content") if isinstance(r, dict) else r
        if not filas:
            break
        todas += [{c: f.get(c) for c in SEGUROS} for f in filas]
        total_pag = (r or {}).get("totalPage") if isinstance(r, dict) else None
        if (total_pag and pagina >= int(total_pag)) or len(filas) < por_pagina:
            break
        pagina += 1
    return todas
