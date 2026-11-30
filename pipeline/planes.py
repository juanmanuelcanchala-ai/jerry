#!/usr/bin/env python3
"""planes.py: cambios de plan de clientes, siempre por los flujos del producto.

Pedido de Juan (29-nov): «esto lo debe poder hacer Jerry cuando Alejandro se lo pida».
Lo usan los encargos de quien tiene "planes": true en personas.json; hoy, Alejandro.

    planes.py ver <correo|id>                          plan, proveedor, vencimiento, solicitudes de cambio, últimos pagos
                                                       y qué hacer
    planes.py planes                                   los planes que se ofrecen hoy (id, nombre, precio, Hotmart/Stripe)
    planes.py trabadas                                 solicitudes de Hotmart que se ejecutaron y quedaron abiertas
    planes.py destrabar <solicitud> --nota T [--si]    cierra una solicitud que Hotmart ya cobró y quedó «pendiente»
    planes.py confirmar <solicitud> --nota T [--si]    «Confirmar» del backoffice: aplica una solicitud pendiente
    planes.py fallida <solicitud> [--nota T] [--si]    «Marcar fallida» del backoffice (no aplica nada)

Cómo funciona:
- Sin --si no cambia nada: solo dice qué haría.
- Con --si usa la API de admin de accounts con el usuario de Jerry (id 00000, token en
  ~/.hermes/secretos/FC_ACCOUNTS_ADMIN_TOKEN_JERRY). Las mismas validaciones que el backoffice; nunca «force».
- Cada cambio queda anotado en ~/pipeline/state/planes.jsonl.
- Con state/planes-off no hace ningún cambio.

Lo que NO hace, ni se hace de otra forma:
- cobrar, reembolsar o anular facturas;
- cancelar suscripciones o cambiar precios;
- tocar Stripe o Hotmart;
- escribir en la base de datos;
- usar el .env de producción.

Clientes de Hotmart o Stripe: el cambio de plan lo hace el propio cliente en Facturación → Cambiar plan, porque ahí
se cobra. Jerry deja la cuenta lista (por ejemplo, con `destrabar`) y le explica los pasos.

Salidas:
- 0: bien.
- 2: no corresponde; el porqué va en el mensaje.
- 3: el backoffice no lo deja hacer todavía.
- 4: apagado.
- 1: error.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
PIPE = HOME / "pipeline"
ST = PIPE / "state"
BDRO = PIPE / "bd-ro.py"
TOKEN = HOME / ".hermes" / "secretos" / "FC_ACCOUNTS_ADMIN_TOKEN_JERRY"
API = os.environ.get("PLANES_API", "https://accounts-api.funnelchat.app/api")
REGISTRO = ST / "planes.jsonl"
ENCARGO_HOTMART = "1129-194435"   # el que arregla el error de las solicitudes de Hotmart que quedan abiertas
PROVEEDOR = {1: "Stripe", 2: "Hotmart", 3: "Manual", None: "sin proveedor"}
CORREO_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
EJECUTADA = "JSON_UNQUOTE(JSON_EXTRACT(r.metadata, '$.hotmart_switch_plan.executed_at'))"


class NoCorresponde(Exception):
    """Lo pedido no corresponde (salida 2): el texto explica por qué."""


def bd(sql):
    p = subprocess.run([sys.executable, str(BDRO), "accounts", sql, "--max", "50"], capture_output=True, text=True,
                       timeout=120)
    try:
        d = json.loads(p.stdout)
    except Exception:
        raise RuntimeError(f"bd-ro.py no respondió bien: {(p.stderr or p.stdout)[:200]}")
    if d.get("error"):
        raise RuntimeError(f"bd-ro.py: {d['error']}")
    return d.get("filas") or []


def api(metodo, ruta, cuerpo=None):
    """(código HTTP, json). El token solo vive en este proceso: nunca se imprime ni va a un log."""
    t = TOKEN.read_text().strip()
    req = urllib.request.Request(f"{API}/{ruta.lstrip('/')}", method=metodo,
                                 data=json.dumps(cuerpo).encode() if cuerpo is not None else None,
                                 headers={"Authorization": f"Bearer {t}", "Accept": "application/json",
                                          "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}


def apagado():
    return (ST / "planes-off").exists()


def anotar(**k):
    ST.mkdir(parents=True, exist_ok=True)
    with REGISTRO.open("a") as f:
        f.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "encargo": os.environ.get("JERRY_ENCARGO") or None, **k}, ensure_ascii=False) + "\n")


def donde_usuario(quien):
    q = str(quien).strip()
    if q.isdigit():
        return f"u.id = {int(q)}"
    if CORREO_RE.match(q):
        return f"u.email = '{q.lower()}'"
    raise NoCorresponde(f"«{q}» no es un correo ni un id de cuenta")


def usuario(quien):
    filas = bd("SELECT u.id, u.owner_id, u.plan_id, u.plan_name, u.payment_provider, u.payment_till, u.trial, u.status "
               f"FROM users u WHERE {donde_usuario(quien)} LIMIT 2")
    if not filas:
        raise NoCorresponde(f"no hay ninguna cuenta con «{quien}»")
    u = filas[0]
    if u.get("owner_id"):
        raise NoCorresponde(f"«{quien}» es un agente de la cuenta {u['owner_id']}: el plan es del dueño (usa su id)")
    return u


def solicitud(sid):
    filas = bd("SELECT r.id, r.user_id, r.type, r.status, r.from_provider, r.from_plan_id, r.to_plan_id, r.created_at, "
               f"{EJECUTADA} AS ejecutada, u.plan_id AS plan_actual, "
               "(SELECT MAX(p.created_at) FROM payments p WHERE p.user_id = r.user_id AND p.payment_event = "
               "'PURCHASE_APPROVED' AND p.created_at >= r.created_at) AS cobro_despues "
               f"FROM billing_change_requests r JOIN users u ON u.id = r.user_id WHERE r.id = {int(sid)}")
    if not filas:
        raise NoCorresponde(f"no existe la solicitud {sid}")
    return filas[0]


def diagnostico(r):
    """Qué es esta solicitud de cambio y qué se hace con ella."""
    if r["type"] != "plan_change":
        return "otra", "no es un cambio de plan (es una baja): no es de esta herramienta"
    if r["status"] != "pending":
        return "cerrada", f"ya está cerrada ({r['status']})"
    if r.get("ejecutada") and int(r["plan_actual"] or 0) == int(r["to_plan_id"] or -1):
        if r.get("cobro_despues"):
            return "trabada", ("Hotmart ya hizo el cambio y lo cobró, pero quedó abierta y le bloquea pedir otro cambio: "
                               f"`planes.py destrabar {r['id']}`")
        return "aplicada_sin_cobro", ("ya tiene el plan nuevo pero no veo el cobro: no la cierres, pásalo "
                                      f"(encargo {ENCARGO_HOTMART})")
    if r.get("ejecutada"):
        return "no_aplicada", ("Hotmart la dio por hecha pero la cuenta sigue con otro plan: no la toques, pásalo "
                               f"(encargo {ENCARGO_HOTMART})")
    return "en_curso", "en curso: el cambio se aplica solo cuando se apruebe el cobro"


def nombre_plan(pid):
    if not pid:
        return "?"
    f = bd(f"SELECT description, tier FROM plans WHERE id = {int(pid)}")
    return (f[0].get("description") or f[0].get("tier") or str(pid)) if f else str(pid)


def ver(quien):
    u = usuario(quien)
    sol = bd("SELECT r.id, r.type, r.status, r.from_provider, r.from_plan_id, r.to_plan_id, r.created_at, r.resolved_at, "
             f"{EJECUTADA} AS ejecutada, u.plan_id AS plan_actual, "
             "(SELECT MAX(p.created_at) FROM payments p WHERE p.user_id = r.user_id AND p.payment_event = "
             "'PURCHASE_APPROVED' AND p.created_at >= r.created_at) AS cobro_despues "
             f"FROM billing_change_requests r JOIN users u ON u.id = r.user_id WHERE r.user_id = {int(u['id'])} "
             "ORDER BY r.id DESC LIMIT 10")
    pagos = bd("SELECT created_at, plan_name, plan_value, plan_currency_code, payment_event FROM payments "
               f"WHERE user_id = {int(u['id'])} ORDER BY id DESC LIMIT 5")
    lineas = [f"Cuenta {u['id']}: {u.get('plan_name') or nombre_plan(u.get('plan_id'))} (plan {u.get('plan_id')}), "
              f"paga por {PROVEEDOR.get(u.get('payment_provider'), u.get('payment_provider'))}, "
              f"vence {u.get('payment_till')}{' · en prueba' if u.get('trial') else ''}"]
    bloquean = []
    for r in sol:
        _clase, que = diagnostico(r)
        if r["type"] == "plan_change" and (r["status"] == "pending" or (r["status"] in ("failed", "reverted")
                                                                         and r.get("ejecutada"))):
            bloquean.append(r["id"])
        lineas.append(f"- solicitud {r['id']} ({r['type']}, {r['status']}, {r['from_provider']}): "
                      f"{nombre_plan(r['from_plan_id'])} → {nombre_plan(r['to_plan_id'])}, pedida {r['created_at']}"
                      f"{', ejecutada en Hotmart ' + str(r['ejecutada'])[:16] if r.get('ejecutada') else ''}: {que}")
    if not sol:
        lineas.append("- no tiene solicitudes de cambio de plan ni de baja")
    lineas.append("Últimos pagos: " + ("; ".join(f"{p['created_at'][:10]} {p['plan_name']} {p['plan_value']} "
                                                 f"{p['plan_currency_code']} ({p['payment_event']})" for p in pagos)
                                       or "ninguno"))
    prov = u.get("payment_provider")
    if bloquean:
        lineas.append(f"Hoy NO puede pedir un cambio de plan: lo bloquea(n) la(s) solicitud(es) {bloquean}.")
    elif prov in (1, 2):
        lineas.append("Puede cambiar de plan él mismo en Facturación → Cambiar plan (ahí se le cobra).")
    else:
        lineas.append("No paga por Stripe ni Hotmart: un cambio de plan es una decisión de Juan (no es de esta "
                      "herramienta).")
    print("\n".join(lineas))
    return 0


def planes():
    for p in bd("SELECT id, description, tier, payment_amount, currency, offer_code IS NOT NULL AS hotmart, "
                "stripe_price_id IS NOT NULL AS stripe FROM plans WHERE deleted_at IS NULL AND show_on_dashboard = 1 "
                "ORDER BY payment_amount"):
        print(f"{p['id']}: {p['description'] or p['tier']} — {p['payment_amount']} {p['currency']}/mes"
              f"{' · Hotmart' if p['hotmart'] else ''}{' · Stripe' if p['stripe'] else ''}")
    return 0


def trabadas():
    filas = bd("SELECT r.id, r.user_id, r.status, r.created_at, r.from_plan_id, r.to_plan_id, "
               f"{EJECUTADA} AS ejecutada, u.plan_id AS plan_actual, r.type, "
               "(SELECT MAX(p.created_at) FROM payments p WHERE p.user_id = r.user_id AND p.payment_event = "
               "'PURCHASE_APPROVED' AND p.created_at >= r.created_at) AS cobro_despues "
               "FROM billing_change_requests r JOIN users u ON u.id = r.user_id "
               "WHERE r.type = 'plan_change' AND r.from_provider = 'hotmart' AND r.status = 'pending' "
               f"AND {EJECUTADA} IS NOT NULL ORDER BY r.created_at")
    for r in filas:
        clase, que = diagnostico(r)
        print(f"{r['id']} (cuenta {r['user_id']}, pedida {r['created_at'][:10]}): {clase} — {que}")
    print(f"{len(filas)} solicitud(es)")
    return 0


def _escribir(verbo, sid, ruta, cuerpo, si, previo):
    if not si:
        print(f"(en seco) haría POST {ruta} con la nota «{cuerpo.get('note') or ''}». Repite con --si para hacerlo.")
        return 0
    if apagado():
        print("planes.py está apagado (state/planes-off): no hago cambios.")
        return 4
    codigo, d = api("POST", ruta, cuerpo)
    anotar(verbo=verbo, solicitud=int(sid), nota=cuerpo.get("note"), http=codigo, respuesta=d, antes=previo)
    if codigo == 200:
        print(f"Listo: la solicitud {sid} quedó {d.get('status')}.")
        return 0
    err = d.get("error") or d.get("message") or str(d)[:200]
    if err == "BILLING_CHANGE_REQUEST_STALE_ORIGIN" and verbo == "destrabar":
        print(f"El backoffice todavía no deja cerrar esta (el plan ya cambió y su «Confirmar» la rechaza). Es el "
              f"error de Hotmart que arregla el encargo {ENCARGO_HOTMART}. Hasta que salga, la cierra el operador: "
              f"pásalo como «Me bloquea: la solicitud {sid} de Hotmart está trabada».")
        return 3
    print(f"El backoffice no lo dejó (HTTP {codigo}): {err}")
    return 3 if codigo == 422 else 1


def destrabar(sid, nota, si):
    r = solicitud(sid)
    clase, que = diagnostico(r)
    if clase != "trabada":
        raise NoCorresponde(f"la solicitud {sid} no está trabada así: {que}")
    if not nota:
        raise NoCorresponde("falta --nota (qué pasó y quién lo pidió)")
    return _escribir("destrabar", sid, f"admin/billing-change-requests/{int(sid)}/confirm", {"note": nota}, si, r)


def confirmar(sid, nota, si):
    r = solicitud(sid)
    if r["type"] != "plan_change" or r["status"] != "pending":
        raise NoCorresponde(f"la solicitud {sid} no es un cambio de plan pendiente ({r['type']}, {r['status']})")
    if not nota:
        raise NoCorresponde("falta --nota (qué pasó y quién lo pidió)")
    return _escribir("confirmar", sid, f"admin/billing-change-requests/{int(sid)}/confirm", {"note": nota}, si, r)


def fallida(sid, nota, si):
    r = solicitud(sid)
    if r["type"] != "plan_change" or r["status"] != "pending":
        raise NoCorresponde(f"la solicitud {sid} no es un cambio de plan pendiente ({r['type']}, {r['status']})")
    if r.get("ejecutada"):
        raise NoCorresponde(f"la solicitud {sid} ya se ejecutó en Hotmart: marcarla fallida la deja bloqueada igual "
                            f"(usa `destrabar` si ya se cobró; si no, pásalo, encargo {ENCARGO_HOTMART})")
    return _escribir("fallida", sid, f"admin/billing-change-requests/{int(sid)}/mark-failed", {"note": nota or None}, si,
                     r)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="planes.py", description=(__doc__ or "").split("\n\n")[0])
    sub = ap.add_subparsers(dest="verbo", required=True)
    sub.add_parser("ver").add_argument("quien")
    sub.add_parser("planes")
    sub.add_parser("trabadas")
    for v in ("destrabar", "confirmar", "fallida"):
        s = sub.add_parser(v)
        s.add_argument("solicitud", type=int)
        s.add_argument("--nota", default="")
        s.add_argument("--si", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.verbo == "ver":
            return ver(a.quien)
        if a.verbo == "planes":
            return planes()
        if a.verbo == "trabadas":
            return trabadas()
        return {"destrabar": destrabar, "confirmar": confirmar, "fallida": fallida}[a.verbo](a.solicitud, a.nota.strip(),
                                                                                            a.si)
    except NoCorresponde as e:
        print(f"No corresponde: {e}")
        return 2
    except Exception as e:
        print(f"Error: {str(e)[:300]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
