"""Pruebas de la batería en Instabox, sin red: Instabox falso y repos de git de juguete.

    uv run -q --no-project --with pytest python -m pytest -q test_bateria_instabox.py
"""

from __future__ import annotations

import importlib.util
import json
import re
import shutil
import subprocess
import tarfile
import time
from pathlib import Path

import sys

import pytest

AQUI = Path(__file__).resolve().parent


def _cargar(nombre: str, archivo: str):
    spec = importlib.util.spec_from_file_location(nombre, AQUI / archivo)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[nombre] = mod
    spec.loader.exec_module(mod)
    return mod


sys.path.insert(0, str(AQUI))
import bateria_comun as bc  # noqa: E402

bat = _cargar("bateria_instabox", "bateria-instabox.py")
ref = _cargar("refrescar_snapshots", "refrescar-snapshots-instabox.py")

APP_BACK = "apps/accounts/back"
PHPUNIT = """<?xml version="1.0" encoding="UTF-8"?>
<phpunit xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         bootstrap="tests/bootstrap.php"
         colors="true"
         defaultTestSuite="Unit,Feature"
>
    <testsuites>
        <testsuite name="Unit">
            <directory>tests/Unit</directory>
        </testsuite>
        <!-- comentario -->
    </testsuites>
    <groups><exclude><group>migraciones</group></exclude></groups>
    <php>
        <env name="APP_ENV" value="testing"/>
    </php>
</phpunit>
"""


# ---------------------------------------------------------------------------------------------
# Unidades


def tc_start(archivo: str, test: str, flujo: str, pest: bool = False) -> str:
    clase = "\\" + ("P\\" if pest else "") + "Tests\\" + archivo[len("tests/") : -len(".php")].replace("/", "\\")
    return (
        f"##teamcity[testStarted name='{test}' locationHint='php_qn:///data/home/Funnelchat/{APP_BACK}/{archivo}"
        f"::{clase}::{test}' flowId='{flujo}']"
    )


def tc_fin(test: str, flujo: str, ms: int = 10) -> str:
    return f"##teamcity[testFinished name='{test}' duration='{ms}' flowId='{flujo}']"


def tc_falla(test: str, flujo: str, msg: str = "boom") -> str:
    return f"##teamcity[testFailed name='{test}' message='{msg}' details='x' flowId='{flujo}']"


def test_leer_teamcity_flujos_entrelazados_y_pest():
    texto = "\n".join(
        [
            "##teamcity[testCount count='3' flowId='1']",
            tc_start("tests/Feature/A/UnoTest.php", "t1", "1"),
            tc_start("tests/Unit/B/DosTest.php", "__pest_evaluable_it_x", "2", pest=True),
            tc_falla("t1", "1", "Expected |'a|' got |[b|]"),
            tc_fin("t1", "1", 1500),
            tc_fin("__pest_evaluable_it_x", "2", 500),
            tc_start("tests/Unit/B/DosTest.php", "__pest_evaluable_it_y", "2", pest=True),
            tc_falla("__pest_evaluable_it_y", "2"),
            tc_fin("__pest_evaluable_it_y", "2", 250),
            "ruido que no es teamcity",
        ]
    )
    r = bc.leer_teamcity(texto)
    assert r.terminados == 3
    assert r.fallidos == {
        "tests/Feature/A/UnoTest.php::t1",
        "tests/Unit/B/DosTest.php::__pest_evaluable_it_y",
    }
    assert r.mensajes["tests/Feature/A/UnoTest.php::t1"] == "Expected 'a' got [b]"
    assert r.segundos_por_archivo == pytest.approx({"tests/Feature/A/UnoTest.php": 1.5, "tests/Unit/B/DosTest.php": 0.75})


def test_leer_teamcity_falla_en_hook_sin_test_propio_va_al_archivo_del_flujo():
    texto = "\n".join([tc_start("tests/Feature/A/UnoTest.php", "t1", "7"), tc_fin("t1", "7"), tc_falla("beforeAll", "7")])
    assert bc.leer_teamcity(texto).fallidos == {"tests/Feature/A/UnoTest.php::beforeAll"}


def test_leer_lista_ignora_comentarios_y_vacias():
    assert bc.leer_lista("# cabecera\n\n a::b \nc::d\n#x") == {"a::b", "c::d"}
    assert bc.leer_lista(None) == set()


