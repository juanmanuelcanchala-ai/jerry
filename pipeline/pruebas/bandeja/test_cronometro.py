"""25-nov (Juan: «un cronómetro de los encargos con las trazas de qué pasa en cada parte para ir optimizando»; y la regla de
pruebas): cronometro.sh (BASH_ENV del agente), cronometro.py (lector y resumen) y lo que encargo.py hace con ellos.
    ~/pipeline/pruebas/correr.sh [<encargo.py> <cronometro.py> <cronometro.sh>] -- -q test_cronometro.py
Sin red: bash de verdad para el script; encargo.py con los dobles de test_revision_encargos.
"""
import importlib.util
import json
import subprocess
import time
import types
from pathlib import Path

import pytest

from test_revision_encargos import en  # noqa: F401 (en es un fixture)
from test_perfiles_encargo import gw  # noqa: F401 (gw es un fixture)

AQUI = Path(__file__).parent
SH = AQUI / "cronometro.sh"
PY = AQUI / "cronometro.py"
pytestmark = pytest.mark.skipif(not (SH.is_file() and PY.is_file()), reason="cronometro.sh/py no están (ni vivos ni candidatos)")


@pytest.fixture
def cr():
    sp = importlib.util.spec_from_file_location("cronometro_prueba", PY)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    return m


def _bash(cmd, trazas, extra=None):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(trazas.parent), "BASH_ENV": str(SH), "JERRY_CRONO": str(trazas),
           "LANG": "C.UTF-8", **(extra or {})}
    cwd = str(trazas.parent) if trazas.parent.is_dir() else str(trazas.parent.parent)
    return subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, env=env, cwd=cwd, timeout=60)


# ---------------------------------------------------------------- cronometro.sh

def test_sh_anota_inicio_fin_y_codigo_sin_cambiar_nada(tmp_path):
    t = tmp_path / ".trazas.tsv"
    r = _bash("echo hola; exit 3", t)
    assert (r.returncode, r.stdout, r.stderr) == (3, "hola\n", "")
    r = _bash("set -euo pipefail; false", t)
    assert r.returncode == 1 and r.stderr == ""
    lineas = [l.split("\t") for l in t.read_text().splitlines()]
    assert [l[0] for l in lineas] == ["i", "f", "i", "f"]
    assert lineas[0][4] == "echo hola; exit 3" and lineas[0][3] == str(tmp_path) and lineas[1][3] == "3"
    assert lineas[3][3] == "1" and lineas[0][2] == lineas[1][2]


def test_sh_solo_el_primer_nivel_y_sin_saltos_ni_tabs(tmp_path):
    t = tmp_path / ".trazas.tsv"
    _bash('bash -c "bash -c true"; printf "a\\tb\\n" >/dev/null\necho dos >/dev/null', t)
    lineas = t.read_text().splitlines()
    assert len(lineas) == 2, lineas   # los bash de adentro no anotan
    cmd = lineas[0].split("\t", 4)[4]
    assert "\n" not in cmd and "⏎" in cmd and len(lineas[0].split("\t")) == 5


def test_sh_sin_jerry_crono_o_dentro_no_anota(tmp_path):
    t = tmp_path / ".trazas.tsv"
    r = subprocess.run(["bash", "-c", "echo x"], capture_output=True, text=True, timeout=30,
                       env={"PATH": "/usr/bin:/bin", "BASH_ENV": str(SH)})
    assert r.stdout == "x\n" and r.stderr == ""
    _bash("true", t, {"JERRY_CRONO_DENTRO": "1"})
    assert not t.exists()


def test_sh_no_puede_escribir_y_sigue(tmp_path):
    t = tmp_path / "no-existe" / ".trazas.tsv"
    r = _bash("echo sigue; exit 4", t)
    assert (r.returncode, r.stdout, r.stderr) == (4, "sigue\n", "")


# ---------------------------------------------------------------- categorías (comandos reales del encargo de Direct Send)

