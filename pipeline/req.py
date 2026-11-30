"""Prueba de Juan: el REQ accounts#452 pasa por el PO (feature-spec) y queda en #specs-fischer para su aprobación."""
import importlib.util, sys, time
from pathlib import Path

S = Path.home() / ".hermes" / "scripts"
sys.path.insert(0, str(S))


def load(n, f):
    sp = importlib.util.spec_from_file_location(n, S / f)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


gw = load("gw", "github-watch.py")
kr = load("kr", "kiro-runner.py")
i = gw.gh_json("issue", "view", sys.argv[2], "-R", f"Funnelchat20/{sys.argv[1]}", "--json", "number,title,body,url,labels,assignees")
ctx = gw.issue_context(sys.argv[1], int(sys.argv[2]), gw.ISSUE_REPOS[sys.argv[1]].get("dir") or gw.ISSUE_REPOS[sys.argv[1]].get("clone"))
asignados = [a["login"] for a in i["assignees"]]
texto = (f"Issue de GitHub Funnelchat20/{sys.argv[1]}#{sys.argv[2]} (REQ, asignado a {asignados}): {i['title']}\n"
         f"{i['url']}\n\n{i['body'][:12000]}\n{ctx}")
key = f"{sys.argv[1]}#{sys.argv[2]}"
gw.fd.actualizar_spec(key, status="po", tipo="feature", title=f"[roadmap] {i['title'][:90]}", body=texto, url=i["url"],
                      repo=sys.argv[1], n=f"{sys.argv[1][:4]}{sys.argv[2]}", at=int(time.time()), notas=[], prueba_juan=True)
cid = gw.create_card(f"[spec {key}] {i['title'][:80]}", f"MODO SPEC\nSPEC: {key}\n", "kiro-coder",
                     str(Path.home() / "repos" / "ro"), f"spec-{sys.argv[1]}-{sys.argv[2]}-{int(time.time())}")
gw.fd.actualizar_spec(key, card=cid)
full, _ = kr.show(cid)
t0 = time.time()
kr.work({**full, "id": cid})
s = gw.fd.leer("specs")["specs"][key]
print("PO en", int(time.time() - t0), "s ->", s.get("status"), s.get("decision"), "|", (s.get("resumen") or "")[:300])
print("tareas:", [(t["repo"], t["titulo"][:90], t.get("depende_de")) for t in s.get("tareas") or []])