def test_funciones_globales_detecta_repetidas_y_respeta_namespace_y_condicionales():
    fuentes = {
        "tests/Feature/A.php": "<?php\nfunction scToken(): string {}\nfunction solo() {}\n",
        "tests/Feature/B.php": "<?php\nfunction scToken() {}\n",
        "tests/Feature/C.php": "<?php\nif (! function_exists('scToken')) {\n    function scToken() {}\n}\n",
        "tests/Feature/D.php": "<?php\nnamespace Tests\\Feature\\D;\nfunction scToken() {}\n",
        "tests/Feature/E.php": "<?php\nnamespace Tests\\Feature\\D;\nfunction SCTOKEN() {}\n",
    }
    assert bc.funciones_globales(fuentes) == {
        "sctoken": ["tests/Feature/A.php", "tests/Feature/B.php"],
        "tests\\feature\\d\\sctoken": ["tests/Feature/D.php", "tests/Feature/E.php"],
    }


def test_repartir_equilibra_es_determinista_y_no_repite():
    pesos = {f"tests/F{i}Test.php": float((i * 37) % 11 + 1) for i in range(40)}
    a = bc.repartir(pesos, 4)
    assert a == bc.repartir(dict(reversed(list(pesos.items()))), 4)
    todos = [x for s in a for x in s]
    assert sorted(todos) == sorted(pesos) and len(todos) == len(set(todos))
    cargas = [sum(pesos[x] for x in s) for s in a]
    assert max(cargas) - min(cargas) <= max(pesos.values())
    # paratest da los archivos en el orden del XML: los pesados primero para no dejar cola
    for s in a:
        assert [pesos[x] for x in s] == sorted((pesos[x] for x in s), reverse=True)


def test_repartir_separa_los_que_declaran_la_misma_funcion():
    pesos = {"tests/A.php": 100.0, "tests/B.php": 1.0, "tests/C.php": 1.0, "tests/D.php": 1.0}
    conflictos = {"f": ["tests/A.php", "tests/B.php"]}
    shards = bc.repartir(pesos, 2, conflictos)
    juntos = [s for s in shards if "tests/A.php" in s and "tests/B.php" in s]
    assert not juntos
    # sin conflicto, B iría con A? No: el reparto por peso ya los separa; forzamos con 1 solo liviano
    assert bc.separar_por_conflictos(["tests/A.php", "tests/B.php", "tests/C.php"], conflictos) in (
        [["tests/A.php", "tests/C.php"], ["tests/B.php"]],
        [["tests/A.php"], ["tests/B.php", "tests/C.php"]],
    )
    assert bc.separar_por_conflictos(["tests/C.php", "tests/D.php"], conflictos) == [["tests/C.php", "tests/D.php"]]
    # con pesos, el grupo va del más pesado al más liviano
    assert bc.separar_por_conflictos(
        ["tests/C.php", "tests/D.php", "tests/E.php"], conflictos, {"tests/D.php": 9.0, "tests/E.php": 3.0}
    ) == [["tests/D.php", "tests/E.php", "tests/C.php"]]


def test_pesos_usa_medidos_escala_por_tamano_y_piso():
    archivos = [f"tests/F{i}Test.php" for i in range(25)] + ["tests/NuevoTest.php", "tests/MinTest.php"]
    tiempos = {f"tests/F{i}Test.php": 2.0 for i in range(25)}
    tiempos["tests/MinTest.php"] = 0.0
    tamanos = {a: 1000 for a in archivos}
    tamanos["tests/NuevoTest.php"] = 5000
    p = bc.pesos_archivos(archivos, tiempos, tamanos)
    assert p["tests/F0Test.php"] == 2.0
    assert p["tests/MinTest.php"] == 0.2
    assert p["tests/NuevoTest.php"] == pytest.approx(5000 * (50 / 26000), rel=0.01)


def test_phpunit_shard_cambia_solo_testsuites_y_default():
    xml = bc.phpunit_shard(PHPUNIT, ["tests/Feature/A&BTest.php", "tests/Unit/CTest.php"], "bateria-1")
    assert 'defaultTestSuite="bateria-1"' in xml and "Unit,Feature" not in xml
    assert "<file>tests/Feature/A&amp;BTest.php</file>" in xml
    assert "<directory>tests/Unit</directory>" not in xml
    assert '<env name="APP_ENV" value="testing"/>' in xml and "migraciones" in xml
    # una línea por archivo: maquina.sh los quita con grep
    assert len([l for l in xml.splitlines() if "<file>" in l]) == 2
    sin_default = PHPUNIT.replace('         defaultTestSuite="Unit,Feature"\n', "")
    assert 'defaultTestSuite="x"' in bc.phpunit_shard(sin_default, ["tests/A.php"], "x")
    with pytest.raises(bc.ErrorBateria):
        bc.phpunit_shard("<phpunit></phpunit>", ["a"], "x")


