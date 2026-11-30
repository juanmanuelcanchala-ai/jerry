#!/usr/bin/env python3
"""Clasifica por dificultad (fácil / media / difícil) las issues abiertas de los repos de Fischer, para que github-watch
tome primero las fáciles, después las medias y al final las difíciles (pedido de Juan, 18-oct).

Claude Sonnet en solo lectura sobre ~/repos/ro/<repo> (puede mirar el código para estimar), de a lotes de 8 issues.
Solo clasifica las que no tienen clasificación o cuyo texto cambió. Resultado en ~/pipeline/state/dificultad.json:
  {"accounts#973": {"dif": "facil", "motivo": "...", "sha": "<hash del título+cuerpo>", "at": 1792...}}
Uso: clasificar-issues.py [--max N]   (timer fischer-dificultad, cada 6 h)
23-nov (orden de los VPS): los 5 repos de antes están archivados (0 issues abiertas). Ahora clasifica las issues del monorepo
con la clave Funnelchat#<n> (la de tick_issues, fuente 2), por app (etiqueta app:<app> o [<app>] en el título, apps_mono) y
leyendo ~/repos/ro/Funnelchat/<carpeta de la app>. Las que no tienen app o son de una app de NUNCA no se clasifican (el pipeline
no las toma). Las claves viejas (<repo>#n) quedan en el archivo.
"""
import hashlib, importlib.util, json, subprocess, sys, time
from pathlib import Path

HOME = Path.home()
OUT = HOME / "pipeline" / "state" / "dificultad.json"
MONO = "Funnelchat20/Funnelchat"
RO_MONO = HOME / "repos" / "ro" / "Funnelchat"   # worktree --detach en origin/main (sync-repos --ro-mono, cada hora)
LOTE = 8
MAX = int(sys.argv[sys.argv.index("--max") + 1]) if "--max" in sys.argv else 400

sp = importlib.util.spec_from_file_location("kr", HOME / ".hermes" / "scripts" / "kiro-runner.py")
kr = importlib.util.module_from_spec(sp)
sp.loader.exec_module(kr)

PROMPT = """Eres el Product Owner técnico de Funnelchat. Clasifica por DIFICULTAD de implementación estas issues abiertas del repo
{repo} (código en {ruta}, solo lectura: abre los archivos que haga falta para estimar, sin gastar de más).

- "facil": causa clara y cambio acotado (1-3 archivos, una capa): un texto, una validación, un null check, un componente
  puntual, un query simple. Sin migraciones, sin pagos/billing, sin integraciones externas.
- "media": varias capas o archivos (back + front), lógica de negocio con tests nuevos, pero sin migraciones ni decisiones
  de producto abiertas.
- "dificil": necesita migración o cambio de esquema; toca pagos o billing (Stripe, Hotmart, MACs, planes), la mensajería
  de WhatsApp (wapi, Meta, envíos masivos) o integraciones externas; la causa no se conoce y hacen falta datos de
  producción; requiere una decisión de producto; o es grande (feature con varias pantallas).

Ante la duda entre dos, elige la más difícil. Responde SOLO con un JSON:
{{"issues": [{{"n": <número>, "dif": "facil|media|dificil", "motivo": "<una frase concreta: qué hay que tocar>"}}]}}
Incluye TODAS estas issues:

{lista}
"""


def sh(*a):
    r = subprocess.run(a, capture_output=True, text=True)
    return r.stdout


def huella(i):
    return hashlib.sha1(((i.get("title") or "") + (i.get("body") or "")).encode()).hexdigest()[:12]


def regla_y_ruta(i):
    """23-nov: (regla, carpeta de solo lectura) de una issue del monorepo, con apps_mono (el del runner). (None, None) si no
    tiene app, si su app es de NUNCA (wapi-go, wapi-gateway, platform-gate) o si falta apps_mono."""
    am = getattr(kr, "am", None)
    if am is None:
        return None, None
    try:
        regla = am.regla_de_issue(i)
        if not regla or am.nunca(regla):
            return None, None
        ruta = RO_MONO / (am.destino(regla) or f"apps/{am.app(regla) or regla}")
    except Exception:
        return None, None
    return regla, ruta if ruta.is_dir() else RO_MONO


def main():
    est = json.loads(OUT.read_text()) if OUT.exists() else {}
    hechas = 0
    issues = json.loads(sh("gh", "issue", "list", "-R", MONO, "--state", "open", "--limit", "300",
                           "--json", "number,title,body,labels") or "[]")
    por_regla = {}   # regla -> (carpeta, issues pendientes): cada lote mira el código de una sola app
    for i in issues:
        if (est.get(f"Funnelchat#{i['number']}") or {}).get("sha") == huella(i):
            continue
        regla, ruta = regla_y_ruta(i)
        if regla:
            por_regla.setdefault(regla, (ruta, []))[1].append(i)
    for regla, (ruta, pend) in sorted(por_regla.items()):
        for k in range(0, len(pend), LOTE):
            if hechas >= MAX:
                break
            lote = pend[k:k + LOTE]
            lista = "\n\n".join(f"### #{i['number']} {i['title']}\nLabels: {', '.join(l['name'] for l in i['labels']) or '-'}\n"
                                f"{(i.get('body') or '(sin descripción)')[:1800]}" for i in lote)
            prompt = PROMPT.format(repo=f"Funnelchat (monorepo {MONO}), app {regla}", ruta=ruta, lista=lista)
            nums = {i["number"] for i in lote}
            valido = lambda d: "" if {x.get("n") for x in d.get("issues", [])} >= nums and all(
                x.get("dif") in ("facil", "media", "dificil") for x in d.get("issues", [])) else f"faltan issues o dif inválida (pedidas: {sorted(nums)})"
            d, _ = kr.agente_json(lambda p: kr.claude_read_only(str(ruta), p, model="sonnet", effort="medium"),
                                  prompt, ["issues"], valido)
            if not d:
                print(f"Funnelchat ({regla}): lote {k // LOTE + 1} sin respuesta válida, sigo")
                continue
            por_n = {i["number"]: i for i in lote}
            for x in d["issues"]:
                if x.get("n") in por_n:
                    est[f"Funnelchat#{x['n']}"] = {"dif": x["dif"], "motivo": str(x.get("motivo", ""))[:240],
                                                   "sha": huella(por_n[x["n"]]), "at": int(time.time())}
            hechas += len(lote)
            tmp = OUT.with_suffix(".tmp"); tmp.write_text(json.dumps(est, ensure_ascii=False, indent=1)); tmp.replace(OUT)
            print(f"Funnelchat ({regla}): {hechas} clasificadas")
    print(time.strftime("%F %T"), "listo:", {d: sum(1 for v in est.values() if v["dif"] == d) for d in ("facil", "media", "dificil")})


if __name__ == "__main__":
    main()
