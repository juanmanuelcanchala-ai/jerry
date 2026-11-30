#!/usr/bin/env python3
"""Trazas de traspaso entre perfiles del laboratorio (mapa de agentes).

  trazas.py <tarjeta | spec>        línea de tiempo: quién entregó a quién, resultado, tiempo y costo de cada paso
  trazas.py --resumen [--dias N]    cómo nos va con la arquitectura: dónde se traban las tarjetas, por perfil
  trazas.py --reconstruir <tarjeta> traza aproximada de una tarjeta anterior a las trazas (desde sus comentarios)
Fuentes: state/trazas.jsonl (traspasos), state/sesiones.jsonl (costo/tiempo de cada llamada), state/specs.json.
"""
import argparse, collections, json, re, subprocess, time
from datetime import datetime, timezone
from pathlib import Path

ST = Path.home() / "pipeline" / "state"


def _jsonl(f):
    """21-oct (auditoría de Horacio, mejora 11): una línea corrupta (la 505 de trazas.jsonl es de bytes NUL, quedó de una
    escritura cortada) tiraba JSONDecodeError y --resumen no andaba. Se saltan las líneas que no son un objeto JSON."""
    f = ST / f
    if not f.exists():
        return []
    out = []
    for l in f.read_text(errors="replace").splitlines():
        l = l.strip().strip("\x00")
        if not l:
            continue
        try:
            e = json.loads(l)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def _pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else 0


def tiempos_gates(desde):
    """Duración de gates.sh por repo y alcance (state/gates-tiempos.jsonl, lo escribe gates.sh desde el 21-oct) y de la suite
    backend completa dentro del full: mediana, p90 y total. Para medir cada etapa sin reconstruir desde los comentarios."""
    ev = [e for e in _jsonl("gates-tiempos.jsonl") if (e.get("ts") or 0) >= desde]
    if not ev:
        return
    print("Tiempos de gates (gates-tiempos.jsonl): repo · alcance · corridas · mediana / p90 / total")
    grupos = collections.defaultdict(list)
    suite = collections.defaultdict(list)
    for e in ev:
        grupos[(e.get("repo") or "?", e.get("scope") or "?")].append(e.get("seg") or 0)
        for g in e.get("gates") or []:
            if str(g.get("gate", "")).startswith("suite backend"):
                suite[e.get("repo") or "?"].append(g.get("seg") or 0)
    for (repo, sc), segs in sorted(grupos.items(), key=lambda x: -sum(x[1])):
        print(f"  {repo:>16} {sc:<8} ×{len(segs):<4} {_pct(segs, .5) / 60:5.1f} / {_pct(segs, .9) / 60:5.1f} min · {sum(segs) / 3600:5.1f} h")
    for repo, segs in sorted(suite.items(), key=lambda x: -sum(x[1])):
        print(f"  {repo:>16} suite backend ×{len(segs):<4} {_pct(segs, .5) / 60:5.1f} / {_pct(segs, .9) / 60:5.1f} min · {sum(segs) / 3600:5.1f} h")
    salt = sum(1 for e in ev if e.get("cache"))
    if salt:
        print(f"  {salt} corridas full reusaron la caché por HEAD (linters y escáneres)")