def test_leer_etapas():
    tsv = "codigo\tini\t100.0\t\ncodigo\tfin\t105.5\t0\ntests\tini\t106\t\ntests\tfin\t196\t0\nfin-todo\tfin\t197\t\n"
    e = bat.leer_etapas(tsv)
    assert e["codigo"]["seg"] == pytest.approx(5.5) and e["tests"]["seg"] == 90 and e["codigo"]["rc"] == "0"


def test_primer_json_tolera_avisos():
    assert bc.primer_json('[{"a": 1}]\ninstabox 0.8 is outdated') == [{"a": 1}]
    with pytest.raises(ValueError):
        bc.primer_json("")


def test_cargar_env_instabox_evalua_y_solo_toma_instabox(tmp_path, monkeypatch):
    env = tmp_path / "env"
    env.write_text('export INSTABOX_API_KEY=$(echo ibk_prueba)\nexport OTRA=nada\nexport PATH="/x:$PATH"\n')
    monkeypatch.delenv("OTRA", raising=False)
    e = bc.cargar_env_instabox(env)
    assert e["INSTABOX_API_KEY"] == "ibk_prueba"
    assert "OTRA" not in e
    assert e["PATH"].split(":")[0].endswith(".npm-global/bin")


class SnapsFalsos:
    def __init__(self, snaps):
        self._s = snaps

    def snapshots(self):
        return self._s


def test_elegir_snapshot_prefiere_el_bat_mas_nuevo_con_commit_local():
    c1, c2, c3 = "1" * 40, "2" * 40, "3" * 40
    ib = SnapsFalsos(
        [
            {"name": "bat-accounts-261126", "status": "ready", "createdAt": "2026-11-26T06:00:00Z", "description": f"x main={c1}"},
            {"name": "bat-accounts-261127", "status": "ready", "createdAt": "2026-11-27T06:00:00Z", "description": f"main={c2}"},
            {"name": "bat-accounts-261128", "status": "pending", "createdAt": "2026-11-28T06:00:00Z", "description": f"main={c3}"},
            {"name": "bat-conversations-261129", "status": "ready", "createdAt": "2026-11-29T06:00:00Z", "description": f"main={c3}"},
            {"name": "bat-accounts-otro", "status": "ready", "createdAt": "2026-11-30T06:00:00Z", "description": f"main={c3}"},
        ]
    )
    assert bc.elegir_snapshot(ib, "accounts", lambda c: True) == ("bat-accounts-261127", c2, "refrescado")
    assert bc.elegir_snapshot(ib, "accounts", lambda c: c == c1) == ("bat-accounts-261126", c1, "refrescado")
    assert bc.elegir_snapshot(ib, "accounts", lambda c: False) == (
        bc.APPS["accounts"]["snapshot_base"], bc.APPS["accounts"]["commit_base"], "base")


class CupoFalso:
    def __init__(self, vivas_por_llamada):
        self.v = list(vivas_por_llamada)

    def maquinas(self, meta=None):
        assert meta == {"uso": "bateria"}
        n = self.v.pop(0) if len(self.v) > 1 else self.v[0]
        return [{"name": f"bat-x-{i}", "state": "running"} for i in range(n)] + [{"name": "borrada", "state": "deleted"}]


def test_reservar_cupo_espera_y_luego_falla(tmp_path):
    esperas = []
    bc.reservar_cupo(CupoFalso([4, 0]), 5, 60, aviso=lambda m: None, dormir=esperas.append)
    assert esperas == [15]
    with pytest.raises(bc.SinCupo):
        bc.reservar_cupo(CupoFalso([3]), 3, 0, aviso=lambda m: None, dormir=lambda s: None)
    with pytest.raises(bc.SinCupo):
        bc.reservar_cupo(CupoFalso([0]), bc.MAX_MAQUINAS + 1, 0)


def test_guardar_tiempos_mezcla(tmp_path, monkeypatch):
    monkeypatch.setattr(bc, "ESTADO", tmp_path)
    bc.guardar_tiempos("accounts", {"tests/A.php": 1.234, "tests/?": 9})
    bc.guardar_tiempos("accounts", {"tests/B.php": 2})
    assert bc.cargar_tiempos("accounts", {"tests/C.php": 3}) == {"tests/A.php": 1.23, "tests/B.php": 2.0, "tests/C.php": 3.0}


# ---------------------------------------------------------------------------------------------
# maquina.sh (las funciones de bash que deciden qué archivo excluir)


def _funcion_bash(nombre_funciones: list[str]) -> str:
    texto = (AQUI / "maquina.sh").read_text()
    partes = []
    for n in nombre_funciones:
        m = re.search(rf"^{n}\(\) \{{.*?^\}}", texto, re.S | re.M)
        assert m, n
        partes.append(m.group(0))
    return "\n".join(partes)


