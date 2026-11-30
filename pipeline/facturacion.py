#!/usr/bin/env python3
"""Facturas y pagos de clientes en Stripe y Hotmart, SOLO LECTURA (19-nov, Juan: «tiene los tokens de hotmart y stripe,
debería poder emitir las facturas que pidieron… cárgale las claves para que pueda hacerlo»).

Para que Jerry 2.0 conteste pedidos de soporte del tipo «el cliente no recibió su factura / no la puede descargar»: busca
el pago, trae la factura o el recibo que ya existe y baja el PDF. NO crea, finaliza, envía, cobra, reembolsa, cancela ni
cambia nada en Stripe ni en Hotmart: aquí solo hay GET (y el POST del token de Hotmart, que no cambia nada). Emitir una
factura nueva, reenviar correos al cliente o tocar una suscripción es decisión de Juan.
Es un freno para errores honestos, no una frontera: todo corre con el mismo usuario que tiene las claves.

Claves: ~/.hermes/secretos/{STRIPE_FN, STRIPE_FN_2, BASIC_HOTMART_FN, CLIENTID_HOTMART_FN, CLIENTSECRET_HOTMART_FN}.
Nunca se imprimen: toda salida pasa por tapar(), que reemplaza cualquier valor de clave por «***».

Uso:
  facturacion.py probar                                   qué claves hay y si responden (sin mostrar valores)
  facturacion.py stripe-clientes --email X                clientes de Stripe con ese correo
  facturacion.py stripe-facturas (--email X | --cliente cus_…) [--desde AAAA-MM-DD] [--hasta AAAA-MM-DD]
  facturacion.py stripe-pagos    (--email X | --cliente cus_…) [--desde …] [--hasta …]   cobros con su recibo
  facturacion.py stripe-pdf in_… [--salida DIR]           baja el PDF de una factura que ya existe (el de la emisión:
                                                          dice «Importe adeudado» aunque esté pagada)
  facturacion.py stripe-recibo (in_…|ch_…) [--salida DIR] baja el recibo de pago en PDF (dice «Pagado»)
                                                          stripe-pdf y stripe-recibo anotan cada PDF en el manifiesto
                                                          <salida>/.facturacion.json (19-nov): archivo, sha256, tipo
                                                          (factura|recibo), id, numero, monto, cuenta y fecha. Un encargo de
                                                          facturas (encargo.py --facturas) solo manda al grupo los PDFs que
                                                          figuran ahí con el mismo sha256.
  facturacion.py stripe-get /v1/<ruta> [k=v …]            cualquier GET de la API de Stripe (solo lectura)
  facturacion.py hotmart-compras [--email X] [--transaccion HP…] [--desde …] [--hasta …]
  facturacion.py hotmart-suscripciones --email X
  facturacion.py hotmart-get <ruta> [k=v …]               cualquier GET de developers.hotmart.com (solo lectura)
  --cuenta 1|2   con qué clave de Stripe (STRIPE_FN o STRIPE_FN_2); por defecto prueba las dos y junta lo que encuentre.
  --json         salida en JSON
"""
import argparse
import base64
import fcntl
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SECRETOS = Path.home() / ".hermes" / "secretos"
STRIPE_CLAVES = ("STRIPE_FN", "STRIPE_FN_2")
HOTMART_CLAVES = ("BASIC_HOTMART_FN", "CLIENTID_HOTMART_FN", "CLIENTSECRET_HOTMART_FN")
STRIPE_API = "https://api.stripe.com"
HOTMART_TOKEN = "https://api-sec-vlc.hotmart.com/security/oauth/token"
HOTMART_API = "https://developers.hotmart.com"
DESCARGAS = Path.home() / "pipeline" / "state" / "facturas"
MANIFIESTO = ".facturacion.json"   # 19-nov: lo que bajó esta herramienta en cada carpeta (lo mira encargo.py antes de mandar)
_VALORES: list = []


def leer_clave(nombre):
    f = SECRETOS / nombre
    try:
        v = f.read_text().strip()
    except OSError:
        return None
    if v and v not in _VALORES:
        _VALORES.append(v)
    return v or None


