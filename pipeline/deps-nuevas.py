#!/usr/bin/env python3
"""Gate de dependencias (osv-scanner y trivy) que solo falla por vulnerabilidades NUEVAS respecto de la base.

Uso (desde el worktree del repo): deps-nuevas.py <commit-base>
Escanea los manifiestos y lockfiles de la base (git show) y los del árbol de trabajo, con las mismas herramientas, y compara
(paquete, vulnerabilidad). Salida: 0 = sin vulnerabilidades nuevas; 2 = aviso (las "nuevas" vienen de un lockfile que el PR
agrega sin cambiar su manifiesto: ya estaban en lo desplegado, el lockfile solo las hace visibles); 1 = vulnerabilidades nuevas.
Antes (hasta el 17-oct) osv y trivy escaneaban el repo entero: versionar composer.lock fallaba siempre por lo que ya había.
"""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

LOCKS = re.compile(r"(^|/)(composer\.lock|package-lock\.json|pnpm-lock\.yaml|yarn\.lock|poetry\.lock|uv\.lock|Cargo\.lock|go\.sum|requirements[^/]*\.txt)$")
MANIF = re.compile(r"(^|/)(composer\.json|package\.json|pyproject\.toml|Cargo\.toml|go\.mod)$")
FUERA = re.compile(r"(^|/)(node_modules|vendor|dist|build|\.git)/")
MANIF_DE = {"composer.lock": "composer.json", "package-lock.json": "package.json", "pnpm-lock.yaml": "package.json",
            "yarn.lock": "package.json", "poetry.lock": "pyproject.toml", "uv.lock": "pyproject.toml", "Cargo.lock": "Cargo.toml",
            "go.sum": "go.mod"}


def git(*a):
    return subprocess.run(["git", *a], capture_output=True, text=True).stdout


def copiar(destino, base=None):
    """Copia manifiestos y lockfiles (de la base con git show, o del árbol de trabajo) a `destino`. Devuelve {ruta: contenido}."""
    rutas = git("ls-tree", "-r", "--name-only", base).split() if base else \
        git("ls-files", "--cached", "--others", "--exclude-standard").split()
    out = {}
    for r in rutas:
        if FUERA.search(r) or not (LOCKS.search(r) or MANIF.search(r)):
            continue
        if base:
            # 17-nov (plan v3 §4.4): `<rev>:./<ruta>`; ls-tree da rutas relativas a la carpeta actual (en el monorepo,
            # apps/<app>) y `<rev>:<ruta>` las buscaba desde la raíz: la base quedaba vacía y toda vulnerabilidad era «nueva»
            txt = subprocess.run(["git", "show", f"{base}:./{r}"], capture_output=True).stdout
        else:
            if not os.path.isfile(r):
                continue
            txt = Path(r).read_bytes()
        p = Path(destino) / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(txt)
        out[r] = txt
    return out


def osv(d):
    r = subprocess.run(["osv-scanner", "scan", "-r", "--format", "json", d], capture_output=True, text=True)
    vulns = set()
    try:
        for res in json.loads(r.stdout or "{}").get("results") or []:
            src = os.path.relpath((res.get("source") or {}).get("path", ""), d)
            for pk in res.get("packages") or []:
                nombre = (pk.get("package") or {}).get("name")
                for v in pk.get("vulnerabilities") or []:
                    vulns.add((src, nombre, v.get("id")))
    except json.JSONDecodeError:
        pass
    return vulns


def trivy(d):
    r = subprocess.run(["trivy", "fs", "-q", "--scanners", "vuln", "--severity", "HIGH,CRITICAL", "--format", "json", d],
                       capture_output=True, text=True)
    vulns = set()
    try:
        for res in json.loads(r.stdout or "{}").get("Results") or []:
            for v in res.get("Vulnerabilities") or []:
                vulns.add((res.get("Target"), v.get("PkgName"), v.get("VulnerabilityID")))
    except json.JSONDecodeError:
        pass
    return vulns


def main():
    base = sys.argv[1]
    tmp = Path(tempfile.mkdtemp(prefix="deps-nuevas-"))
    try:
        b, h = tmp / "base", tmp / "head"
        fb, fh = copiar(b, base), copiar(h)
        nuevos = {}
        for nombre, f in (("osv-scanner", osv), ("trivy", trivy)):
            vb, vh = f(str(b)), f(str(h))
            print(f"{nombre}: {len(vb)} en la base, {len(vh)} en el PR")   # si las dos dan 0 en un repo con lockfiles, mirar la herramienta
            n = sorted(vh - vb, key=str)
            if n:
                nuevos[nombre] = n
        if not nuevos:
            print("sin vulnerabilidades nuevas respecto de la base")
            return 0
        # lockfiles que el PR agrega sin tocar su manifiesto: lo que muestran ya estaba en lo desplegado
        agregados = [r for r in fh if LOCKS.search(r) and r not in fb]
        sin_manifiesto = [r for r in agregados
                          if fh.get(str(Path(r).parent / MANIF_DE.get(Path(r).name, "-")).lstrip("./")) ==
                          fb.get(str(Path(r).parent / MANIF_DE.get(Path(r).name, "-")).lstrip("./"))]
        for nombre, n in nuevos.items():
            print(f"{nombre}: {len(n)} vulnerabilidad(es) que no están en la base")
            for x in n[:40]:
                print("  ", " · ".join(str(y) for y in x))
        todas_de_lock_nuevo = all(any(str(x[0]).endswith(r) or r.endswith(str(x[0]).lstrip("./")) for r in sin_manifiesto)
                                  for n in nuevos.values() for x in n)
        if sin_manifiesto and todas_de_lock_nuevo:
            print(f"aviso: vienen de lockfile(s) nuevo(s) sin cambio de manifiesto ({', '.join(sin_manifiesto)}): ya estaban en lo desplegado")
            return 2
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