def test_maquina_sh_archivos_caidos_redeclaracion_y_respaldo_teamcity(tmp_path):
    back = "/data/home/Funnelchat/apps/accounts/back"
    xml = tmp_path / "x.xml"
    xml.write_text("<file>tests/Feature/A/ATest.php</file>\n<file>tests/Feature/B/BTest.php</file>\n<file>tests/Unit/CTest.php</file>\n")
    log = tmp_path / "log"
    log.write_text(
        f"PHP Fatal error:  Cannot redeclare function scToken() (previously declared in {back}/tests/Feature/A/ATest.php:30)"
        f" in {back}/tests/Feature/B/BTest.php on line 12\n"
    )
    tc = tmp_path / "tc"
    tc.write_text("")
    script = (
        f'BACKDIR={back}\n'
        + _funcion_bash(["archivos_xml", "sin_terminar", "archivos_caidos", "en_el_xml"])
        + f'\narchivos_caidos "{log}" "{xml}" "{tc}"\n'
    )
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert out.stdout.split() == ["tests/Feature/B/BTest.php"], out.stderr
    # paratest: "In CTest.php line 5:"
    log.write_text("Error Output:\n  In CTest.php line 5:\n  Declaration must be compatible\n")
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert out.stdout.split() == ["tests/Unit/CTest.php"]
    # sin nombre de archivo de test: el único test sin terminar del log TeamCity
    log.write_text("PHP Fatal error:  Allowed memory size exhausted in /data/x/vendor/y.php on line 3\nError Output:\n")
    tc.write_text(
        tc_start("tests/Feature/A/ATest.php", "a", "1").replace("/data/home/Funnelchat/" + APP_BACK, back)
        + "\n" + tc_fin("a", "1") + "\n"
        + tc_start("tests/Unit/CTest.php", "c", "2").replace("/data/home/Funnelchat/" + APP_BACK, back) + "\n"
    )
    out = subprocess.run(["bash", "-c", script], capture_output=True, text=True)
    assert out.stdout.split() == ["tests/Unit/CTest.php"]
    # log sin fatal: nada
    log.write_text("Tests: 3 passed\n")
    assert subprocess.run(["bash", "-c", script], capture_output=True, text=True).stdout == ""


# ---------------------------------------------------------------------------------------------
# De punta a punta con Instabox falso y un repo de juguete


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


ARCHIVOS = [f"tests/Feature/M{i}/Cosa{i}Test.php" for i in range(7)] + ["tests/Unit/PuroTest.php"]


@pytest.fixture
def repo(tmp_path, monkeypatch):
    r = tmp_path / "mono"
    back = r / APP_BACK
    (back / "tests" / "ci").mkdir(parents=True)
    _git(tmp_path, "init", "-q", "-b", "main", str(r))
    _git(r, "config", "user.email", "t@t")
    _git(r, "config", "user.name", "t")
    (back / "phpunit.xml").write_text(PHPUNIT)
    (back / "composer.lock").write_text("{}\n")
    for a in ARCHIVOS:
        (back / a).parent.mkdir(parents=True, exist_ok=True)
        (back / a).write_text("<?php\nit('ok', fn () => true);\n")
    (back / "tests/Feature/M0/Cosa0Test.php").write_text("<?php\nfunction scToken() {}\n")
    (back / "tests/Feature/M1/Cosa1Test.php").write_text("<?php\nfunction scToken() {}\n")
    (back / "tests/ci/known-failures.txt").write_text("# conocidos\ntests/Feature/M2/Cosa2Test.php::conocido\n")
    _git(r, "add", "-A")
    _git(r, "commit", "-qm", "base del snapshot")
    base = _git(r, "rev-parse", "HEAD")
    (back / "tests/Feature/M3/Cosa3Test.php").write_text("<?php\n// main avanzó\n")
    _git(r, "commit", "-qam", "main")
    main = _git(r, "rev-parse", "HEAD")
    _git(r, "update-ref", "refs/remotes/origin/main", main)
    _git(r, "checkout", "-qb", "hermes/accounts-1")
    (back / "tests/Feature/M4/Cosa4Test.php").write_text("<?php\n// la rama\n")
    _git(r, "commit", "-qam", "rama")
    monkeypatch.setattr(bc, "ESTADO", tmp_path / "estado")
    monkeypatch.setitem(bc.APPS["accounts"], "commit_base", base)
    return {"repo": r, "base": base, "main": main, "head": _git(r, "rev-parse", "HEAD"), "tmp": tmp_path}