def tapar(s):
    s = str(s)
    for v in _VALORES:
        if len(v) >= 6:
            s = s.replace(v, "***")
    return s


def salir(msg, rc=1):
    print(tapar(msg), file=sys.stderr)
    sys.exit(rc)


def http(metodo, url, cabeceras=None, datos=None, timeout=60, binario=False):
    """(código, cuerpo). Nunca levanta con la URL (podría llevar una clave en la query)."""
    if metodo not in ("GET", "POST"):
        raise ValueError("solo GET (y el POST del token de Hotmart)")
    req = urllib.request.Request(url, data=datos, method=metodo, headers=cabeceras or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            cuerpo = r.read()
            return r.status, (cuerpo if binario else cuerpo.decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        try:
            cuerpo = e.read().decode("utf-8", "replace")
        except Exception:
            cuerpo = ""
        return e.code, cuerpo
    except Exception as e:
        return 0, f"{type(e).__name__}: {tapar(str(e))[:300]}"


def anotar_manifiesto(p, tipo, ident, numero, monto_txt, cuenta, fecha_txt):
    """19-nov: anota el PDF `p` en <su carpeta>/.facturacion.json (una lista; la entrada del mismo archivo se reemplaza),
    con su sha256, para que encargo.py sepa que lo bajó esta herramienta y que nadie lo cambió después. Con lock y escritura
    atómica."""
    m = p.parent / MANIFIESTO
    with (p.parent / (MANIFIESTO + ".lock")).open("a") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            lista = json.loads(m.read_text())
            lista = lista if isinstance(lista, list) else []
        except Exception:
            lista = []
        lista = [x for x in lista if isinstance(x, dict) and x.get("archivo") != p.name]
        lista.append({"archivo": p.name, "sha256": hashlib.sha256(p.read_bytes()).hexdigest(), "tipo": tipo, "id": ident,
                      "numero": numero, "monto": monto_txt, "cuenta": cuenta, "fecha": fecha_txt,
                      "bajado_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")})
        tmp = p.parent / (MANIFIESTO + ".tmp")
        tmp.write_text(json.dumps(lista, ensure_ascii=False, indent=1))
        tmp.replace(m)


# ---------------- Stripe (solo GET) ----------------

def stripe_claves(cuenta=None):
    nombres = STRIPE_CLAVES if not cuenta else (STRIPE_CLAVES[int(cuenta) - 1],)
    res = []
    for n in nombres:
        v = leer_clave(n)
        if v:
            res.append((n, v))
    if not res:
        salir("No hay clave de Stripe en ~/.hermes/secretos (STRIPE_FN / STRIPE_FN_2). Las pasa Juan con su comando.")
    return res


def tipo_stripe(v):
    modo = "live" if "_live_" in v else ("test" if "_test_" in v else "?")
    clase = {"sk": "secreta", "rk": "restringida", "pk": "publicable"}.get(v[:2], "?")
    return f"{clase} {modo}"


def stripe_get(clave, ruta, params=None):
    if not ruta.startswith("/v1/"):
        salir("La ruta de Stripe empieza con /v1/")
    q = urllib.parse.urlencode(params or {}, doseq=True)
    url = f"{STRIPE_API}{ruta}" + (f"?{q}" if q else "")
    cod, cuerpo = http("GET", url, {"Authorization": "Bearer " + clave, "Stripe-Version": "2024-06-20"})
    try:
        datos = json.loads(cuerpo)
    except Exception:
        datos = {"crudo": cuerpo[:500]}
    return cod, datos


def stripe_lista(clave, ruta, params, tope=300):
    """Pagina una lista de Stripe (has_more / starting_after)."""
    p, items = dict(params or {}), []
    p.setdefault("limit", 100)
    while True:
        cod, d = stripe_get(clave, ruta, p)
        if cod != 200:
            return cod, d, items
        datos = d.get("data") or []
        items += datos
        if not d.get("has_more") or not datos or len(items) >= tope:
            return cod, d, items
        p["starting_after"] = datos[-1]["id"]


def epoch(fecha, fin=False):
    if not fecha:
        return None
    d = datetime.strptime(fecha, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(d.timestamp()) + (86400 if fin else 0)


def fecha(ts):
    if not ts:
        return ""
    if ts > 10**11:   # milisegundos (Hotmart)
        ts = ts / 1000
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def monto(cent, moneda):
    if cent is None:
        return ""
    return f"{cent / 100:.2f} {str(moneda or '').upper()}"


def clientes_por_email(clave, email):
    cod, _, items = stripe_lista(clave, "/v1/customers", {"email": email})
    if cod != 200:
        return cod, []
    vistos = {c["id"] for c in items}
    # la búsqueda encuentra también correos con mayúsculas distintas
    cod2, d2 = stripe_get(clave, "/v1/customers/search", {"query": f"email:'{email}'", "limit": 100})
    if cod2 == 200:
        items += [c for c in d2.get("data") or [] if c["id"] not in vistos]
    return 200, items


def rango(args):
    r = {}
    if args.desde:
        r["created[gte]"] = epoch(args.desde)
    if args.hasta:
        r["created[lt]"] = epoch(args.hasta, fin=True)
    return r


def clientes_objetivo(args, clave):
    if args.cliente:
        return [{"id": args.cliente}]
    if not args.email:
        salir("Falta --email o --cliente")
    cod, cs = clientes_por_email(clave, args.email)
    if cod != 200:
        return []
    return cs


def cmd_probar(args):
    out = []
    for n in STRIPE_CLAVES:
        v = leer_clave(n)
        if not v:
            out.append(f"{n}: no está")
            continue
        cod, d = stripe_get(v, "/v1/invoices", {"limit": 1})
        estado = "responde" if cod == 200 else f"HTTP {cod} ({(d.get('error') or {}).get('message', '')[:80]})"
        out.append(f"{n}: clave {tipo_stripe(v)}, facturas: {estado}")
    falt = [n for n in HOTMART_CLAVES if not leer_clave(n)]
    if falt:
        out.append(f"Hotmart: faltan {', '.join(falt)}")
    else:
        tok, err = hotmart_token()
        out.append("Hotmart: token OK" if tok else f"Hotmart: sin token ({err})")
        if tok:
            cod, d = hotmart_get(tok, "/payments/api/v1/sales/history", {"max_results": 1})
            out.append(f"Hotmart ventas: {'responde' if cod == 200 else f'HTTP {cod}'}")
    print(tapar("\n".join(out)))


def cmd_stripe_clientes(args):
    res = []
    for n, v in stripe_claves(args.cuenta):
        cod, cs = clientes_por_email(v, args.email)
        if cod != 200:
            res.append({"cuenta": n, "error": f"HTTP {cod}"})
        for c in cs:
            res.append({"cuenta": n, "id": c["id"], "nombre": c.get("name"), "email": c.get("email"),
                        "creado": fecha(c.get("created")), "moneda": c.get("currency"),
                        "metadata": c.get("metadata") or {}})
    mostrar(res, args)


def cmd_stripe_facturas(args):
    res = []
    for n, v in stripe_claves(args.cuenta):
        for c in clientes_objetivo(args, v):
            cod, d, items = stripe_lista(v, "/v1/invoices", {"customer": c["id"], **rango(args)})
            if cod != 200:
                res.append({"cuenta": n, "cliente": c["id"], "error": f"HTTP {cod}: {(d.get('error') or {}).get('message', '')[:120]}"})
                continue
            for f in items:
                res.append({"cuenta": n, "cliente": c["id"], "factura": f["id"], "numero": f.get("number"),
                            "fecha": fecha(f.get("created")), "estado": f.get("status"),
                            "total": monto(f.get("total"), f.get("currency")),
                            "pagado": monto(f.get("amount_paid"), f.get("currency")),
                            "descripcion": "; ".join((li.get("description") or "")[:80] for li in (f.get("lines") or {}).get("data") or [])[:200],
                            "enlace": f.get("hosted_invoice_url"), "pdf": f.get("invoice_pdf")})
    mostrar(res, args)


def cmd_stripe_pagos(args):
    res = []
    for n, v in stripe_claves(args.cuenta):
        for c in clientes_objetivo(args, v):
            cod, d, items = stripe_lista(v, "/v1/charges", {"customer": c["id"], **rango(args)})
            if cod != 200:
                res.append({"cuenta": n, "cliente": c["id"], "error": f"HTTP {cod}"})
                continue
            for ch in items:
                res.append({"cuenta": n, "cliente": c["id"], "cobro": ch["id"], "fecha": fecha(ch.get("created")),
                            "monto": monto(ch.get("amount"), ch.get("currency")), "estado": ch.get("status"),
                            "reembolsado": monto(ch.get("amount_refunded"), ch.get("currency")) if ch.get("amount_refunded") else "",
                            "factura": ch.get("invoice"), "descripcion": (ch.get("description") or "")[:120],
                            "recibo": ch.get("receipt_url"), "recibo_numero": ch.get("receipt_number")})
    mostrar(res, args)


def cmd_stripe_pdf(args):
    if not re.fullmatch(r"in_[A-Za-z0-9]+", args.factura):
        salir("Esperaba un id de factura in_…")
    for n, v in stripe_claves(args.cuenta):
        cod, f = stripe_get(v, f"/v1/invoices/{args.factura}")
        if cod != 200:
            continue
        url = f.get("invoice_pdf")
        if not url:
            salir(f"La factura {args.factura} no tiene PDF (estado {f.get('status')}): un borrador no tiene PDF.")
        cod, cuerpo = http("GET", url, binario=True, timeout=120)
        if cod != 200 or not cuerpo[:5] == b"%PDF-":
            salir(f"No pude bajar el PDF (HTTP {cod})")
        salida = Path(args.salida or DESCARGAS)
        salida.mkdir(parents=True, exist_ok=True)
        nombre = re.sub(r"[^A-Za-z0-9._-]", "_", f.get("number") or args.factura) + ".pdf"
        p = salida / nombre
        p.write_bytes(cuerpo)
        anotar_manifiesto(p, "factura", f["id"], f.get("number") or f["id"], monto(f.get("total"), f.get("currency")), n,
                          fecha(f.get("created")))
        print(tapar(f"{p}  ({len(cuerpo)} bytes; factura {f.get('number')} de {fecha(f.get('created'))}, "
                    f"{monto(f.get('total'), f.get('currency'))}, {f.get('status')}, cuenta {n})"))
        return
    salir(f"No encontré la factura {args.factura} en ninguna cuenta de Stripe")


def cmd_stripe_recibo(args):
    """El recibo de pago en PDF (dice «Pagado»). El PDF de la factura es el de cuando se emitió: muestra «Importe
    adeudado» y «Pagar por Internet» aunque ya esté pagada; al cliente conviene mandarle los dos."""
    ident = args.id
    if not re.fullmatch(r"(in|ch)_[A-Za-z0-9]+", ident):
        salir("Esperaba un id de factura in_… o de cobro ch_…")
    for n, v in stripe_claves(args.cuenta):
        if ident.startswith("in_"):
            cod, f = stripe_get(v, f"/v1/invoices/{ident}", {"expand[]": "charge"})
            if cod != 200:
                continue
            ch, numero = f.get("charge") or {}, f.get("number") or ident
            if isinstance(ch, str):
                cod, ch = stripe_get(v, f"/v1/charges/{ch}")
        else:
            cod, ch = stripe_get(v, f"/v1/charges/{ident}")
            if cod != 200:
                continue
            numero = ident
            if ch.get("invoice"):
                c2, f = stripe_get(v, f"/v1/invoices/{ch['invoice']}")
                numero = (f.get("number") if c2 == 200 else None) or ident
        if not ch or ch.get("status") != "succeeded" or not ch.get("receipt_url"):
            salir(f"{ident}: no hay un cobro exitoso con recibo (estado {ch.get('status') if ch else 'sin cobro'})")
        u = urllib.parse.urlsplit(ch["receipt_url"])
        url = urllib.parse.urlunsplit((u.scheme, u.netloc, u.path.rstrip("/") + "/pdf", u.query, ""))
        cod, cuerpo = http("GET", url, binario=True, timeout=120)
        if cod != 200 or cuerpo[:5] != b"%PDF-":
            salir(f"No pude bajar el PDF del recibo (HTTP {cod})")
        salida = Path(args.salida or DESCARGAS)
        salida.mkdir(parents=True, exist_ok=True)
        p = salida / ("Recibo-" + re.sub(r"[^A-Za-z0-9._-]", "_", numero) + ".pdf")
        p.write_bytes(cuerpo)
        anotar_manifiesto(p, "recibo", ch["id"], numero, monto(ch.get("amount"), ch.get("currency")), n,
                          fecha(ch.get("created")))
        print(tapar(f"{p}  ({len(cuerpo)} bytes; recibo del cobro {ch['id']} de {fecha(ch.get('created'))}, "
                    f"{monto(ch.get('amount'), ch.get('currency'))}, reembolsado {monto(ch.get('amount_refunded') or 0, ch.get('currency'))}, cuenta {n})"))
        return
    salir(f"No encontré {ident} en ninguna cuenta de Stripe")


def cmd_stripe_get(args):
    params = {}
    for kv in args.params:
        k, _, val = kv.partition("=")
        params.setdefault(k, []).append(val)
    for n, v in stripe_claves(args.cuenta):
        cod, d = stripe_get(v, args.ruta, params)
        print(tapar(json.dumps({"cuenta": n, "http": cod, "respuesta": d}, ensure_ascii=False, indent=1)))


# ---------------- Hotmart (solo GET) ----------------

def hotmart_token():
    basic, cid, csec = (leer_clave(n) for n in HOTMART_CLAVES)
    if not (basic and cid and csec):
        return None, "faltan claves de Hotmart"
    basic = basic if basic.lower().startswith("basic ") else "Basic " + basic
    q = urllib.parse.urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": csec})
    cod, cuerpo = http("POST", f"{HOTMART_TOKEN}?{q}", {"Authorization": basic, "Content-Type": "application/json"}, datos=b"")
    if cod != 200:
        return None, f"HTTP {cod}"
    try:
        tok = json.loads(cuerpo)["access_token"]
    except Exception:
        return None, "respuesta sin access_token"
    _VALORES.append(tok)
    return tok, None


def hotmart_get(tok, ruta, params=None):
    if not ruta.startswith("/"):
        ruta = "/" + ruta
    q = urllib.parse.urlencode(params or {}, doseq=True)
    cod, cuerpo = http("GET", f"{HOTMART_API}{ruta}" + (f"?{q}" if q else ""),
                       {"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        return cod, json.loads(cuerpo)
    except Exception:
        return cod, {"crudo": cuerpo[:500]}


def hotmart_lista(tok, ruta, params, tope=500):
    p, items = dict(params), []
    p.setdefault("max_results", 100)
    while True:
        cod, d = hotmart_get(tok, ruta, p)
        if cod != 200:
            return cod, d, items
        items += d.get("items") or []
        nxt = (d.get("page_info") or {}).get("next_page_token")
        if not nxt or len(items) >= tope:
            return cod, d, items
        p["page_token"] = nxt


def token_o_salir():
    tok, err = hotmart_token()
    if not tok:
        salir(f"Hotmart: {err}")
    return tok


def cmd_hotmart_compras(args):
    tok = token_o_salir()
    p = {}
    if args.email:
        p["buyer_email"] = args.email
    if args.transaccion:
        p["transaction"] = args.transaccion
    # sin fechas, Hotmart solo mira los últimos 30 días
    p["start_date"] = (epoch(args.desde) if args.desde else int(time.time()) - 400 * 86400) * 1000
    p["end_date"] = (epoch(args.hasta, fin=True) if args.hasta else int(time.time()) + 86400) * 1000
    res = []
    for st in ([args.estado] if args.estado else [None]):
        q = dict(p, **({"transaction_status": st} if st else {}))
        cod, d, items = hotmart_lista(tok, "/payments/api/v1/sales/history", q)
        if cod != 200:
            res.append({"error": f"HTTP {cod}: {str(d)[:200]}"})
        for it in items:
            pu, b = it.get("purchase") or {}, it.get("buyer") or {}
            pr = pu.get("price") or {}
            res.append({"transaccion": pu.get("transaction"), "fecha": fecha(pu.get("order_date")),
                        "aprobada": fecha(pu.get("approved_date")), "estado": pu.get("status"),
                        "monto": f"{pr.get('value')} {pr.get('currency_code')}", "recurrencia": pu.get("recurrency_number"),
                        "comprador": b.get("name"), "email": b.get("email"),
                        "producto": (it.get("product") or {}).get("name"), "oferta": (pu.get("offer") or {}).get("code")})
    mostrar(res, args)


def cmd_hotmart_suscripciones(args):
    tok = token_o_salir()
    cod, d, items = hotmart_lista(tok, "/payments/api/v1/subscriptions", {"subscriber_email": args.email})
    if cod != 200:
        salir(f"HTTP {cod}: {str(d)[:200]}")
    res = []
    for s in items:
        res.append({"suscriptor": s.get("subscriber_code"), "estado": s.get("status"), "plan": (s.get("plan") or {}).get("name", "").strip(),
                    "alta": fecha(s.get("accession_date")), "fin": fecha(s.get("end_accession_date")),
                    "monto": f"{(s.get('price') or {}).get('value')} {(s.get('price') or {}).get('currency_code')}",
                    "transaccion_inicial": s.get("transaction")})
    mostrar(res, args)


def cmd_hotmart_get(args):
    tok = token_o_salir()
    params = {}
    for kv in args.params:
        k, _, val = kv.partition("=")
        params.setdefault(k, []).append(val)
    cod, d = hotmart_get(tok, args.ruta, params)
    print(tapar(json.dumps({"http": cod, "respuesta": d}, ensure_ascii=False, indent=1)))


def mostrar(res, args):
    if args.json:
        print(tapar(json.dumps(res, ensure_ascii=False, indent=1)))
        return
    if not res:
        print("Nada encontrado.")
        return
    for r in res:
        print(tapar(" · ".join(f"{k}: {v}" for k, v in r.items() if v not in (None, "", {}, []))))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Facturas y pagos en Stripe y Hotmart, solo lectura")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--cuenta", choices=("1", "2"))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("probar")
    s = sub.add_parser("stripe-clientes"); s.add_argument("--email", required=True)
    for nombre in ("stripe-facturas", "stripe-pagos"):
        s = sub.add_parser(nombre)
        s.add_argument("--email"); s.add_argument("--cliente"); s.add_argument("--desde"); s.add_argument("--hasta")
    s = sub.add_parser("stripe-pdf"); s.add_argument("factura"); s.add_argument("--salida")
    s = sub.add_parser("stripe-recibo"); s.add_argument("id"); s.add_argument("--salida")
    s = sub.add_parser("stripe-get"); s.add_argument("ruta"); s.add_argument("params", nargs="*")
    s = sub.add_parser("hotmart-compras")
    s.add_argument("--email"); s.add_argument("--transaccion"); s.add_argument("--desde"); s.add_argument("--hasta")
    s.add_argument("--estado", help="APPROVED, COMPLETE, CANCELLED, REFUNDED, CHARGEBACK… (por defecto, lo que Hotmart da sin filtro)")
    s = sub.add_parser("hotmart-suscripciones"); s.add_argument("--email", required=True)
    s = sub.add_parser("hotmart-get"); s.add_argument("ruta"); s.add_argument("params", nargs="*")
    args = ap.parse_args(argv)
    {"probar": cmd_probar, "stripe-clientes": cmd_stripe_clientes, "stripe-facturas": cmd_stripe_facturas,
     "stripe-pagos": cmd_stripe_pagos, "stripe-pdf": cmd_stripe_pdf, "stripe-recibo": cmd_stripe_recibo,
     "stripe-get": cmd_stripe_get,
     "hotmart-compras": cmd_hotmart_compras, "hotmart-suscripciones": cmd_hotmart_suscripciones,
     "hotmart-get": cmd_hotmart_get}[args.cmd](args)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except SystemExit:
        raise
    except Exception as e:   # nunca un traceback con una URL que lleve una clave
        salir(f"error: {type(e).__name__}: {e}")