@pytest.mark.parametrize("cmd, cat", [
    ("P=enc11242126396eec; timeout 3000 docker exec $P-php php artisan test tests/Feature/User tests/Unit 2>&1 | tail", "tests"),
    ("P=x; cd ~/w && git add apps/accounts && git commit -q -m fix && timeout 3000 docker exec $P-php php vendor/bin/pest tests", "tests"),
    ("sleep 60; gh pr checks 1233 -R Funnelchat20/Funnelchat 2>&1 | head -20", "espera_ci"),
    ("gh run watch 45518409360 -R Funnelchat20/Funnelchat --exit-status", "espera_ci"),
    ("cd ~ && timeout 1800 python3 ~/pipeline/revisar-pr.py 1233 --repo Funnelchat20/Funnelchat 2>&1 | tail -30", "revision_merge_deploy"),
    ("cd ~ && timeout 1800 ~/pipeline/mergear-pr.sh 1233 2>&1 | tail -3", "revision_merge_deploy"),
    ("cd apps/backoffice && export X=0; timeout 900 corepack pnpm build 2>&1 | tail -6; git status --short", "build"),
    ("cd apps/backoffice && timeout 900 corepack pnpm install --frozen-lockfile 2>&1 | tail -4", "instalar"),
    ("P=x; docker exec $P-php composer install --no-interaction 2>&1 | tail -8", "instalar"),
    ("set -e; P=x; docker network create $P-net >/dev/null\ndocker run -d --name $P-mysql mysql:8", "docker"),
    ("cd ~/repos/Funnelchat && git fetch -q origin && git log -1 --oneline origin/main", "git_gh"),
    ("gh issue view 1215 -R Funnelchat20/Funnelchat --json title", "git_gh"),
    ("cd ~/w/apps/accounts/back && sed -n 1,80p app/Modules/User/Support/BetaTokens.php", "leer_editar"),
    ("python3 - <<'EOF'\np='x'\nEOF", "leer_editar"),
    ("bash ~/pipeline/qa/qa-record.sh front guion.js salida", "evidencia"),
    ("node --version", "otro"),
])
def test_categorias(cr, cmd, cat):
    assert cr.categoria(cmd.replace("\n", " ⏎ ")) == cat


# ---------------------------------------------------------------- lector y resumen

def _encargo(tmp_path, trazas, st=None, log=None):
    d = tmp_path / "1125-010000-prueba"
    d.mkdir(parents=True)
    st = {"id": d.name, "estado": "terminado", "creado_at": 1000, "claude_fin_at": 2000, "terminado_at": 2100,
          "intentos": [{"cuenta": "kiro-opus:cuenta2", "seg": 900, "ok": True, "ini": 1060}], **(st or {})}
    (d / "estado.json").write_text(json.dumps(st))
    (d / ".trazas.tsv").write_text("".join(trazas))
    if log is not None:
        (d / "encargo.log").write_text(log)
    return d, st


def test_resumen_reparte_el_tiempo(cr, tmp_path):
    # intento 1060..1960; tests 1100..1700 (600 s), espera de CI 1700,5..1760 (coma decimal), git 1800..1810
    d, st = _encargo(tmp_path, [
        "i\t1100.0\t11\t/w\ttimeout 3000 docker exec x php artisan test tests/Unit\n", "f\t1700.0\t11\t0\n",
        "i\t1700,5\t12\t/w\tsleep 60; gh pr checks 1\n", "f\t1760,5\t12\t0\n",
        "i\t1800\t13\t/w\tgit push -u origin hermes/accounts-1\n", "f\t1810\t13\t1\n",
    ])
    r = cr.resumen(d, st)
    p = r["por_categoria_s"]
    assert (p["tests"], p["espera_ci"], p["git_gh"]) == (600, 60, 10)
    assert p["modelo"] == 900 - 670 and r["agente_s"] == 900
    assert (r["espera_turno_s"], r["entrega_s"], r["total_s"]) == (60, 100, 1100)
    assert r["comandos"] == 3 and r["sin_fin"] == 0 and r["con_trazas"]
    assert r["largos"][0]["cat"] == "tests" and r["largos"][0]["seg"] == 600
    assert list(p)[0] == "tests" and list(p)[-1] == "modelo"
    assert "tests 10 min" in cr.linea_corta(r) and "agente 15 min" in cr.linea_corta(r)