class InstaboxFalso:
    """Simula la CLI y lo que maquina.sh deja en ~/bateria, según qué tests deben fallar dónde.

    rojos: {clave: {"head", "head2", "main"}}: en qué corrida falla cada test
      head  = la corrida del shard; head2 = al repetirlo en HEAD; main = en el merge-base.
    """

    def __init__(self, raiz: Path, rojos=None, snaps=None, falla_crear=(), falla_fondo=(), interrumpir_en=None, vivas=0):
        self.raiz = raiz
        self.rojos = rojos or {}
        self.snaps = snaps or []
        self.falla_crear = set(falla_crear)
        self.falla_fondo = set(falla_fondo)
        self.interrumpir_en = interrumpir_en
        self.vivas = vivas
        self.creadas: dict[str, dict] = {}
        self.borradas: list[str] = []
        self.llamadas: list[tuple] = []
        self.pushes: list[tuple[str, str]] = []
        self.creadas_en_simultaneo = 0

    def _dir(self, nombre: str, remoto: str) -> Path:
        return self.raiz / nombre / remoto.lstrip("/")

    def snapshots(self):
        return self.snaps

    def maquinas(self, meta=None):
        vivas = [{"name": f"ajena-{i}", "state": "running"} for i in range(self.vivas)]
        return vivas + [{"name": n, "state": "running", "metadata": d["meta"]} for n, d in self.creadas.items() if n not in self.borradas]

    def crear(self, nombre, snapshot, vcpus, mem, borrar_en, meta):
        self.llamadas.append(("crear", nombre))
        if nombre in self.falla_crear:
            raise bc.ErrorBateria(f"no_capacity {nombre}")
        assert re.fullmatch(r"bat-accounts-[0-9a-f]{6}-\d", nombre), nombre
        self.creadas[nombre] = {"snapshot": snapshot, "meta": dict(meta), "borrar_en": borrar_en, "vcpus": vcpus}
        vivas = len([n for n in self.creadas if n not in self.borradas])
        self.creadas_en_simultaneo = max(self.creadas_en_simultaneo, vivas)
        return {"name": nombre, "state": "running"}

    def borrar(self, nombre):
        self.llamadas.append(("borrar", nombre))
        if nombre not in self.creadas:
            raise bc.ErrorBateria("not_found")
        self.borradas.append(nombre)

    def push(self, nombre, local, remoto):
        self.pushes.append((nombre, Path(local).name))
        destino = self._dir(nombre, remoto)
        if Path(local).is_dir():
            shutil.copytree(local, destino, dirs_exist_ok=True)
        else:
            destino.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(local, destino)

    def pull(self, nombre, remoto, local):
        shutil.copy(self._dir(nombre, remoto), local)

    def exec(self, nombre, comando, timeout=60, check=True):
        if self.interrumpir_en and self.interrumpir_en in comando:
            # Como un Ctrl-C o un SIGTERM: llega al hilo principal mientras los hilos sondean.
            import _thread

            self.interrumpir_en = None
            _thread.interrupt_main()
            return subprocess.CompletedProcess([], 0, "", "")
        b = self._dir(nombre, bat.REMOTO)
        m = re.search(r"fin-(\S+)", comando)
        salida = (b / "etapas.tsv").read_text() if (b / "etapas.tsv").is_file() else ""
        if m and (b / f"fin-{m.group(1)}").exists():
            salida += "__FIN__\n"
        return subprocess.CompletedProcess([], 0, salida, "")

    def exec_fondo(self, nombre, comando):
        self.llamadas.append(("fondo", nombre, comando))
        if nombre in self.falla_fondo:
            raise bc.ErrorBateria("exec falló")
        b = self._dir(nombre, bat.REMOTO)
        partes = comando.split()[2:]
        modo = partes[0]
        if modo == "todo":
            xml, suf, kind, nombre_modo = "shard.xml", "shard", "head", "todo"
        elif modo == "tests":
            xml, suf, kind, nombre_modo = partes[1], partes[2], "head2", f"tests-{partes[2]}"
        elif modo == "otro":
            xml, suf, kind, nombre_modo = partes[2], partes[3], "main", f"otro-{partes[3]}"
        else:
            raise AssertionError(comando)
        archivos = re.findall(r"<file>(.*?)</file>", (b / xml).read_text())
        conf = (b / "conf.env").read_text()
        assert "APP=accounts" in conf and "SHA=" in conf
        lineas = []
        for k, a in enumerate(archivos):
            fl = str(k + 1)
            for t in ["ok"] + sorted(c.split("::")[1] for c in self.rojos if c.startswith(a + "::")):
                lineas.append(tc_start(a, t, fl))
                if t != "ok" and kind in self.rojos[f"{a}::{t}"]:
                    lineas.append(tc_falla(t, fl))
                lineas.append(tc_fin(t, fl, 100))
        (b / f"teamcity-{suf}.txt").write_text("\n".join(lineas) + "\n")
        (b / f"rc-{suf}").write_text("1\n")
        ahora = time.time()
        with open(b / "etapas.tsv", "a") as f:
            for e, d in (("codigo", 2), ("servicios", 1), ("dependencias", 3), ("bases", 0), ("tests", 60)):
                if modo == "todo" or e == "tests":
                    f.write(f"{e}\tini\t{ahora}\t\n{e}\tfin\t{ahora + d}\t0\n")
        with tarfile.open(b / f"salida-{nombre_modo}.tgz", "w:gz") as t:
            for n in ("etapas.tsv", f"teamcity-{suf}.txt", f"rc-{suf}"):
                t.add(b / n, arcname=n)
        (b / f"fin-{nombre_modo}").touch()
        return "job1"


