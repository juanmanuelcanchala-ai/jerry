#!/usr/bin/env python3
"""Puerta del presupuesto del prompt de Nova para los gates (la llama repo-tests/nova.sh). 12-nov (B93).

Aplica las mismas reglas que merge-auto.py (presupuesto_prompt_nova) pero ANTES del PR y sobre lo que hay en disco en el
worktree, para que el programador lo vea en la ronda y no cuando el PR ya está abierto y frenado. No importa merge-auto.py
(al cargarlo toma el lock): las funciones de medición son copia de las suyas; si cambian allá, cámbialas aquí.

Uso: prompt-nova-neto.py <worktree> <base>     (base = merge-base con origin/main)
Sale 1 e imprime una línea «REGRESION: …» si el PR quedaría frenado. Si no puede medir, avisa y sale 0: el freno de
merge-auto sigue siendo el control final. Interruptor: si existe ~/pipeline/state/prompt-nova-gate-off, sale 0.
"""
import ast
import io
import json
import re
import subprocess
import sys
import tokenize
from pathlib import Path

ST = Path.home() / "pipeline" / "state"
PROMPT_NOVA = "nova/backend/app/agent/system_prompt.py"
HECHOS = "nova/backend/app/lib/hechos_del_producto.py"
PROMPT_NOVA_DIR = "nova/backend/app/agent/prompt"
TEST_TOPES = "nova/backend/tests/test_prompt_por_dominio.py"
RE_IMPORT = re.compile(r"\s*(from\s+app\.(?!config\b|agent\.prompt\b|lib\.hechos_del_producto\b)\S+\s+import"
                       r"|import\s+app\.(?!agent\.prompt\b))")


