#!/usr/bin/env python3
"""Centinela, nivel 9: subdominios colgados. Cada 6 h revisa los nombres *.funnelchat.(app|io|com) que aparecen en los repos:
si resuelven pero el certificado que presentan no es para ese nombre, el DNS apunta a un servidor ajeno (ej. una IP de AWS que
se liberó y ahora es de otro) y cualquiera con esa IP podría sacar un certificado válido y hacerse pasar por nosotros.

Avisa en #infra (con mención) la primera vez que ve uno, recuerda una vez por día mientras siga y avisa cuando se arregla.
Estado en ~/pipeline/state/dominios.json. Solo hace DNS, TLS y lee los repos en ~/repos/ro (no toca nada).
17-oct: dos subdominios de un servicio legacy migrado apuntaban a servidores de terceros.
"""
import json, re, socket, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HOME = Path.home()
ST_F = HOME / "pipeline" / "state" / "dominios.json"
REPOS = HOME / "repos" / "ro"
HOST_RE = re.compile(r"\b([a-z0-9][a-z0-9-]*\.)+funnelchat\.(app|io|com)\b")
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sys.path.insert(1, str(HOME / "pipeline"))


def nombres():
    hosts = set()
    for repo in sorted(p for p in REPOS.iterdir() if (p / ".git").exists()):
        rama = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "origin/HEAD"], capture_output=True,
                              text=True).stdout.strip() or "origin/main"
        out = subprocess.run(["git", "-C", str(repo), "grep", "-h", "-o", "-I", "-E", HOST_RE.pattern.replace("\\b", ""), rama],
                             capture_output=True, text=True).stdout
        hosts |= {h.strip().lower() for h in out.split() if h and not h.startswith("-")}
    return sorted(hosts)


def san(host):
    try:
        cert = subprocess.run(["openssl", "s_client", "-connect", f"{host}:443", "-servername", host], input="",
                              capture_output=True, text=True, timeout=10).stdout
        ext = subprocess.run(["openssl", "x509", "-noout", "-ext", "subjectAltName", "-subject"], input=cert,
                             capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return None
    return ext if "DNS:" in ext or "subject=" in ext else None


def revisar(host):
    try:
        ip = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)[0][4][0]
    except Exception:
        return host, {"estado": "sin_dns"}
    txt = san(host)
    if txt is None:
        return host, {"estado": "sin_tls", "ip": ip}
    nombres_cert = re.findall(r"DNS:([^,\s]+)", txt)
    padre = host.split(".", 1)[1]
    ok = any(n == host or n == f"*.{padre}" for n in nombres_cert)
    # funnelchat.app tiene DNS comodín: x.y.funnelchat.app cae en nuestro servidor con *.funnelchat.app, que no cubre dos niveles.
    # Eso es nuestro (certificado propio); colgado es cuando el certificado es de OTRO dominio.
    propio = any(re.search(r"(^|\.)funnelchat\.(app|io|com)$", n.lstrip("*.")) for n in nombres_cert)
    estado = "ok" if ok else "propio_no_cubre" if propio else "ajeno"
    return host, {"estado": estado, "ip": ip, "cert": ", ".join(nombres_cert[:3]) or txt.strip()[:80]}


def avisar(texto, mencion=True):
    try:
        import fischer_discord as fd
        ch = json.loads((HOME / "pipeline" / "state" / "discord-channels.json").read_text())["infra"]
        fd.post(ch, texto, mention=fd.leer("specs").get("approver") if mencion else None)
    except Exception as e:
        print("no pude avisar:", e)


def main():
    st = json.loads(ST_F.read_text()) if ST_F.exists() else {"ajenos": {}}
    hosts = nombres()
    with ThreadPoolExecutor(max_workers=12) as ex:
        res = dict(ex.map(revisar, hosts))
    hoy = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    ajenos = {h: r for h, r in res.items() if r["estado"] == "ajeno"}
    nuevos = [h for h in ajenos if h not in st["ajenos"]]
    arreglados = [h for h in st["ajenos"] if h not in ajenos and res.get(h, {}).get("estado") in ("ok", "sin_dns")]
    if nuevos:
        avisar("🔴 **Subdominio colgado** (el DNS apunta a un servidor ajeno: cualquiera con esa IP podría hacerse pasar por nosotros):\n"
               + "\n".join(f"- `{h}` → {ajenos[h]['ip']}, certificado de «{ajenos[h]['cert']}»" for h in nuevos)
               + "\nHay que borrar o corregir ese registro DNS y revisar si algo nuestro todavía le manda tráfico o claves.")
        try:
            import hallazgo
            hallazgo.anotar("dominios", f"Subdominio colgado: {', '.join(nuevos)}",
                            "; ".join(f"{h} → {ajenos[h]['ip']} (cert {ajenos[h]['cert']})" for h in nuevos),
                            "Borrar o corregir el registro DNS (persona con acceso).", "Riesgo de suplantación del subdominio")
        except Exception as e:
            print("no pude anotar:", e)
    elif ajenos and st.get("recordado") != hoy:
        avisar("Recordatorio: siguen colgados " + ", ".join(f"`{h}`" for h in ajenos) + " (el DNS apunta a servidores ajenos).", mencion=False)
    if ajenos and st.get("recordado") != hoy:
        st["recordado"] = hoy
    for h in arreglados:
        avisar(f"🟢 `{h}` ya no apunta a un servidor ajeno.", mencion=False)
    st["ajenos"] = {h: {**r, "desde": st["ajenos"].get(h, {}).get("desde") or int(time.time())} for h, r in ajenos.items()}
    st["ultima"] = int(time.time())
    st["resumen"] = {e: sum(1 for r in res.values() if r["estado"] == e) for e in ("ok", "ajeno", "propio_no_cubre", "sin_tls", "sin_dns")}
    st["sin_tls"] = sorted(h for h, r in res.items() if r["estado"] == "sin_tls")
    t = ST_F.with_suffix(".tmp")
    t.write_text(json.dumps(st, ensure_ascii=False, indent=1))
    t.replace(ST_F)
    print(datetime.now(timezone.utc).isoformat(timespec="seconds"), len(hosts), "nombres", st["resumen"],
          "ajenos:", ", ".join(ajenos) or "-")


if __name__ == "__main__":
    main()
