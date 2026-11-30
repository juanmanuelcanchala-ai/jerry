import importlib.util, io, json, sys, tempfile, contextlib
from pathlib import Path
spec = importlib.util.spec_from_file_location("f", sys.argv[1]); f = importlib.util.module_from_spec(spec); spec.loader.exec_module(f)
tmp = Path(tempfile.mkdtemp()); f.SECRETOS = tmp; f.DESCARGAS = tmp / "out"
(tmp / "STRIPE_FN").write_text("sk_live_SECRETOSTRIPE123\n")
for n in f.HOTMART_CLAVES: (tmp / n).write_text(f"VALOR-{n}-SECRETO")
llamadas = []
def http_falso(metodo, url, cab=None, datos=None, timeout=60, binario=False):
    llamadas.append((metodo, url, cab))
    assert metodo in ("GET", "POST")
    if "oauth/token" in url:
        assert metodo == "POST"
        return 200, json.dumps({"access_token": "TOKENHOTMART999"})
    if "/v1/customers/search" in url: return 200, json.dumps({"data": []})
    if "/v1/customers" in url: return 200, json.dumps({"data": [{"id": "cus_1", "name": "BV", "email": "a@b.com", "created": 1791994675}], "has_more": False})
    if "/v1/invoices/in_1" in url: return 200, json.dumps({"id": "in_1", "number": "AB-0001", "invoice_pdf": "https://pay.stripe.com/pdf", "status": "paid", "total": 9900, "currency": "usd", "created": 1791994675, "charge": {"id": "ch_1", "status": "succeeded", "receipt_url": "https://pay.stripe.com/receipts/invoices/ABC?s=ap", "amount": 9900, "amount_refunded": 0, "currency": "usd", "created": 1791994675}})
    if "pay.stripe.com/pdf" in url: return 200, b"%PDF-1.4 falso"
    if url == "https://pay.stripe.com/receipts/invoices/ABC/pdf?s=ap": return 200, b"%PDF-1.4 recibo"
    if "/v1/invoices" in url: return 200, json.dumps({"data": [{"id": "in_1", "number": "AB-0001", "created": 1791994675, "status": "paid", "total": 9900, "amount_paid": 9900, "currency": "usd", "hosted_invoice_url": "https://inv", "invoice_pdf": "https://pdf", "lines": {"data": [{"description": "Plan Admin"}]}}], "has_more": False})
    if "sales/history" in url: return 200, json.dumps({"items": [{"purchase": {"transaction": "HP1", "order_date": 1791994675000, "status": "COMPLETE", "price": {"value": 99, "currency_code": "USD"}}, "buyer": {"name": "X SECRETO? no", "email": "a@b.com"}, "product": {"name": "FC"}}], "page_info": {}})
    return 404, "{}"
original = f.http; f.http = http_falso
def correr(*a):
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf): f.main(list(a))
    return buf.getvalue()
o = correr("probar"); print(o)
assert "SECRETOSTRIPE" not in o and "secreta live" in o and "Hotmart: token OK" in o and "STRIPE_FN_2: no está" in o
o = correr("stripe-facturas", "--email", "a@b.com", "--desde", "2026-10-13", "--hasta", "2026-10-15"); print(o)
assert "AB-0001" in o and "99.00 USD" in o
assert any("created%5Bgte%5D=" in u for _, u, _ in llamadas)
o = correr("stripe-pdf", "in_1"); print(o); assert (tmp / "out" / "AB-0001.pdf").read_bytes().startswith(b"%PDF")
o = correr("stripe-recibo", "in_1"); print(o); assert (tmp / "out" / "Recibo-AB-0001.pdf").read_bytes() == b"%PDF-1.4 recibo"
# 19-nov: el manifiesto <salida>/.facturacion.json (lo mira encargo.py antes de mandar un PDF al grupo)
import hashlib
man = json.loads((tmp / "out" / ".facturacion.json").read_text()); print(man)
assert [(x["archivo"], x["tipo"], x["id"], x["numero"], x["monto"], x["cuenta"]) for x in man] == [
    ("AB-0001.pdf", "factura", "in_1", "AB-0001", "99.00 USD", "STRIPE_FN"),
    ("Recibo-AB-0001.pdf", "recibo", "ch_1", "AB-0001", "99.00 USD", "STRIPE_FN")]
for x in man:
    assert x["sha256"] == hashlib.sha256((tmp / "out" / x["archivo"]).read_bytes()).hexdigest() and x["fecha"].startswith("2026-")
o = correr("stripe-pdf", "in_1", "--salida", str(tmp / "out")); man2 = json.loads((tmp / "out" / ".facturacion.json").read_text())
assert len(man2) == 2 and [x["archivo"] for x in man2] == ["Recibo-AB-0001.pdf", "AB-0001.pdf"]   # se reemplaza, no se repite
assert "SECRETOSTRIPE" not in json.dumps(man2)
o = correr("hotmart-compras", "--email", "a@b.com"); print(o); assert "HP1" in o and "TOKENHOTMART" not in o
assert all(m == "GET" for m, u, _ in llamadas if "oauth" not in u)
print("tapar:", f.tapar("x sk_live_SECRETOSTRIPE123 y TOKENHOTMART999"))
try: original("DELETE", "https://x")
except ValueError: print("DELETE rechazado")
print("OK")
