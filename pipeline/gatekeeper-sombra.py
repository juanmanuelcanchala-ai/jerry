#!/usr/bin/env python3
"""Modo sombra del Gatekeeper: compara su decisión con lo que hicieron las personas con cada PR.

Lee ~/pipeline/state/gatekeeper.jsonl y mira el PR en GitHub (solo lectura):
  mergeado con el mismo commit      -> las personas lo aprobaron tal cual
  mergeado con commits posteriores  -> lo aprobaron con cambios
  cerrado sin mergear               -> lo rechazaron
Coincide si: auto <-> tal cual; humano/bloquear <-> con cambios o rechazado.
Demasiado permisivo (lo grave): dijo auto y las personas cambiaron o rechazaron.
Uso: gatekeeper-sombra.py [--dias N]   (para el reporte diario: imprime markdown corto)
"""
import argparse, collections, json, re, subprocess, time
from pathlib import Path

LOG = Path.home() / "pipeline" / "state" / "gatekeeper.jsonl"


def pr_final(url):
    m = re.search(r"github\.com/([^/]+/[^/]+)/pull/(\d+)", url or "")
    if not m:
        return None
    r = subprocess.run(["gh", "pr", "view", m.group(2), "-R", m.group(1), "--json", "state,headRefOid"],
                       capture_output=True, text=True)
    try:
        return json.loads(r.stdout)
    except Exception:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dias", type=int, default=14)
    a = ap.parse_args()
    if not LOG.exists():
        print("**Gatekeeper (sombra)**: todavía sin decisiones registradas.")
        return
    desde = time.time() - a.dias * 86400
    ultimos = {}
    for l in LOG.read_text().splitlines():
        r = json.loads(l)
        if r.get("pr") and r["ts"] >= desde:
            ultimos[r["pr"]] = r   # la última decisión de cada PR
    tabla, permisivos = collections.Counter(), []
    for url, r in ultimos.items():
        f = pr_final(url)
        if not f or f["state"] == "OPEN":
            tabla["pendiente"] += 1
            continue
        humano = "rechazado" if f["state"] == "CLOSED" else ("tal cual" if f["headRefOid"] == r.get("sha") else "con cambios")
        coincide = (r["decision"] == "auto") == (humano == "tal cual")
        tabla["coincide" if coincide else "difiere"] += 1
        if r["decision"] == "auto" and humano != "tal cual":
            permisivos.append(f"{url} (nivel {r['nivel']}, las personas: {humano})")
    total = tabla["coincide"] + tabla["difiere"]
    pct = f"{100 * tabla['coincide'] // total}%" if total else "-"
    print(f"**Gatekeeper (sombra, {a.dias} días)**: coincide con las personas en {tabla['coincide']}/{total} ({pct}) · "
          f"pendientes {tabla['pendiente']} · demasiado permisivo {len(permisivos)}")
    for p in permisivos[:5]:
        print(f"- permisivo: {p}")


if __name__ == "__main__":
    main()