def _correr(repo, ib, *extra):
    argv = ["accounts", str(repo["repo"]), "--shards", "3", "--sondeo", "0", *extra]
    return bat.main(argv, ib=ib, dormir=lambda s: None)


def _resultado(repo) -> dict:
    corridas = sorted((repo["tmp"] / "estado" / "corridas").iterdir())
    return json.loads((corridas[-1] / "resultado.json").read_text())


def test_e2e_verde_crea_tres_maquinas_las_borra_y_lleva_el_bundle(repo, tmp_path, capsys):
    ib = InstaboxFalso(tmp_path / "maq")
    assert _correr(repo, ib) == 0
    assert len(ib.creadas) == 3 and sorted(ib.borradas) == sorted(ib.creadas)
    for d in ib.creadas.values():
        assert d["meta"]["uso"] == "bateria" and d["meta"]["app"] == "accounts"
        assert d["snapshot"] == bc.APPS["accounts"]["snapshot_base"] and d["borrar_en"] == "45m"
    # bundle en cada máquina y con lo que falta desde la base del snapshot
    assert sum(1 for _, n in ib.pushes if n == "codigo.bundle") == 3
    nombre = next(iter(ib.creadas))
    bundle = ib.raiz / nombre / "data/home/bateria/codigo.bundle"
    cabeza = subprocess.run(["git", "bundle", "list-heads", str(bundle)], capture_output=True, text=True).stdout
    assert repo["head"] in cabeza
    # los dos archivos que declaran scToken quedan en shards distintos
    xmls = [(ib.raiz / n / "data/home/bateria/shard.xml").read_text() for n in ib.creadas]
    assert not any("M0/Cosa0Test" in x and "M1/Cosa1Test" in x for x in xmls)
    assert sum(x.count("<file>") for x in xmls) == len(ARCHIVOS)
    res = _resultado(repo)
    assert res["exit"] == 0 and res["tests"]["terminados"] == len(ARCHIVOS) and res["tests"]["nuevos"] == []
    assert res["tiempos"]["tests"] == 60 and res["tiempos"]["dependencias"] == 3
    assert (repo["tmp"] / "estado" / "tiempos" / "accounts.json").is_file()
    assert "Salida: 0" in capsys.readouterr().out
    # la corrida queda liviana: sin bundle ni .tgz, con los logs extraídos
    d = sorted((repo["tmp"] / "estado" / "corridas").iterdir())[-1]
    assert not (d / "codigo.bundle").exists() and not list(d.glob("*.tgz")) and (d / "m1-todo").is_dir()


def test_podar_borra_solo_carpetas_de_corridas_viejas(tmp_path):
    import os

    vieja, nueva, otra = tmp_path / "20261101-101010-accounts-abc123", tmp_path / "20261127-101010-accounts-def456", tmp_path / "notas"
    for d in (vieja, nueva, otra):
        (d / "x").mkdir(parents=True)
    hace_10_dias = time.time() - 10 * 86400
    for d in (vieja, otra):
        os.utime(d, (hace_10_dias, hace_10_dias))
    assert bc.podar(tmp_path, 7) == [vieja.name]
    assert not vieja.exists() and nueva.exists() and otra.exists()


