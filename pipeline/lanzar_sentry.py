#!/usr/bin/env python3
"""Lanza al PO un trabajo que sale de Sentry (bug de producción o costo/ruido), como cualquier requerimiento:
spec -> aprobador -> tareas -> PR -> merge automático. Queda en el informe como tipo "sentry".
Uso: lanzar_sentry.py <slug> <título> <archivo-con-el-pedido> [repo]   ·   desde Python: lanzar(slug, titulo, texto, repo)
22-oct: no lanza dos veces el mismo error con otro issue de Sentry (ver huella). Con CENTINELA_DRY=1 no escribe nada."""
import hashlib, json, os, re, subprocess, sys, time
from pathlib import Path
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import fischer_discord as fd

DRY = os.environ.get("CENTINELA_DRY") == "1"   # 22-oct: prueba en seco, sin spec ni tarjeta. Apagado por defecto
DEDUPE_DIAS = 14


def normalizar(titulo):
    """22-oct: cada deploy de front abre issues nuevos para el mismo error (otro hash de chunk, otro id entre comillas,
    otra fecha): sin números, hashes, uuids ni nombres minificados entre comillas, quedan iguales."""
    # 22-oct (revisión): entre comillas solo se borran los nombres minificados (1 a 3 letras con alguna mayúscula: 'gG',
    # 'Wee'). La clave o la columna distingue un bug de otro: «Undefined array key "caption"» no es «"media"», y cada
    # Duplicate entry tiene su key.
    t = re.sub(r"'(?=[a-z$_]{0,2}[A-Z])[A-Za-z$_]{1,3}'|\"(?=[a-z$_]{0,2}[A-Z])[A-Za-z$_]{1,3}\"", "'…'", str(titulo or ""))
    t = t.lower()
    t = re.sub(r"-[a-z0-9_]{6,}\.(js|css|mjs)\b", r".\1", t)
    t = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}|\b(?=[0-9a-f]*\d)[0-9a-f]{8,}\b", "H", t)
    t = re.sub(r"0x[0-9a-f]+|\d+", "N", t)
    return re.sub(r"\s+", " ", t).strip()[:120]


def huella(proyecto, titulo):
    return hashlib.sha1((str(proyecto) + normalizar(titulo)).encode()).hexdigest()[:16]


def duplicado(h, repo=None, titulo=None, specs=None):
    """La spec de Sentry (abierta o cerrada) de los últimos 14 días con la misma huella, o None. 22-oct: salieron 3 tarjetas
    por el mismo useMacStatus y 2 por el mismo «platform-event forward failed» con issues distintos. Las specs de antes de
    este cambio no tienen huella: se comparan por repo y título normalizado."""
    specs = (fd.leer("specs").get("specs") or {}) if specs is None else specs
    desde = time.time() - DEDUPE_DIAS * 86400
    for k, v in specs.items():
        if not k.startswith("sentry:") or float(v.get("at") or 0) < desde:
            continue
        if v.get("huella"):
            if v["huella"] == h:
                return k
        elif repo and titulo and v.get("repo") == repo:
            viejo = re.sub(rf"^\[sentry\] {re.escape(repo)}: ", "", v.get("title") or "")
            if normalizar(viejo) == normalizar(titulo):
                return k
    return None


def lanzar(slug, titulo, texto, repo="varios", huella_=None, proyecto=None, titulo_error=None, forzar=False):
    """forzar: no busca duplicados por huella (22-oct: los «nunca ruido» del Centinela, que son señal aunque se parezcan)."""
    key = f"sentry:{slug}"
    specs = fd.leer("specs").get("specs") or {}
    if key in specs:
        return key, None
    if huella_ and not forzar:
        d = duplicado(huella_, repo, titulo_error, specs)
        if d:
            return d, None
    if DRY:
        print(f"[seco] lanzaría {key}: {titulo[:90]}")
        return key, "en seco: no se lanzó"   # revisión 22-oct: distinto de «ya existía» (None), para que el informe no mienta
    fd.actualizar_spec(key, status="po", tipo="feature", title=f"[sentry] {titulo[:90]}", body=texto, repo=repo, n=f"sentry-{slug}",
                       url="(trabajo detectado en Sentry por el Centinela / operador)", at=int(time.time()), notas=[],
                       **({"huella": huella_, "proyecto": proyecto} if huella_ else {}))
    o = subprocess.run(["hermes", "kanban", "create", f"[spec sentry] {titulo[:85]}", "--assignee", "kiro-coder", "--workspace",
                        "dir:/home/hermes/repos/ro", "--body-file", "-", "--idempotency-key", f"spec-sentry-{slug}", "--max-runtime", "3h",
                        "--priority", "8", "--json"], input=f"MODO SPEC\nSPEC: {key}\n", capture_output=True, text=True).stdout
    j = json.loads(o[o.find("{"):])
    cid = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
    fd.actualizar_spec(key, card=cid)
    return key, cid


if __name__ == "__main__":
    k, c = lanzar(sys.argv[1], sys.argv[2], Path(sys.argv[3]).read_text(), sys.argv[4] if len(sys.argv) > 4 else "varios")
    print(k, c or "(ya existía)")