def test_linea_corta_de_un_encargo_corto_no_dice_sin_trazas(cr):
    # 25-nov, el encargo de prueba en vivo: 20 s de agente, 3 comandos cortos; antes salía «= sin trazas»
    r = {"agente_s": 20, "espera_turno_s": 240, "con_trazas": True, "por_categoria_s": {"git_gh": 0, "otro": 3, "modelo": 17}}
    linea = cr.linea_corta(r)
    assert "sin trazas" not in linea and "modelo 17 s" in linea and "otro 3 s" in linea and "git_gh" not in linea


def test_comando_sin_fin_se_cierra_con_el_siguiente_y_se_recorta_al_intento(cr, tmp_path):
    d, st = _encargo(tmp_path, [
        "i\t1000\t21\t/w\tpnpm build\n",                      # empezó antes del intento (1060): cuenta desde 1060
        "f\t1100\t21\t0\n",
        "i\t1200\t22\t/w\ttrap x EXIT; pest\n",              # sin «f»: se cierra en 1500
        "i\t1500\t23\t/w\tsed -n 1p a\n", "f\t1501\t23\t0\n",
        "i\t1900\t24\t/w\tsleep 120\n",                       # sin «f» y es el último: hasta el fin del intento (1960)
    ])
    r = cr.resumen(d, st)
    p = r["por_categoria_s"]
    assert p["build"] == 40 and p["tests"] == 300 and p["leer_editar"] == 1 and p["espera_ci"] == 60
    assert r["sin_fin"] == 2 and p["modelo"] == 900 - 401


def test_intentos_desde_el_log_si_no_hay_ini(cr, tmp_path):
    log = ("2026-11-24 21:26:39 arranco\n"
           "2026-11-24 21:30:00 intento 1 con kiro-opus:cuenta2: falló (x)\n"
           "2026-11-24 22:00:00 intento 2 con kiro-opus:cuenta4: ok (y)\n")
    d, st = _encargo(tmp_path, [], st={"intentos": [{"seg": 201}, {"seg": 1800}]}, log=log)
    its = cr.intentos(d, json.loads((d / "estado.json").read_text()))
    t0 = cr._epoch_utc("2026-11-24 21:26:39")
    assert its == [(t0, t0 + 201), (t0 + 201, t0 + 201 + 1800)]
    r = cr.resumen(d)
    assert r["agente_s"] == 2001 and not r["con_trazas"]
    assert r["por_categoria_s"] == {"sin_trazas": 2001}   # sin trazas no se le atribuye al modelo


def test_dia_y_encargo_por_linea_de_comandos(cr, tmp_path, capsys, monkeypatch):
    hoy = time.strftime("%Y-%m-%d", time.gmtime())
    ahora = int(time.time())
    monkeypatch.setattr(cr, "BASE", tmp_path)
    d, _ = _encargo(tmp_path, ["i\t%d\t1\t/w\tphp artisan test\n" % (ahora - 1500), "f\t%d\t1\t0\n" % (ahora - 300)],
                    st={"creado_at": ahora - 2000, "claude_fin_at": ahora - 100, "terminado_at": ahora - 50, "quien": "Alejo Roca",
                        "intentos": [{"seg": 1800, "ini": ahora - 1900}]})
    assert cr.main(["dia", hoy]) == 0
    out = capsys.readouterr().out
    assert "1 encargos terminados, 1 con trazas" in out and "tests" in out and "Alejo Roca" in out
    assert cr.main(["encargo", d.name, "--todos"]) == 0
    out = capsys.readouterr().out
    assert "tests" in out and "php artisan test" in out and "línea de tiempo" in out
    assert cr.main(["json", d.name]) == 0
    assert json.loads(capsys.readouterr().out)["por_categoria_s"]["tests"] == 1200
    assert cr.main(["nada"]) == 2