def test_e2e_clasifica_conocidos_main_intermitentes_y_nuevos(repo, tmp_path):
    rojos = {
        "tests/Feature/M2/Cosa2Test.php::conocido": {"head", "head2", "main"},
        "tests/Feature/M5/Cosa5Test.php::de_main": {"head", "head2", "main"},
        "tests/Feature/M6/Cosa6Test.php::flojo": {"head"},
        "tests/Feature/M4/Cosa4Test.php::roto_por_la_rama": {"head", "head2"},
    }
    ib = InstaboxFalso(tmp_path / "maq", rojos=rojos)
    assert _correr(repo, ib) == 1
    t = _resultado(repo)["tests"]
    assert t["conocidos"] == ["tests/Feature/M2/Cosa2Test.php::conocido"]
    assert t["fallan_en_main"] == ["tests/Feature/M5/Cosa5Test.php::de_main"]
    assert t["intermitentes"] == ["tests/Feature/M6/Cosa6Test.php::flojo"]
    assert t["nuevos"] == ["tests/Feature/M4/Cosa4Test.php::roto_por_la_rama"]
    # repitió en HEAD (tests) y en el merge-base (otro <sha de main>)
    fondos = [c[2] for c in ib.llamadas if c[0] == "fondo"]
    assert any(" tests reintento" in c for c in fondos)
    assert any(f" otro {repo['main']} " in c for c in fondos)
    assert sorted(ib.borradas) == sorted(ib.creadas)
    # la tercera se borró apenas terminó su shard, antes de repetir; las dos que repitieron, al final
    pos = {c: i for i, c in enumerate(ib.llamadas)}
    primera_repeticion = min(i for i, c in enumerate(ib.llamadas) if c[0] == "fondo" and " todo" not in c[2])
    repetidoras = {c[1] for c in ib.llamadas if c[0] == "fondo" and " todo" not in c[2]}
    tercera = set(ib.creadas) - repetidoras
    assert len(tercera) == 1 and pos[("borrar", tercera.pop())] < primera_repeticion
    assert all(pos[("borrar", n)] > primera_repeticion for n in repetidoras)


def test_e2e_sin_rojos_nuevos_sale_cero_y_la_linea_base_del_snapshot_cuenta(repo, tmp_path):
    rojos = {"tests/Feature/M5/Cosa5Test.php::de_main": {"head", "head2", "main"}}
    snap = "bat-accounts-261127"
    ib = InstaboxFalso(
        tmp_path / "maq", rojos=rojos,
        snaps=[{"name": snap, "status": "ready", "createdAt": "2026-11-27", "description": f"main={repo['main']}"}],
    )
    lb = bc.ruta_linea_base(snap)
    lb.parent.mkdir(parents=True)
    lb.write_text("tests/Feature/M5/Cosa5Test.php::de_main\n")
    assert _correr(repo, ib) == 0
    assert {d["snapshot"] for d in ib.creadas.values()} == {snap}
    t = _resultado(repo)["tests"]
    assert t["conocidos"] == ["tests/Feature/M5/Cosa5Test.php::de_main"]
    assert not any(c[0] == "fondo" and " tests " in c[2] for c in ib.llamadas)  # no hizo falta repetir


def test_e2e_rama_igual_a_main_los_rojos_repetidos_son_de_main(repo, tmp_path):
    _git(repo["repo"], "checkout", "-q", "--detach", repo["main"])
    rojos = {"tests/Feature/M5/Cosa5Test.php::x": {"head", "head2"}}
    ib = InstaboxFalso(tmp_path / "maq", rojos=rojos)
    assert _correr(repo, ib) == 0
    t = _resultado(repo)["tests"]
    assert t["fallan_en_main"] == ["tests/Feature/M5/Cosa5Test.php::x"] and t["nuevos"] == []
    assert not any(c[0] == "fondo" and " otro " in c[2] for c in ib.llamadas)


def test_e2e_head_en_la_historia_del_snapshot_no_lleva_bundle(repo, tmp_path, monkeypatch):
    monkeypatch.setitem(bc.APPS["accounts"], "commit_base", repo["head"])
    ib = InstaboxFalso(tmp_path / "maq")
    assert _correr(repo, ib, "--sin-verificar") == 0
    assert not any(n == "codigo.bundle" for _, n in ib.pushes)


def test_e2e_una_maquina_que_falla_da_dos_y_igual_borra_todo(repo, tmp_path):
    ib = InstaboxFalso(tmp_path / "maq")
    ib.falla_fondo = {f"bat-accounts-{'abcdef'}-2"}
    assert _correr(repo, ib, "--id", "abcdef") == 2
    assert sorted(ib.borradas) == sorted(ib.creadas) and len(ib.creadas) == 3
    assert _resultado(repo)["maquinas"][1]["error"]


def test_e2e_si_no_puede_crear_borra_las_que_alcanzo_a_crear(repo, tmp_path):
    ib = InstaboxFalso(tmp_path / "maq", falla_crear={"bat-accounts-abcdef-3"})
    assert _correr(repo, ib, "--id", "abcdef") == 3
    assert sorted(ib.borradas) == ["bat-accounts-abcdef-1", "bat-accounts-abcdef-2"]
    # también intentó borrar la que no se creó (por si quedó a medias)
    assert ("borrar", "bat-accounts-abcdef-3") in ib.llamadas


def test_e2e_cortada_a_mitad_borra_las_maquinas(repo, tmp_path):
    ib = InstaboxFalso(tmp_path / "maq", interrumpir_en="fin-todo")
    assert _correr(repo, ib) == 130
    assert sorted(ib.borradas) == sorted(ib.creadas) and len(ib.creadas) == 3


