#!/usr/bin/env python3
"""¿Optimizar Sentry nos quitó visibilidad? Compara dos ventanas (antes / después) con datos de Sentry (solo lectura):
errores y issues DISTINTOS por día (por proyecto y ambiente), grabaciones con error por día y trazas muestreadas por ruta.
La regla: los issues distintos por día y las grabaciones con error no deben bajar; las trazas por ruta deben quedar por
encima del mínimo. Uso: sentry-visibilidad.py <antes_desde> <antes_hasta> <despues_desde> [despues_hasta]  (AAAA-MM-DD o AAAA-MM-DDTHH:MM UTC)
Ojo: comparar días completos (2 o más) después del deploy; unas pocas horas de noche no representan un día."""
import json, re, sys, time, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import sentry_ro as s

O = f"/organizations/{s.ORG}"
MIN_TRAZAS_DIA = 20        # por ruta de alto tráfico, después del cambio
FRONTS = ("communities", "dashboard", "login", "accounts", "backoffice", "conversations", "chat")


def rango(d1, d2):
    """Fechas AAAA-MM-DD (día completo, el hasta incluido) o AAAA-MM-DDTHH:MM (hora exacta, UTC)."""
    a = datetime.fromisoformat(d1).replace(tzinfo=timezone.utc)
    if not d2:
        b = datetime.now(timezone.utc)
    else:
        b = datetime.fromisoformat(d2).replace(tzinfo=timezone.utc) + (timedelta(days=1) if "T" not in d2 else timedelta(0))
    return a.strftime("%Y-%m-%dT%H:%M:%S"), b.strftime("%Y-%m-%dT%H:%M:%S"), max((b - a).total_seconds() / 86400, 0.04)


def paginas(path, params, maxp=40):
    cursor = None
    for _ in range(maxp):
        q = dict(params, **({"cursor": cursor} if cursor else {}))
        req = urllib.request.Request(s.API + path + "?" + urllib.parse.urlencode(q, doseq=True),
                                     headers={"Authorization": "Bearer " + s._token()})
        for intento in range(5):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    data, link = json.loads(r.read()), r.headers.get("Link", "")
                break
            except urllib.error.HTTPError as e:
                if e.code != 429 or intento == 4:
                    raise
                time.sleep(3)
        yield from data.get("data", [])
        sig = next((l for l in link.split(",") if 'rel="next"' in l and 'results="true"' in l), None)
        m = re.search(r'cursor="([^"]+)"', sig or "")
        if not m:
            return
        cursor = m.group(1)
        time.sleep(0.3)


def eventos(fields, ini, fin, ds, query="", sort="-count()", maxp=1):
    return list(paginas(O + "/events/", {"field": fields, "query": query, "start": ini, "end": fin, "dataset": ds,
                                         "sort": sort, "per_page": 100}, maxp=maxp))


def replays_con_error(ini, fin, maxp=40):
    """Grabaciones con al menos un error, por proyecto (paginado, hasta maxp*100)."""
    pid = {p["id"]: p["slug"] for p in s.get(O + "/projects/")}
    cuenta = {}
    for x in paginas(O + "/replays/", {"start": ini, "end": fin, "per_page": 100, "field": ["id", "project_id"],
                                       "query": "count_errors:>0"}, maxp=maxp):
        k = pid.get(str(x["project_id"]), x["project_id"])
        cuenta[k] = cuenta.get(k, 0) + 1
    return cuenta


def ventana(d1, d2):
    ini, fin, dias = rango(d1, d2)
    v = {"dias": dias, "errores": {}, "trazas": {}}
    por_dia = {}
    for r in eventos(["project", "environment", "timestamp.to_day", "count()", "count_unique(issue)"], ini, fin, "errors", maxp=10):
        k = f"{r['project']}/{r['environment']}"
        e, i = por_dia.get(k, (0, []))
        por_dia[k] = (e + r["count()"], i + [r["count_unique(issue)"]])
    dias_enteros = max(round(dias), 1)
    for k, (e, issues_dia) in por_dia.items():   # días sin errores cuentan como 0 issues
        v["errores"][k] = (e / dias, sum(issues_dia) / dias_enteros)
    v["replays_error"] = {k: n / dias for k, n in replays_con_error(ini, fin).items()}
    for r in eventos(["project", "transaction", "count_sample()"], ini, fin, "spans", "is_transaction:true",
                     sort="-count_sample()"):
        if r["project"] in FRONTS:
            v["trazas"][f"{r['project']} {r['transaction']}"] = r["count_sample()"] / dias
    return v


def main():
    a = ventana(sys.argv[1], sys.argv[2])
    d = ventana(sys.argv[3], sys.argv[4] if len(sys.argv) > 4 else None)
    alertas = []
    if d["dias"] < 2:
        print(f"OJO: la ventana de después tiene {d['dias']:.1f} días; con menos de 2 días completos la comparación no es confiable.\n")
    print(f"# Visibilidad de Sentry · antes {sys.argv[1]}..{sys.argv[2]} vs después {sys.argv[3]}..{sys.argv[4] if len(sys.argv) > 4 else 'hoy'}\n")
    print("## Errores por día (eventos · issues distintos por día)\n\n| proyecto/ambiente | antes | después |\n|---|---|---|")
    for k in sorted(set(a["errores"]) | set(d["errores"]), key=lambda k: -a["errores"].get(k, (0, 0))[0]):
        ea, ia = a["errores"].get(k, (0, 0)); ed, idd = d["errores"].get(k, (0, 0))
        print(f"| {k} | {ea:.0f} · {ia:.1f} | {ed:.0f} · {idd:.1f} |")
        if ia >= 2 and idd < ia * 0.5:
            alertas.append(f"{k}: los issues distintos por día bajaron de {ia:.1f} a {idd:.1f}")
    print("\n## Grabaciones con error por día\n\n| proyecto | antes | después |\n|---|---|---|")
    for k in sorted(set(a["replays_error"]) | set(d["replays_error"])):
        ra, rd = a["replays_error"].get(k, 0), d["replays_error"].get(k, 0)
        print(f"| {k} | {ra:.1f} | {rd:.1f} |")
        if ra >= 5 and rd < ra * 0.5:
            alertas.append(f"{k}: las grabaciones con error por día bajaron de {ra:.1f} a {rd:.1f}")
    print("\n## Trazas muestreadas por día (rutas principales)\n\n| ruta | antes | después |\n|---|---|---|")
    for k in sorted(a["trazas"], key=lambda k: -a["trazas"][k])[:30]:
        ta, td = a["trazas"][k], d["trazas"].get(k, 0)
        print(f"| {k} | {ta:.0f} | {td:.0f} |")
        if ta >= MIN_TRAZAS_DIA and td < MIN_TRAZAS_DIA:
            alertas.append(f"{k}: quedó con {td:.0f} trazas por día (mínimo {MIN_TRAZAS_DIA})")
    print("\n## Resultado\n")
    print("\n".join(f"- PÉRDIDA DE VISIBILIDAD: {x}" for x in alertas) if alertas else "- Sin pérdida de visibilidad.")


if __name__ == "__main__":
    main()
