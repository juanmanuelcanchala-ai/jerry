#!/usr/bin/env python3
"""Conecta el CLI de Oracle Cloud (oci) de Jerry 2.0 con la llave de API que Juan agregó en la consola (26-nov).

Uso: oci-conectar.py < vista-previa.txt     (o: oci-conectar.py vista-previa.txt)

La entrada es la «Vista previa del archivo de configuración» que muestra la consola de OCI al agregar la llave pública
~/.oci/jerry_oci_api_key_public.pem (Perfil → Configuración del usuario → Claves de API → Agregar clave de API → Pegar
clave pública). Trae user, fingerprint, tenancy y region (identificadores, no secretos). Se escribe ~/.oci/config (600)
con key_file = la llave privada de Jerry, que nunca sale de hermes, se comprueba que la huella sea la de esa llave y se
prueba con una lectura (`oci iam region-subscription list`).
"""
import re
import subprocess
import sys
from pathlib import Path

OCI = Path.home() / ".oci"
LLAVE = OCI / "jerry_oci_api_key.pem"
CONFIG = OCI / "config"
OCI_BIN = Path.home() / ".local/bin/oci"
CLAVES = ("user", "fingerprint", "tenancy", "region")
OCID_RE = re.compile(r"^ocid1\.(user|tenancy)\.[a-z0-9]+\.[a-z0-9-]*\.[a-z0-9]+$")


def huella():
    der = subprocess.run(["openssl", "rsa", "-pubout", "-outform", "DER", "-in", str(LLAVE)], capture_output=True,
                         check=True).stdout
    out = subprocess.run(["openssl", "md5", "-c"], input=der, capture_output=True, check=True).stdout.decode()
    return out.split("= ")[-1].strip()


def leer(texto):
    d = {}
    for linea in texto.splitlines():
        m = re.match(r"^\s*(user|fingerprint|tenancy|region)\s*=\s*([^\s#]+)", linea)
        if m:
            d[m.group(1)] = m.group(2)
    falta = [k for k in CLAVES if k not in d]
    if falta:
        sys.exit("falta en la vista previa: " + ", ".join(falta))
    for k in ("user", "tenancy"):
        if not OCID_RE.match(d[k]) or not d[k].startswith(f"ocid1.{k}."):
            sys.exit(f"{k} no parece un OCID de {k}")
    if not re.match(r"^[a-z]{2}-[a-z]+-\d$", d["region"]):
        sys.exit("region no parece una región de OCI (p. ej. us-ashburn-1)")
    return d


def main(argv):
    texto = Path(argv[0]).read_text() if argv else sys.stdin.read()
    d = leer(texto)
    h = huella()
    if d["fingerprint"].lower() != h.lower():
        sys.exit(f"la huella de la consola ({d['fingerprint']}) no es la de la llave de Jerry ({h}): ¿pegaste otra llave?")
    CONFIG.write_text("[DEFAULT]\n" + "".join(f"{k}={d[k]}\n" for k in CLAVES) + f"key_file={LLAVE}\n")
    CONFIG.chmod(0o600)
    r = subprocess.run([str(OCI_BIN), "iam", "region-subscription", "list", "--output", "table"], capture_output=True,
                       text=True, timeout=120)
    if r.returncode != 0:
        print(r.stderr[-800:])
        sys.exit("la configuración quedó escrita, pero OCI rechazó la prueba (la llave recién agregada puede tardar un minuto)")
    print(r.stdout[-1500:])
    print("Listo: oci de Jerry conectado (~/.oci/config).")


if __name__ == "__main__":
    main(sys.argv[1:])
