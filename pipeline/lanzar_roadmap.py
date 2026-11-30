"""Lanza una tarjeta del roadmap al PO aunque no cumpla los filtros de tick_roadmap (decisión de Juan), la autoriza para
correr con el freno puesto y le pone seguidores. Uso: lanzar_roadmap.py <texto-del-url> <nota-de-juan> [discord_id...]"""
import sys, json, time, subprocess, importlib.util
sys.path.insert(0, "/home/hermes/.hermes/scripts")
import notion_ro as nro
sp = importlib.util.spec_from_file_location("fd", "/home/hermes/.hermes/scripts/fischer_discord.py")
fd = importlib.util.module_from_spec(sp); sp.loader.exec_module(fd)
frag, nota, seguidores = sys.argv[1], sys.argv[2], sys.argv[3:]
r = next(f for f in nro.consultar("roadmap", maximo=3000) if frag in f["_url"])
pid = r["_id"].replace("-", "")[:12]
key = f"roadmap:{pid}"
specs = fd.leer("specs").get("specs") or {}
if key in specs:
    print("ya existe", key, specs[key].get("status"), specs[key].get("card")); sys.exit()
titulo = r["Tarea"].strip()
cuerpo = nro.texto_pagina(r["_id"], 9000)
texto = (f"Tarea: {titulo}\nPrioridad: {r.get('Prioridad')} · Tipo: {r.get('Tipo')} · Dev: {r.get('Dev') or 'sin asignar'}\n"
         f"Plazo / Nota: {r.get('Plazo / Nota') or '-'}\nNotion: {r['_url']}\n\n{nota}\n\n"
         f"DETALLE:\n{(r.get('Detalle') or '(sin detalle)')[:6000]}\n" + (f"\nPÁGINA:\n{cuerpo}\n" if cuerpo else ""))
fd.actualizar_spec(key, status="po", tipo="feature", title=f"[roadmap] {titulo[:90]}", body=texto, url=r["_url"], repo="varios",
                   n=pid, notion_id=r["_id"], at=int(time.time()), notas=[], seguidores=seguidores, forzada_por="juan")
o = subprocess.run(["hermes", "kanban", "create", f"[spec roadmap] {titulo[:85]}", "--assignee", "kiro-coder",
                    "--workspace", "dir:/home/hermes/repos/ro", "--body-file", "-", "--idempotency-key", f"spec-roadmap-{pid}",
                    "--max-runtime", "3h", "--json"], input=f"MODO SPEC\nSPEC: {key}\n", capture_output=True, text=True).stdout
j = json.loads(o[o.find("{"):])
cid = j.get("id") or j.get("task_id") or (j.get("task") or {}).get("id")
fd.actualizar_spec(key, card=cid)
af = fd.Path("/home/hermes/pipeline/state/autorizadas.json") if hasattr(fd, "Path") else None
import pathlib
af = pathlib.Path("/home/hermes/pipeline/state/autorizadas.json")
a = json.loads(af.read_text())
a["specs"] = sorted(set(a.get("specs") or []) | {key}); a["cards"] = sorted(set(a.get("cards") or []) | {cid})
af.write_text(json.dumps(a, ensure_ascii=False, indent=1))
print(key, cid, "| páginas:", len(cuerpo), "chars")
