"""Lectura de Notion para Fischer: SOLO lectura y SOLO las bases de la lista blanca.

Token: NOTION_TOKEN_FUNNELCHAT en ~/.hermes/.env (integración de Jerry). Su regla: leer solo Roadmap, Support Bug Tracker,
Feedback, Ideas Nova y Beta; NUNCA 1:1s, Reuniones, Objetivos, KR ni Permisos. Este módulo no tiene ninguna llamada que
escriba (solo GET y POST .../query, que es una consulta) y rechaza cualquier base fuera de BASES.
"""
import json, os, pwd, re, time, urllib.error, urllib.request
from pathlib import Path

HOME = Path(pwd.getpwuid(os.getuid()).pw_dir)
API = "https://api.notion.com/v1"
VERSION = "2025-09-03"
BASES = {  # nombre -> data source id
    "roadmap": "00000000-0000-4000-8000-000000000b01",            # Roadmap Funnelchat - tareas
    "iniciativas_roadmap": "00000000-0000-4000-8000-000000000b02", # Iniciativas del Roadmap
    "bugs_soporte": "00000000-0000-4000-8000-000000000b03",        # Support Bug Tracker
    "bugs_soporte_2": "00000000-0000-4000-8000-000000000b04",      # Support Bug Tracker (segunda base)
    "feedback": "00000000-0000-4000-8000-000000000b05",            # Feedback de Usuarios
    "ideas_nova": "00000000-0000-4000-8000-000000000b06",          # Ideas y mejoras para Nova
    "beta": "00000000-0000-4000-8000-000000000b07",                # Funciones en Beta
}
_PERMITIDAS = {v.replace("-", "") for v in BASES.values()}


def _token():
    env = (HOME / ".hermes" / ".env").read_text()
    m = re.search(r"^NOTION_TOKEN_FUNNELCHAT=(.+)$", env, re.M)
    if not m:
        raise RuntimeError("falta NOTION_TOKEN_FUNNELCHAT en ~/.hermes/.env")
    return m.group(1).strip().strip('"')


def _call(method, path, body=None):
    assert method == "GET" or (method == "POST" and path.endswith("/query")), "notion_ro: solo lectura"
    for _ in range(4):
        req = urllib.request.Request(API + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + _token(), "Notion-Version": VERSION,
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(float(e.headers.get("Retry-After") or 2) + 0.5)
                continue
            raise RuntimeError(f"notion {method} {path}: {e.code} {e.read().decode()[:200]}")
    raise RuntimeError("notion: rate limit persistente")


def valor(p):
    """Propiedad de Notion -> valor simple."""
    t = p.get("type"); v = p.get(t)
    if t in ("title", "rich_text"):
        return "".join(x.get("plain_text", "") for x in v or [])
    if t in ("select", "status"):
        return v and v.get("name")
    if t == "multi_select":
        return [x["name"] for x in v or []]
    if t == "people":
        return [x.get("name") for x in v or []]
    if t == "date":
        return v and v.get("start")
    if t == "formula":
        return v and v.get(v.get("type"))
    if t == "relation":
        return [x["id"] for x in v or []]
    return v


def consultar(base, filtro=None, orden=None, maximo=500):
    """Filas de una base permitida, como dicts simples (+ _id, _url, _editado)."""
    ds = BASES[base]
    filas, cur = [], None
    while len(filas) < maximo:
        b = {"page_size": 100}
        if filtro:
            b["filter"] = filtro
        if orden:
            b["sorts"] = orden
        if cur:
            b["start_cursor"] = cur
        res = _call("POST", f"/data_sources/{ds}/query", b)
        for r in res.get("results", []):
            filas.append({k: valor(p) for k, p in r["properties"].items()}
                         | {"_id": r["id"], "_url": r["url"], "_editado": r.get("last_edited_time")})
        if not res.get("has_more"):
            break
        cur = res["next_cursor"]
    return filas[:maximo]


def texto_pagina(page_id, maximo=12000):
    """Contenido de una página (bloques de texto, un nivel), solo si la página pertenece a una base permitida."""
    pg = _call("GET", f"/pages/{page_id}")
    padre = (pg.get("parent") or {})
    if (padre.get("data_source_id") or "").replace("-", "") not in _PERMITIDAS:
        raise PermissionError(f"notion_ro: la página {page_id} no es de una base permitida")
    partes, cur = [], None
    while sum(len(x) for x in partes) < maximo:
        res = _call("GET", f"/blocks/{page_id}/children?page_size=100" + (f"&start_cursor={cur}" if cur else ""))
        for b in res.get("results", []):
            t = b.get("type"); d = b.get(t) or {}
            txt = "".join(x.get("plain_text", "") for x in d.get("rich_text", []) or [])
            if txt:
                pref = {"heading_1": "# ", "heading_2": "## ", "heading_3": "### ", "bulleted_list_item": "- ",
                        "numbered_list_item": "1. ", "to_do": "- [ ] ", "quote": "> "}.get(t, "")
                partes.append(pref + txt)
        if not res.get("has_more"):
            break
        cur = res["next_cursor"]
    return "\n".join(partes)[:maximo]