def test_sh_y_py_juntos(cr, tmp_path):
    """El formato que escribe el .sh es el que lee el .py (con el locale que tenga la máquina)."""
    d = tmp_path / "1125-020000-juntos"
    d.mkdir()
    t = d / ".trazas.tsv"
    _bash("sleep 0.3; exit 2", t, {"LC_ALL": "C.UTF-8"})
    tr = cr.leer_trazas(d)
    assert len(tr) == 1 and tr[0]["rc"] == 2 and 0.25 < tr[0]["fin"] - tr[0]["ini"] < 5 and tr[0]["cmd"] == "sleep 0.3; exit 2"


# ---------------------------------------------------------------- encargo.py

def test_entorno_crono(en, tmp_path):
    en.CRONO_SH = tmp_path / "cronometro.sh"
    d = tmp_path / "enc"
    assert en.entorno_crono(d) == {}   # sin el script, nada
    en.CRONO_SH.write_text("# x\n")
    assert en.entorno_crono(d) == {"BASH_ENV": str(en.CRONO_SH), "JERRY_CRONO": str(d / ".trazas.tsv")}
    (en.STATE / "cronometro-off").write_text("")
    assert en.entorno_crono(d) == {}


def test_correr_kiro_lleva_el_cronometro_y_el_intento_su_inicio(en, gw, tmp_path):
    d = tmp_path / "enc"
    d.mkdir()
    vistos = []

    def correr_en_grupo(cmd, **kw):
        vistos.append(kw)
        return subprocess.CompletedProcess(cmd, 0, "ok", "")
    en.CLAUDE_TAREA = tmp_path / "claude-tarea"
    en.CLAUDE_TAREA.write_text("#!/bin/sh\n")
    en.CRONO_SH = SH
    en.correr_kiro(types.SimpleNamespace(correr_en_grupo=correr_en_grupo), d, "p", "1125-010000-x", "opus", "xhigh")
    env = vistos[0]["env"]
    assert env["BASH_ENV"] == str(SH) and env["JERRY_CRONO"] == str(d / ".trazas.tsv") and env["JERRY_ENCARGO"]
    src = Path(en.__file__).read_text()
    assert src.count('"ini": round(t0)') == 2   # Kiro y Claude Code anotan cuándo empezó cada intento


def test_anotar_tiempos_guarda_y_anota(en, tmp_path):
    en.CRONO_PY = PY
    d, st = _encargo(tmp_path, ["i\t1100\t1\t/w\tvendor/bin/pest\n", "f\t1400\t1\t0\n"])
    en.anotar_tiempos(d, st)
    assert st["tiempos"]["por_categoria_s"]["tests"] == 300
    assert json.loads((d / "estado.json").read_text())["tiempos"]["agente_s"] == 900
    assert "tiempos: agente 15 min = " in (d / "encargo.log").read_text()


def test_anotar_tiempos_sin_cronometro_no_corta(en, tmp_path):
    en.CRONO_PY = tmp_path / "no-existe.py"
    d, st = _encargo(tmp_path, [])
    en.anotar_tiempos(d, st)
    assert "tiempos" not in st and "cronómetro: no pude resumir" in (d / "encargo.log").read_text()


def test_reglas_de_pruebas(en):
    r = en.REGLAS
    assert "solo los tests del cambio" in r and "UNA sola vez, al final" in r
    assert "NO corras la batería en main" in r and "solo los tests que fallaron" in r
    assert "rama de hotfix" in r and "Nunca dos baterías grandes a la vez" in r