def _hora(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d/%m %H:%M")


def tarjetas_de(clave):
    """Una spec (accounts#452, roadmap:xxx) -> sus tarjetas de implementación; una tarjeta -> ella misma."""
    try:
        s = json.loads((ST / "specs.json").read_text())["specs"].get(clave)
    except Exception:
        s = None
    if s:
        return s, [c for c in (s.get("impl_cards") or [s.get("impl_card")]) if c]
    return None, [clave]


def linea(clave):
    spec, cards = tarjetas_de(clave)
    ev = [e for e in _jsonl("trazas.jsonl") if e.get("tarjeta") in cards or (spec and e.get("spec") == clave)]
    ses = [x for x in _jsonl("sesiones.jsonl") if x.get("tarjeta") in cards]
    if not ev:
        print(f"Sin trazas para {clave}. Si es anterior a las trazas: trazas.py --reconstruir <tarjeta>")
        return
    print(f"Traza de {clave}" + (f" · spec '{spec.get('title', '')[:70]}' · tarjetas {cards}" if spec else ""))
    for e in sorted(ev, key=lambda e: e["ts"]):
        det = {k: v for k, v in e.items() if k not in ("ts", "tarjeta", "titulo", "de", "a", "resultado", "seg", "version", "spec")
               and v not in (None, [], "")}
        seg = f" ({e['seg'] / 60:.1f} min)" if e.get("seg") else ""
        print(f"  {_hora(e['ts'])}  {e['de']:>16} → {e['a']:<18} {e['resultado']}{seg}  {json.dumps(det, ensure_ascii=False)[:140] if det else ''}")
    if ses:
        por = collections.defaultdict(lambda: [0, 0.0, 0.0])
        for x in ses:
            a = por[x["flujo"]]; a[0] += 1; a[1] += x.get("usd") or 0; a[2] += x.get("seg") or 0
        print("  costo por flujo: " + " · ".join(f"{k} {n}x ${u:.2f} {s / 60:.0f}min" for k, (n, u, s) in por.items()))


def resumen(dias):
    desde = time.time() - dias * 86400
    ev = [e for e in _jsonl("trazas.jsonl") if (e.get("ts") or 0) >= desde and e.get("de") and e.get("a")]
    if not ev:
        print(f"Sin trazas en los últimos {dias} días.")
        tiempos_gates(desde)
        return
    tarjetas = {e["tarjeta"] for e in ev if e.get("tarjeta")}
    fin = collections.Counter(e.get("resultado") for e in ev if e["a"] == "fin" and e["de"] == "pipeline")
    print(f"**Laboratorio · {dias} días**: {len(tarjetas)} tarjetas con trazas · entregadas {fin['entregada']} · "
          f"no convergen {fin['no converge']} · specs aprobadas {sum(1 for e in ev if e.get('resultado') == 'spec aprobada')} "
          f"/ descartadas {sum(1 for e in ev if e.get('resultado') == 'spec descartada')}")
    print("Traspasos (de → a: resultado ×veces, tiempo medio del paso):")
    grupos = collections.defaultdict(list)
    for e in ev:
        r = e.get("resultado", "?")
        grupos[(e["de"], e["a"], r if not str(r).startswith("rc=") else "rc≠0")].append(e.get("seg") or 0)
    for (de, a, r), segs in sorted(grupos.items(), key=lambda x: -len(x[1])):
        con = [s for s in segs if s]
        print(f"  {de:>16} → {a:<18} {r:<28} ×{len(segs):<3} {(sum(con) / len(con) / 60):5.1f} min" if con else
              f"  {de:>16} → {a:<18} {r:<28} ×{len(segs)}")
    devoluciones = collections.Counter(e["de"] for e in ev if e["a"] == "programador" and e["de"] not in ("juan", "revisor-analisis", "test-writer"))
    if devoluciones:
        print("Quién devuelve trabajo al programador: " + ", ".join(f"{k} {v}" for k, v in devoluciones.most_common()))
    ses = [x for x in _jsonl("sesiones.jsonl") if (x.get("ts") or 0) >= desde]
    por = collections.defaultdict(lambda: [0, 0.0])
    for x in ses:
        por[x.get("flujo", "?")][0] += 1; por[x.get("flujo", "?")][1] += x.get("usd") or 0
    print("Costo por perfil (usd equiv): " + " · ".join(f"{k} ${u:.2f} ({n})" for k, (n, u) in sorted(por.items(), key=lambda x: -x[1][1])))
    tiempos_gates(desde)


REGLAS = [  # comentario de la tarjeta -> traspaso aproximado
    (r"análisis previo", "analista", "revisor-analisis", "análisis"),
    (r"revisión del análisis", "revisor-analisis", "programador", None),
    (r"test-writer: (\d+) test", "test-writer", "programador", "tests que fallan"),
    (r"ronda (\d+): .* implementó \(exit (\d+)\)", "programador", "gates", None),
    (r"ronda (\d+): gates en rojo", "gates", "programador", "rojo"),
    (r"ronda (\d+): auditor de regresión", "auditor", "programador", "bloquea"),
    (r"ronda (\d+): atacante", "atacante", "programador", "vulnerabilidades confirmadas"),
    (r"ronda (\d+): revisión de", "revisor", None, None),
    (r"ronda (\d+): suite completa en rojo\.", "suite", "programador", "regresiones"),
]


def reconstruir(tid):
    d = json.loads(subprocess.run(["hermes", "kanban", "show", tid, "--json"], capture_output=True, text=True).stdout)
    print(f"Traza reconstruida (aproximada) de {tid}: {d['task'].get('title', '')[:90]}")
    prev = None
    for c in sorted(d.get("comments") or [], key=lambda c: c["created_at"]):
        body, ts = c["body"], c["created_at"]
        for rx, de, a, res in REGLAS:
            m = re.search(rx, body)
            if not m:
                continue
            if de == "revisor-analisis":
                res = "ok" if body.strip().endswith("OK") else "correcciones"
            if de == "programador":
                res = "ok" if m.group(2) == "0" else f"rc={m.group(2)}"
            if de == "revisor":
                aprobado = bool(re.search(r'"veredicto":\s*"APROBADO"|VEREDICTO:\s*APROBADO', body))
                res, a = ("APROBADO", "suite") if aprobado else ("CAMBIOS", "programador")
            seg = f" ({(ts - prev) / 60:.1f} min)" if prev and isinstance(ts, (int, float)) else ""
            print(f"  {_hora(ts) if isinstance(ts, (int, float)) else ts}  {de:>16} → {a:<18} {res}{seg}")
            prev = ts if isinstance(ts, (int, float)) else prev
            break
    st = d["task"].get("status")
    print(f"  estado final: {st} · {(d['task'].get('result') or '')[:200]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("clave", nargs="?")
    ap.add_argument("--resumen", action="store_true")
    ap.add_argument("--dias", type=int, default=7)
    ap.add_argument("--reconstruir")
    a = ap.parse_args()
    if a.reconstruir:
        reconstruir(a.reconstruir)
    elif a.resumen or not a.clave:
        resumen(a.dias)
    else:
        linea(a.clave)