def git(wt, *a):
    p = subprocess.run(["git", "-C", str(wt), *a], capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else None


def bytes_sin_comentarios(src):
    if not src:
        return 0
    lineas = src.splitlines(keepends=True)
    try:
        com = {t.start[0] for t in tokenize.generate_tokens(io.StringIO(src).readline)
               if t.type == tokenize.COMMENT and t.line.lstrip().startswith("#")}
    except Exception:
        return len(src.encode())
    return sum(len(ln.encode()) for i, ln in enumerate(lineas, 1) if i not in com)


def bytes_del_nucleo(src):
    try:
        arbol = ast.parse(src)
    except Exception:
        return None
    consts = {}
    for nodo in arbol.body:
        destino = nodo.targets[0] if isinstance(nodo, ast.Assign) and len(nodo.targets) == 1 else \
            nodo.target if isinstance(nodo, ast.AnnAssign) and nodo.value is not None else None
        if isinstance(destino, ast.Name):
            consts[destino.id] = len((ast.get_source_segment(src, nodo.value) or "").encode())
    total = 0
    for nodo in ast.walk(arbol):
        if not (isinstance(nodo, ast.Call) and getattr(nodo.func, "id", getattr(nodo.func, "attr", "")) == "Fragmento"):
            continue
        args = list(nodo.args) + [k.value for k in nodo.keywords]
        kw = {k.arg: k.value for k in nodo.keywords}
        dominios = kw.get("dominios", nodo.args[1] if len(nodo.args) > 1 else None)
        texto = kw.get("texto", nodo.args[2] if len(nodo.args) > 2 else None)
        if dominios is None or texto is None or not args:
            continue
        nombres = {getattr(x, "value", None) for x in ast.walk(dominios) if isinstance(x, ast.Constant)} | \
                  {x.id for x in ast.walk(dominios) if isinstance(x, ast.Name)}
        if not nombres & {"nucleo", "NUCLEO"}:
            continue
        total += consts[texto.id] if isinstance(texto, ast.Name) and texto.id in consts else \
            len((ast.get_source_segment(src, texto) or "").encode())
    return total


def fuentes_rev(wt, rev):
    """{archivo: fuente} del prompt en una revisión."""
    ls = git(wt, "ls-tree", "--name-only", rev, PROMPT_NOVA_DIR + "/")
    carpeta = sorted(x.strip() for x in (ls or "").splitlines() if x.strip().endswith(".py"))
    out = {}
    for a in [PROMPT_NOVA, HECHOS] + carpeta:
        src = git(wt, "show", f"{rev}:./{a}")   # 17-nov (plan v3 §4.4): relativa a wt (en el monorepo, apps/nova)
        if src is not None:
            out[a] = src
    return out


def fuentes_disco(wt):
    """{archivo: fuente} del prompt tal como está en el worktree (con lo que aún no tiene commit)."""
    d = Path(wt) / PROMPT_NOVA_DIR
    carpeta = sorted(f"{PROMPT_NOVA_DIR}/{p.name}" for p in d.glob("*.py")) if d.is_dir() else []
    out = {}
    for a in [PROMPT_NOVA, HECHOS] + carpeta:
        p = Path(wt) / a
        if p.is_file():
            out[a] = p.read_text(encoding="utf-8", errors="replace")
    return out


def medir(fuentes):
    """(total, núcleo, {archivo: bytes}) o None si no hay prompt o el núcleo no parsea."""
    if not any(a == PROMPT_NOVA or a.startswith(PROMPT_NOVA_DIR + "/") for a in fuentes):
        return None
    por, nucleo = {}, 0
    for a, src in fuentes.items():
        por[a] = bytes_sin_comentarios(src)
        if a.startswith(PROMPT_NOVA_DIR + "/"):
            n = bytes_del_nucleo(src)
            if n is None:
                return None
            nucleo += n
    return sum(por.values()), nucleo, por


def imports_nuevos(base, disco):
    """Imports de app.* que están en disco y no en la base (por archivo, contando repeticiones). Mira también hechos."""
    nuevos = []
    for a, src in disco.items():
        antes = [ln.strip() for ln in (base.get(a) or "").splitlines() if RE_IMPORT.match(ln)]
        for ln in (x.strip() for x in src.splitlines() if RE_IMPORT.match(x)):
            if ln in antes:
                antes.remove(ln)
            else:
                nuevos.append(ln)
    return nuevos


def main():
    if len(sys.argv) < 3:
        print("uso: prompt-nova-neto.py <worktree> <base>")
        return 0
    wt, base = sys.argv[1], sys.argv[2]
    if (ST / "prompt-nova-gate-off").exists():
        print("[prompt-nova] puerta apagada (state/prompt-nova-gate-off)")
        return 0
    if git(wt, "rev-parse", "-q", "--verify", base + "^{commit}") is None:
        print(f"[prompt-nova] no pude medir: la base {base} no existe en el worktree (merge-auto lo mide después)")
        return 0
    f_base, f_disco = fuentes_rev(wt, base), fuentes_disco(wt)
    m_base, m_disco = medir(f_base), medir(f_disco)
    if m_base is None or m_disco is None:
        print("[prompt-nova] no pude medir el prompt (no está en la ruta de siempre o un módulo no parsea): merge-auto lo mide después")
        return 0
    try:
        cfg = json.loads((ST / "presupuesto-prompt-nova.json").read_text())
    except Exception:
        cfg = {}
    neto_max, tope, nucleo_max = int(cfg.get("neto_max", 1024)), int(cfg.get("tope", 474716)), int(cfg.get("nucleo_neto_max", 0))
    neto = m_disco[0] - m_base[0]
    nucleo = (m_disco[1] - m_base[1]) if m_base[1] else 0   # un PR viejo puesto al día no «crea» el núcleo
    m_main = medir(fuentes_rev(wt, "origin/main"))
    t_main = m_main[0] if m_main else None
    dt = git(wt, "diff", "-U0", base, "--", TEST_TOPES) or ""
    topes = [ln[1:].strip() for ln in dt.splitlines() if re.match(r"[+-](?![+-]).*\bTOPE", ln)]
    imports = imports_nuevos(f_base, f_disco)
    for a in sorted(set(m_base[2]) | set(m_disco[2])):
        d = m_disco[2].get(a, 0) - m_base[2].get(a, 0)
        if d:
            print(f"  {d:+7d} B  {a}")
    print(f"[prompt-nova] neto {neto:+d} B | núcleo {nucleo:+d} B | main {t_main if t_main is not None else '?'} B (tope {tope}) | "
          f"líneas con TOPE tocadas: {len(topes)} | imports nuevos de app.*: {len(imports)} | base {base[:9]}")
    destino = ("llévalo a una nota en el resultado de la tool (tools/core/), a su descripción (tools/registry.py, tools/schemas/) "
               "o al corpus de buscar_en_ayuda (app/support/corpus/ + reindexar); en el prompt solo se corrige lo que quedó falso, "
               "en su lugar y sin alargarlo")
    motivo = None
    if topes:
        motivo = f"el cambio toca los topes del prompt en test_prompt_por_dominio.py ({'; '.join(topes)[:150]}): subir un tope es decisión de Juan"
    elif imports:
        motivo = f"el prompt de Nova importa algo nuevo ({'; '.join(imports)[:150]}): el texto entraría por otro archivo sin medirse; {destino}"
    elif nucleo > nucleo_max:
        motivo = f"el núcleo del prompt de Nova (va en TODOS los turnos) crece {nucleo} B (neto total {neto:+d} B): {destino}"
    elif neto > neto_max:
        motivo = f"el prompt de Nova crece {neto} B netos (máximo {neto_max} B por PR; núcleo {nucleo:+d} B): {destino}"
    elif neto > 0 and t_main is not None and t_main + neto > tope:
        motivo = (f"el prompt de Nova crece {neto} B netos (núcleo {nucleo:+d} B) y main ya pesa {t_main} B, sobre el tope de {tope} B: "
                  f"solo sale un PR con neto <= 0; {destino}")
    if motivo:
        print(f"REGRESION: {motivo}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