def test_e2e_sin_cupo_sale_75_sin_crear(repo, tmp_path):
    ib = InstaboxFalso(tmp_path / "maq", vivas=bc.MAX_MAQUINAS - 1)
    assert _correr(repo, ib, "--espera-cupo-min", "0") == 75
    assert ib.creadas == {}


def test_e2e_seco_no_crea_nada(repo, tmp_path, capsys):
    ib = InstaboxFalso(tmp_path / "maq")
    assert _correr(repo, ib, "--seco") == 0
    assert ib.llamadas == []
    out = capsys.readouterr().out
    assert "shard 3:" in out and "sctoken" in out


def test_e2e_con_cambios_lleva_parche_y_archivos_nuevos(repo, tmp_path):
    back = repo["repo"] / APP_BACK
    (back / "tests/Unit/PuroTest.php").write_text("<?php\n// cambio sin commit\n")
    (back / "tests/Unit/NuevoTest.php").write_text("<?php\nit('x', fn () => 1);\n")
    ib = InstaboxFalso(tmp_path / "maq")
    assert _correr(repo, ib, "--con-cambios", "--sin-verificar") == 0
    nombre = next(iter(ib.creadas))
    b = ib.raiz / nombre / "data/home/bateria"
    assert "cambio sin commit" in (b / "cambios.patch").read_text()
    with tarfile.open(b / "nuevos.tgz") as t:
        assert t.getnames() == [f"{APP_BACK}/tests/Unit/NuevoTest.php"]
    xmls = "".join((ib.raiz / n / "data/home/bateria/shard.xml").read_text() for n in ib.creadas)
    assert "tests/Unit/NuevoTest.php" in xmls
    # el worktree quedó como estaba
    assert "cambio sin commit" in (back / "tests/Unit/PuroTest.php").read_text()
    assert _git(repo["repo"], "status", "--porcelain")


# ---------------------------------------------------------------------------------------------
# refrescar-snapshots-instabox.py


def test_refresco_nombres_y_limpieza_solo_de_bat_viejos():
    import datetime as dt

    ahora = dt.datetime(2025, 11, 27, 8, 0, tzinfo=dt.timezone.utc).timestamp()
    snaps = [
        {"name": "bat-accounts-251120", "status": "ready", "createdAt": "2025-11-20T06:00:00Z"},
        {"name": "bat-accounts-251124", "status": "ready", "createdAt": "2025-11-24T06:00:00Z"},
        {"name": "bat-accounts-251126", "status": "ready", "createdAt": "2025-11-26T06:00:00Z"},
        {"name": "bat-conversations-251101", "status": "ready", "createdAt": "2025-11-01T06:00:00Z"},
        {"name": "acc-agentes-18nov-b", "status": "ready", "createdAt": "2025-11-18T06:00:00Z"},
        {"name": "bat-accounts-raro", "status": "ready", "createdAt": "2025-11-01T06:00:00Z"},
    ]
    viejos = ref.snapshots_a_borrar(snaps, "accounts", dias=2, ahora=ahora, conservar={"bat-accounts-251126"})
    assert viejos == ["bat-accounts-251120", "bat-accounts-251124"]
    assert ref.nombre_snapshot("accounts", snaps + [{"name": "bat-accounts-251127"}], ahora) == "bat-accounts-251127-b"
    assert ref.nombre_snapshot("accounts", snaps, ahora) == "bat-accounts-251127"


def test_e2e_excluye_de_entrada_lo_que_tumba_el_proceso_en_main(repo, tmp_path):
    snap = "bat-accounts-261127"
    ib = InstaboxFalso(
        tmp_path / "maq",
        snaps=[{"name": snap, "status": "ready", "createdAt": "2026-11-27", "description": f"main={repo['main']}"}],
    )
    lb = bc.ruta_linea_base(snap)
    lb.parent.mkdir(parents=True)
    # M6 no cambió desde el main del snapshot; M4 sí (lo toca la rama): ese se corre igual.
    lb.write_text("tests/Feature/M6/Cosa6Test.php::(tumba el proceso)\ntests/Feature/M4/Cosa4Test.php::(tumba el proceso)\n")
    assert _correr(repo, ib) == 0
    xmls = "".join((ib.raiz / n / "data/home/bateria/shard.xml").read_text() for n in ib.creadas)
    assert "M6/Cosa6Test.php" not in xmls and "M4/Cosa4Test.php" in xmls
    assert "tests/Feature/M6/Cosa6Test.php::(tumba el proceso)" in _resultado(repo)["tests"]["conocidos"]
