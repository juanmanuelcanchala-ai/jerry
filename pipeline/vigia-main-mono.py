#!/usr/bin/env python3
"""Vigía de `main` del monorepo Funnelchat20/Funnelchat (17-nov, plan v3 §2.3 c; objeción S2). Timer cada 5 min, solo en hermes.

En el monorepo no hay freno de GitHub (rulesets en «disabled», main sin proteger: decisión de Juan) y wapi-go y nova despliegan
producción con cada push a main. Este vigía mira los commits de primer padre que llegaron a origin/main desde la última pasada.
Un commit pasa si es:
  - el merge de un PR: 2 padres, committer «GitHub» y asunto «Merge pull request #<n> from …»;
  - el squash de un PR: 1 padre y `gh api repos/Funnelchat20/Funnelchat/commits/<sha>/pulls` da un PR mergeado con ese
    merge_commit_sha;
  - una sincronización: autor github-actions[bot] y asunto «Sincroniza Funnelchat20/<repo> (…»;
  - o un commit que el operador ya marcó visto (--visto <sha>).
Si no pasa: `touch state/monorepo-off` (todo lo del monorepo en pausa; no stop-all: lo demás sigue), aviso en #infra con
mención a Juan (una vez por commit) y el cursor NO avanza hasta que el operador lo marque visto. Mientras tanto, cada pasada
vuelve a poner monorepo-off. Si GitHub no responde, el commit queda «sin verificar»: no avanza ni alarma (aviso tras 1 h).
Primera corrida: arranca en origin/main sin revisar hacia atrás. Estado en state/vigia-main-mono.json. Sin clon: sale 0.

Uso: vigia-main-mono.py [--dry] [--desde <sha>] | --visto <sha>
  --dry          no escribe nada (ni estado, ni monorepo-off, ni avisos): solo imprime
  --desde <sha>  revisa desde ese commit (en vez del cursor guardado)
  --visto <sha>  el operador revisó ese commit: la próxima pasada lo deja pasar (monorepo-off lo borra el operador)
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
CLON = HOME / "repos" / "Funnelchat"
EST_F = ST / "vigia-main-mono.json"
OFF_F = ST / "monorepo-off"
MONO = "Funnelchat20/Funnelchat"
MERGE_PR_RE = re.compile(r"^Merge pull request #(\d+) from \S")
SINCRONIZA_RE = re.compile(r"^Sincroniza Funnelchat20/[\w.-]+ \(")
PR_EN_ASUNTO_RE = re.compile(r"\(#(\d+)\)\s*$")
BOT = "github-actions[bot]"
SIN_VERIFICAR_AVISO = 12    # pasadas seguidas (1 h) sin poder preguntar a GitHub antes de avisar
DESPLIEGAN = ("apps/nova/", "apps/wapi-go/", "apps/pay/", "apps/ads/")   # despliegan producción con cada push a main


def sh(*a, timeout=300):
    env = {**os.environ, "PATH": f"{HOME}/.local/bin:" + os.environ.get("PATH", "/usr/bin:/bin")}
    try:
        r = subprocess.run(list(a), capture_output=True, text=True, timeout=timeout, env=env, errors="replace")
    except subprocess.TimeoutExpired:
        return 124, f"timeout: {' '.join(a)[:200]}"
    return r.returncode, (r.stdout or "") + ("" if r.returncode == 0 else (r.stderr or ""))


def git(*a, timeout=300):
    return sh("git", "-C", str(CLON), *a, timeout=timeout)


def leer_estado():
    try:
        return json.loads(EST_F.read_text())
    except Exception:
        return {}


def guardar(e):
    e["ts"] = int(time.time())
    ST.mkdir(parents=True, exist_ok=True)
    t = EST_F.with_suffix(".tmp")
    t.write_text(json.dumps(e, ensure_ascii=False, indent=1))
    t.replace(EST_F)


def sha_de(ref):
    rc, out = git("rev-parse", "-q", "--verify", f"{ref}^{{commit}}")
    return out.strip() if rc == 0 and out.strip() else None


def es_squash_de_pr(sha, asunto=""):
    """True/False, o None si GitHub no respondió. (Squash, o merge de PR con el asunto editado.)"""
    rc, out = sh("gh", "api", f"repos/{MONO}/commits/{sha}/pulls", "-H", "Accept: application/vnd.github+json", timeout=60)
    if rc != 0:
        return None
    try:
        prs = json.loads(out)
    except Exception:
        return None
    if any(isinstance(p, dict) and p.get("merged_at") and p.get("merge_commit_sha") == sha for p in prs or []):
        return True
    # 19-nov: justo después del squash, commits/<sha>/pulls puede venir vacío (GitHub todavía no lo asocia al PR). Fue una
    # falsa alarma con monorepo-off (squash del #626 a las 14:42 UTC, verificado «ok» 5 min después). Si el asunto termina
    # en «(#N)», se pregunta por ese PR: vale solo si está mergeado y su merge_commit_sha es este commit.
    m = PR_EN_ASUNTO_RE.search(asunto or "")
    if not m:
        return False
    rc, out = sh("gh", "api", f"repos/{MONO}/pulls/{m.group(1)}", "-H", "Accept: application/vnd.github+json", timeout=60)
    if rc != 0:
        return False if "HTTP 404" in out else None
    try:
        p = json.loads(out)
    except Exception:
        return None
    return bool(isinstance(p, dict) and p.get("merged_at") and p.get("merge_commit_sha") == sha)


def clasificar(c, vistos):
    """("ok" | "mal" | "dudoso", motivo)"""
    if c["sha"] in vistos:
        return "ok", "marcado visto por el operador"
    m = MERGE_PR_RE.match(c["asunto"])
    if len(c["padres"]) == 2 and c["cn"] == "GitHub" and m:
        return "ok", f"merge del PR #{m.group(1)}"
    # revisión 17-nov: también el committer (los 247 «Sincroniza» de main tienen autor y committer github-actions[bot])
    if c["an"] == BOT and c["cn"] == BOT and SINCRONIZA_RE.match(c["asunto"]):
        return "ok", "sincronización de github-actions[bot]"
    # revisión 17-nov: un merge de PR con el asunto editado («Merge pull request #33: stats — …», 2 padres, committer GitHub)
    # no casa con MERGE_PR_RE: se pregunta a GitHub igual que por un squash (antes era alarma falsa y monorepo-off)
    if len(c["padres"]) == 1 or (len(c["padres"]) == 2 and c["cn"] == "GitHub"):
        r = es_squash_de_pr(c["sha"], c["asunto"])
        if r is None:
            return "dudoso", "no pude preguntar a GitHub si es el squash de un PR"
        if r:
            return "ok", "squash de un PR"
    return "mal", "commit directo (no es el merge de un PR ni una sincronización)"


def commits(desde, hasta):
    rc, out = git("log", "--first-parent", "--reverse", "--format=%H%x00%P%x00%an%x00%cn%x00%s%x1e", f"{desde}..{hasta}")
    if rc != 0:
        raise RuntimeError(f"git log falló: {out[:200]}")
    res = []
    for reg in out.split("\x1e"):
        p = reg.strip("\n").split("\x00")
        if len(p) == 5 and p[0].strip():
            res.append({"sha": p[0].strip(), "padres": p[1].split(), "an": p[2], "cn": p[3], "asunto": p[4]})
    return res


def zonas(sha):
    """Carpetas de primer nivel (apps/<x>, packages/<x> u otra) que toca el commit respecto de su primer padre."""
    rc, out = git("diff", "--no-relative", "--name-only", f"{sha}^1", sha)
    if rc != 0:
        return []
    z = set()
    for f in out.split():
        p = f.split("/")
        z.add("/".join(p[:2]) if p[0] in ("apps", "packages") and len(p) > 2 else p[0])
    return sorted(z)


def avisar(texto, dry):
    if dry:
        print("   [aviso #infra]", texto[:400])
        return True
    try:
        sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
        import fischer_discord as fd
        canal = json.loads((ST / "discord-channels.json").read_text()).get("infra")
        try:   # sin el lock de specs (pedidos-watch lo retiene mucho); si no se puede leer, con fd.leer
            ap = json.loads((ST / "specs.json").read_text()).get("approver")
        except Exception:
            ap = (fd.leer("specs") or {}).get("approver")
        fd.post(canal, texto, mention=ap)
        return True
    except Exception as ex:
        print(f"[vigía] no pude avisar en #infra: {ex}")
        return False


def texto_alarma(malos):
    lineas = []
    for c in malos[:5]:
        z = zonas(c["sha"]) if c["padres"] else []
        dep = [x for x in z if x + "/" in DESPLIEGAN]
        lineas.append(f"• `{c['sha'][:10]}` «{c['asunto'][:100]}» (autor {c['an']}, committer {c['cn']})"
                      + (f" · toca {', '.join(z[:6])}" if z else "")
                      + (f" · **{', '.join(dep)} despliega con cada push a main: ya se desplegó**" if dep else ""))
    return ("🚨 **Commit directo a main del monorepo** (no es el merge de un PR ni una sincronización):\n"
            + "\n".join(lineas) + ("\n…" if len(malos) > 5 else "")
            + "\nSi tocó `apps/nova`, `apps/wapi-go`, `apps/pay` o `apps/ads`, ya se desplegó. Puse `state/monorepo-off`: todo lo del monorepo en Jerry "
              "queda en pausa (lo demás sigue). Para seguir: revisarlo, `python3 ~/pipeline/vigia-main-mono.py --visto <sha>` "
              "y borrar `~/pipeline/state/monorepo-off`.")


def main():
    ap = argparse.ArgumentParser(description="Vigía de main del monorepo (plan v3 §2.3 c)")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--desde")
    ap.add_argument("--visto")
    a = ap.parse_args()
    if not (CLON / ".git").exists():
        print(f"[vigía] no está el clon {CLON}: nada que vigilar")
        return 0
    est = leer_estado()
    vistos = list(est.get("vistos") or [])
    if a.visto:
        sha = sha_de(a.visto)
        if not sha:
            print(f"[vigía] no encuentro el commit {a.visto} en {CLON}")
            return 1
        if sha not in vistos:
            vistos.append(sha)
        est["vistos"] = vistos[-200:]
        cur = est.get("visto")
        # main reescrito (el cursor ya no está en la historia): el operador acepta el main nuevo desde ese commit
        if cur and sha_de(cur) and git("merge-base", "--is-ancestor", cur, sha)[0] != 0 and \
                git("merge-base", "--is-ancestor", sha, cur)[0] != 0:
            est["visto"] = sha
        if not a.dry:
            guardar(est)
        print(f"[vigía] {sha[:10]} marcado visto: la próxima pasada lo deja pasar. state/monorepo-off "
              f"{'sigue puesto: bórralo cuando esté revisado' if OFF_F.exists() else 'no está puesto'}")
        return 0
    rc, out = git("fetch", "-q", "origin", "main", timeout=600)
    if rc != 0:
        print(f"[vigía] fetch falló: {out.strip()[:200]}")
        return 0
    tip = sha_de("origin/main")
    if not tip:
        print("[vigía] no hay origin/main en el clon")
        return 0
    desde = a.desde or est.get("visto")
    if not desde:
        if not a.dry:
            est["visto"] = tip
            guardar(est)
        print(f"[vigía] primera corrida: arranco en origin/main ({tip[:10]}) sin revisar hacia atrás")
        return 0
    d = sha_de(desde)
    malos, dudosos, cursor, trabado = [], [], d, False
    if not d or git("merge-base", "--is-ancestor", d, tip)[0] != 0:
        # el último commit visto ya no está en main: alguien reescribió main (force push)
        malos.append({"sha": tip, "padres": [], "an": "?", "cn": "?",
                      "asunto": f"main reescrito: {desde[:10]} ya no está en la historia de origin/main (¿force push?)"})
        lista, cursor = [], est.get("visto") or desde
    else:
        lista = commits(d, tip)
    for c in lista:
        v, motivo = clasificar(c, vistos)
        print(f"   {c['sha'][:10]} {v:6} {motivo} · {c['asunto'][:80]}")
        if v == "mal":
            malos.append(c)
        elif v == "dudoso":
            dudosos.append(c)
        if v != "ok":
            trabado = True
        elif not trabado:
            cursor = c["sha"]
    if malos:
        print(f"[vigía] ALARMA: {len(malos)} commit(s) a main que no son merges de PR ni sincronizaciones")
        if not a.dry:
            OFF_F.parent.mkdir(parents=True, exist_ok=True)
            OFF_F.touch()
        avisados = list(est.get("avisados") or [])
        nuevos = [c for c in malos if c["sha"] not in avisados]
        if nuevos and avisar(texto_alarma(nuevos), a.dry):
            est["avisados"] = (avisados + [c["sha"] for c in nuevos])[-200:]
    if dudosos:
        est["sin_verificar"] = int(est.get("sin_verificar") or 0) + 1
        if est["sin_verificar"] == SIN_VERIFICAR_AVISO:
            avisar(f"⚠️ Vigía de main del monorepo: hace 1 h que no puedo preguntarle a GitHub por {len(dudosos)} commit(s) "
                   f"de main (`{dudosos[0]['sha'][:10]}` «{dudosos[0]['asunto'][:80]}»). No avanzo hasta verificarlos.", a.dry)
    else:
        est["sin_verificar"] = 0
    if not a.dry:
        est["visto"] = cursor
        guardar(est)
    print(f"[vigía] {len(lista)} commit(s) nuevos en main hasta {tip[:10]}: {len(malos)} alarma(s), {len(dudosos)} sin verificar"
          + ("" if a.dry else f"; cursor en {str(cursor)[:10]}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
