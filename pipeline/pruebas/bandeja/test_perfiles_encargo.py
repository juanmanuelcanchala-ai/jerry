"""23-nov (planes de perfiles y de reparto de Jerry 2.0, carril «encargos», etapa 1): el agente de Kiro por papel
(kiro-delegate --perfil), el AGENTS.md del monorepo en la carpeta del encargo, los topes de la unidad (encargos.slice,
MemoryHigh/MemoryMax), el proyecto de Docker del encargo y su limpieza, y la prioridad por clases (decisión 3 de Juan:
--prioridad solo para Juan en directo, el modo operador, soporte con criticidad alta y quien tiene "sin_topes").
Sin red ni Docker: systemd-run, docker y kiro-cli falsos.
    ~/pipeline/pruebas/correr.sh [encargo.py] -- -q test_perfiles_encargo.py
(26-nov: sin las pruebas de kiro-delegate --perfil, que nunca se instaló; ver el final.)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, leer, ANA, JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w, J_ANA, J_JUAN  # noqa: F401 (w es un fixture)
from test_revision_encargos import en  # noqa: F401 (en es un fixture)

AQUI = Path(__file__).parent
GRUPO = "120363000000000001@g.us"


def _ns(**kw):
    base = dict(titulo="Informe", texto="Pedido de Ana (po) por WhatsApp.", archivo=None, para=f"wa:{J_ANA}", cita="WA0001",
                quien="Ana", prioridad=True, de_juan=False, clave=None)
    return argparse.Namespace(**{**base, **kw})


def _nuevo(en, capsys, **kw):
    en.nuevo(_ns(**kw))
    eid = capsys.readouterr().out.strip().splitlines()[-1]
    return eid, en.leer(en.BASE / eid)


def _marcar_sin_topes(e_, uid=ANA):
    pe = leer(e_, "personas")
    pe[uid]["sin_topes"] = True
    (e_.st / "personas.json").write_text(json.dumps(pe))


# ---------------------------------------------------------------- topes de la unidad y proyecto de Docker

def test_la_unidad_lleva_slice_topes_de_memoria_y_proyecto_de_docker(en, capsys):
    eid, _ = _nuevo(en, capsys)
    [cmd] = en.lanzados
    p = en.proyecto_compose(eid)
    assert cmd[:2] == ["systemd-run", "--user"] and f"--unit=jerry-encargo-{eid}" in cmd
    corte = cmd.index("python3")   # las opciones de systemd-run van antes del comando
    opciones = cmd[:corte]
    assert "--slice=app-encargos.slice" in opciones
    assert ["-p", "OOMPolicy=continue"] == opciones[opciones.index("OOMPolicy=continue") - 1:opciones.index("OOMPolicy=continue") + 1]
    assert ["-p", "MemoryHigh=5G"] == opciones[opciones.index("MemoryHigh=5G") - 1:opciones.index("MemoryHigh=5G") + 1]
    assert ["-p", "MemoryMax=7G"] == opciones[opciones.index("MemoryMax=7G") - 1:opciones.index("MemoryMax=7G") + 1]
    assert f"--setenv=JERRY_COMPOSE_PROYECTO={p}" in opciones
    assert not any(x.startswith("--setenv=COMPOSE_PROJECT_NAME") for x in cmd), "fcdev confía en el name: de sus compose"
    assert cmd[corte:] == ["python3", str(Path(en.__file__).resolve()), "correr", eid]


def test_topes_apagados_y_compose_env_prendido(en, capsys):
    (en.STATE / "encargos-topes-off").write_text("")
    (en.STATE / "encargos-compose-env").write_text("")
    eid, _ = _nuevo(en, capsys)
    [cmd] = en.lanzados
    assert not any("MemoryMax" in x or "MemoryHigh" in x or x.startswith("--slice") for x in cmd)
    assert f"--setenv=COMPOSE_PROJECT_NAME={en.proyecto_compose(eid)}" in cmd


def test_proyecto_de_docker_unico_y_valido_para_compose(en):
    a, b = en.proyecto_compose("1123-171718-informe"), en.proyecto_compose("1123-171718-otro-titulo")
    assert a != b and a == en.proyecto_compose("1123-171718-informe")
    assert a != en.proyecto_compose("1123-171718-informe-b")
    for p in (a, b):
        assert re.fullmatch(r"enc1123171718[0-9a-f]{4}", p)


# ---------------------------------------------------------------- limpieza de Docker al terminar

class DockerFalso:
    """docker ps / volume ls / compose down / rm / volume rm, con un estado que cambia."""

    def __init__(self, contenedores, volumenes, compose_baja=True, rc_ps=0):
        self.cont, self.vols, self.llamadas, self.compose_baja, self.rc_ps = dict(contenedores), list(volumenes), [], compose_baja, rc_ps

    def __call__(self, args, timeout=120):
        self.llamadas.append(list(args))
        if args[:2] == ["ps", "-a"]:
            out = "".join(f"{n}\t{p}\n" for n, p in self.cont.items())
            return subprocess.CompletedProcess(args, self.rc_ps, out, "" if not self.rc_ps else "sin daemon")
        if args[:2] == ["volume", "ls"]:
            proy = args[-1].rsplit("=", 1)[1]
            return subprocess.CompletedProcess(args, 0, "".join(v + "\n" for v, pv in self.vols if pv == proy), "")
        if args[:1] == ["compose"]:
            proy = args[2]
            if self.compose_baja:
                self.cont = {n: p for n, p in self.cont.items() if p != proy}
                self.vols = [(v, pv) for v, pv in self.vols if pv != proy]
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:2] == ["rm", "-fv"]:
            for n in args[2:]:
                self.cont.pop(n, None)
            return subprocess.CompletedProcess(args, 0, "", "")
        if args[:2] == ["volume", "rm"]:
            self.vols = [(v, pv) for v, pv in self.vols if v not in args[3:]]
            return subprocess.CompletedProcess(args, 0, "", "")
        raise AssertionError(f"docker inesperado: {args}")


def _carpeta(en, eid="1123-171718-informe"):
    d = en.BASE / eid
    d.mkdir(parents=True)
    return d, eid


def test_limpieza_baja_su_proyecto_y_su_prefijo_y_nada_mas(en, monkeypatch):
    d, eid = _carpeta(en)
    p = en.proyecto_compose(eid)
    dk = DockerFalso({f"{p}-db-1": p, f"{p}_suelto": "", "fc-accounts": "fc-accounts", "fc-mysql": "fc-infra",
                      "pr660-db": "", f"x{p}-db": "", "nova-backend-1": "nova"},
                     [(f"{p}_datos", p), ("fc_mysql_data", "fc-infra"), ("raro", p)], compose_baja=False)
    monkeypatch.setattr(en, "_docker", dk)
    hecho = en.limpiar_docker(d, eid)
    assert ["compose", "-p", p, "down", "-v", "--remove-orphans"] in dk.llamadas
    rm = [x for x in dk.llamadas if x[:2] == ["rm", "-fv"]]
    assert rm == [["rm", "-fv", f"{p}-db-1", f"{p}_suelto"]]
    assert [x for x in dk.llamadas if x[:2] == ["volume", "rm"]] == [["volume", "rm", "-f", f"{p}_datos"]]
    assert set(dk.cont) == {"fc-accounts", "fc-mysql", "pr660-db", f"x{p}-db", "nova-backend-1"}
    assert ("fc_mysql_data", "fc-infra") in dk.vols and ("raro", p) in dk.vols   # un volumen con otro nombre no se toca
    assert set(hecho) == {f"{p}-db-1", f"{p}_suelto", f"{p}_datos"}
    assert f"docker: limpié lo del proyecto {p}" in (d / "encargo.log").read_text()


def test_limpieza_sin_nada_que_limpiar_no_llama_a_compose(en, monkeypatch):
    d, eid = _carpeta(en)
    dk = DockerFalso({"fc-accounts": "fc-accounts"}, [])
    monkeypatch.setattr(en, "_docker", dk)
    assert en.limpiar_docker(d, eid) == []
    assert not any(x[:1] == ["compose"] or x[:1] == ["rm"] for x in dk.llamadas)
    assert not (d / "encargo.log").exists()


def test_limpieza_apagada_y_docker_caido(en, monkeypatch):
    d, eid = _carpeta(en)
    dk = DockerFalso({f"{en.proyecto_compose(eid)}-db-1": en.proyecto_compose(eid)}, [], rc_ps=1)
    monkeypatch.setattr(en, "_docker", dk)
    (en.STATE / "encargos-docker-limpieza-off").write_text("")
    assert en.limpiar_docker(d, eid) == [] and not dk.llamadas
    (en.STATE / "encargos-docker-limpieza-off").unlink()
    assert en.limpiar_docker(d, eid) == []   # docker ps falla: no rompe el encargo, queda en el log
    assert "docker: no pude limpiar" in (d / "encargo.log").read_text()


def test_correr_limpia_aunque_falle(en, monkeypatch):
    llamadas = []
    monkeypatch.setattr(en, "limpiar_docker", lambda d, eid: llamadas.append(eid))
    monkeypatch.setattr(en, "_correr", lambda eid: (_ for _ in ()).throw(RuntimeError("roto")))
    with pytest.raises(RuntimeError):
        en.correr("1123-171718-informe")
    assert llamadas == ["1123-171718-informe"]


# ---------------------------------------------------------------- prioridad por clases (decisión 3 de Juan)

def test_prioridad_de_alguien_con_ficha_baja_a_normal_y_queda_anotada(en, capsys):
    _, st = _nuevo(en, capsys)
    assert st["prioridad"] is False and st["prioridad_pedida"] is True and "bajada a normal" in st["prioridad_motivo"]


def test_sin_pedirla_no_hay_prioridad_ni_anotacion(en, capsys):
    _, st = _nuevo(en, capsys, prioridad=False, de_juan=True)
    assert st["prioridad"] is False and "prioridad_pedida" not in st and "prioridad_motivo" not in st


def test_prioridad_de_juan_y_de_soporte_alto(en, capsys):
    _, st = _nuevo(en, capsys, de_juan=True, quien="Juan")
    assert st["prioridad"] is True and st["prioridad_motivo"] == "de_juan"
    _, st = _nuevo(en, capsys, soporte_alto=True, para=None, quien="Soporte, por el Support Bug Tracker")
    assert st["prioridad"] is True and st["prioridad_motivo"] == "soporte_alto" and st["soporte_alto"] is True


def test_soporte_alto_desde_dentro_de_un_encargo_no_vale(en, capsys, monkeypatch):
    monkeypatch.setattr(en, "dentro_de_un_encargo", lambda: True)
    _, st = _nuevo(en, capsys, soporte_alto=True)
    assert st["prioridad"] is False and "soporte_alto" not in st


def test_prioridad_del_modo_operador(en, capsys, monkeypatch):
    monkeypatch.setattr(en, "juan_jid", lambda: J_JUAN)
    _, st = _nuevo(en, capsys, de_juan=True, operador=True, para=f"wa:{J_JUAN}", quien="Juan")
    assert st["operador"] is True and st["prioridad"] is True and st["prioridad_motivo"] == "operador"


def test_prioridad_de_quien_tiene_sin_topes_por_whatsapp_y_no_de_los_demas(w, en, capsys):
    _, st = _nuevo(en, capsys)
    assert st["prioridad"] is False   # sin la marca
    _marcar_sin_topes(w.e)
    _, st = _nuevo(en, capsys)
    assert st["prioridad"] is True and st["prioridad_motivo"] == "sin_topes"
    _, st = _nuevo(en, capsys, para="wa:573007770000@s.whatsapp.net", quien="Ana")   # otro número que dice ser Ana
    assert st["prioridad"] is False


def test_sin_topes_por_discord_y_en_un_grupo_por_quien_escribio(w, en):
    _marcar_sin_topes(w.e)
    assert en.pide_sin_topes({"para": f"dc:{ANA}:123"}) is True
    assert en.pide_sin_topes({"para": f"wa:{GRUPO}", "cita_de": J_ANA}) is True
    assert en.pide_sin_topes({"para": f"wa:{GRUPO}", "cita_de": "573007770000@s.whatsapp.net"}) is False
    assert en.pide_sin_topes({"para": f"wa:{GRUPO}"}) is False
    assert en.pide_sin_topes({"para": f"wa:{J_JUAN}"}) is False   # Juan va con --de-juan
    assert en.pide_sin_topes({"para": None}) is False


def test_sin_topes_por_correo(en, capsys):
    pe = {"1": {"nombre": "Ana", "rol": "po", "email": ["ana@funnelchat.com"], "sin_topes": True},
          "2": {"nombre": "Francisco", "rol": "cmo", "email": "francisco.prueba@gmail.com"}}
    (en.STATE / "personas.json").write_text(json.dumps(pe))
    _, st = _nuevo(en, capsys, para="mail:ana+jerry@funnelchat.com", cita=None)
    assert st["prioridad"] is True and st["prioridad_motivo"] == "sin_topes"
    _, st = _nuevo(en, capsys, para="mail:francisco.prueba@gmail.com", cita=None, quien="Francisco")
    assert st["prioridad"] is False
    pe["3"] = {"nombre": "Otra", "rol": "dev", "email": ["ana@funnelchat.com"]}   # la misma dirección en dos personas
    (en.STATE / "personas.json").write_text(json.dumps(pe))
    assert en.correo_sin_topes("ana@funnelchat.com") is False


def test_prioridad_clases_apagadas_vuelve_a_lo_de_antes(en, capsys):
    (en.STATE / "prioridad-clases-off").write_text("")
    _, st = _nuevo(en, capsys)
    assert st["prioridad"] is True and st["prioridad_motivo"] == "prioridad-clases-off"


def test_correr_espera_turno_segun_la_prioridad_efectiva(en, capsys, monkeypatch):
    monkeypatch.setattr(en, "corriendo_ahora", lambda yo: en.MAX_PARALELO)   # ya corren MAX_PARALELO
    monkeypatch.setattr(en, "kr", lambda: types.SimpleNamespace())
    monkeypatch.setattr(en, "limpiar_docker", lambda d, eid: None)
    vueltas = []

    def dormir(s):
        vueltas.append(s)
        (en.STATE / "encargos-off").write_text("")   # después de la primera espera: no corre ningún agente

    monkeypatch.setattr(en.time, "sleep", dormir)
    eid, st = _nuevo(en, capsys)   # Ana pidió --prioridad, pero no es de ninguna clase: espera turno
    en.correr(eid)
    assert vueltas == [120] and en.leer(en.BASE / eid)["estado"] == "pausado"
    vueltas.clear()
    eid, st = _nuevo(en, capsys, de_juan=True, quien="Juan")
    assert st["prioridad"] is True
    en.correr(eid)   # con prioridad no espera (tope MAX_TOTAL); encargos-off sigue puesto: no corre ningún agente
    assert vueltas == [] and en.leer(en.BASE / eid)["estado"] == "pausado"


# ---------------------------------------------------------------- AGENTS.md del monorepo en la carpeta del encargo

@pytest.fixture
def ro(en, tmp_path):
    r = tmp_path / "ro" / "Funnelchat"
    for rel, txt in (("AGENTS.md", "# Raíz del monorepo\nregla raíz"), ("apps/accounts/AGENTS.md", "# accounts\nregla accounts"),
                     ("apps/nova/AGENTS.md", "# nova\nregla nova"), ("apps/whalinks/AGENTS.md", "# whalinks\nregla whalinks")):
        (r / rel).parent.mkdir(parents=True, exist_ok=True)
        (r / rel).write_text(txt)
    en.RO_MONO = r
    return r


def test_agents_md_con_la_raiz_y_la_app_del_titulo(en, ro, capsys):
    eid, st = _nuevo(en, capsys, titulo="Issue #12 de accounts: el login falla", texto="detalle")
    t = (en.BASE / eid / "AGENTS.md").read_text()
    assert "regla raíz" in t and "regla accounts" in t and "regla nova" not in t
    assert t.index("regla raíz") < t.index("regla accounts") and "mandan las del worktree" in t
    assert st["app"] == "accounts" and st["agents_md"] == ["AGENTS.md", "apps/accounts/AGENTS.md"]


def test_agents_md_app_por_etiqueta_por_ruta_y_por_opcion(en, ro, capsys):
    eid, st = _nuevo(en, capsys, texto="Etiquetas: app:nova, tipo:bug")
    assert st["app"] == "nova"
    eid, st = _nuevo(en, capsys, texto="falla apps/accounts/back/app/Http/Kernel.php")
    assert st["app"] == "accounts"
    eid, st = _nuevo(en, capsys, app="wha-link")
    assert st["app"] == "whalinks" and "regla whalinks" in (en.BASE / eid / "AGENTS.md").read_text()


def test_agents_md_con_varias_apps_o_ninguna_solo_la_raiz(en, ro, capsys):
    eid, st = _nuevo(en, capsys, texto="app:nova y app:accounts")
    assert "app" not in st and st["agents_md"] == ["AGENTS.md"]
    eid, st = _nuevo(en, capsys, texto="sin app", app="no-existe")
    assert "app" not in st and "regla raíz" in (en.BASE / eid / "AGENTS.md").read_text()


def test_agents_md_no_copia_un_enlace_que_sale_del_clon(en, ro, capsys, tmp_path):
    secreto = tmp_path / "secreto.txt"
    secreto.write_text("TOKEN=no-debe-salir")
    (ro / "apps" / "stats").mkdir(parents=True)
    (ro / "apps" / "stats" / "AGENTS.md").symlink_to(secreto)
    eid, st = _nuevo(en, capsys, texto="app:stats")
    t = (en.BASE / eid / "AGENTS.md").read_text()
    assert "no-debe-salir" not in t and st.get("agents_md") == ["AGENTS.md"]


def test_agents_md_apagado_o_sin_clon(en, ro, capsys, tmp_path):
    (en.STATE / "encargos-agents-off").write_text("")
    eid, st = _nuevo(en, capsys, titulo="Issue #12 de accounts: x")
    assert not (en.BASE / eid / "AGENTS.md").exists() and "agents_md" not in st
    (en.STATE / "encargos-agents-off").unlink()
    en.RO_MONO = tmp_path / "no-hay-clon"
    eid, st = _nuevo(en, capsys)
    assert not (en.BASE / eid / "AGENTS.md").exists()


def test_reglas_piden_agents_md_y_docker_con_su_proyecto(en):
    assert "Antes de tocar código lee AGENTS.md de esta carpeta" in en.REGLAS
    assert "apps/<app>/AGENTS.md y CLAUDE.md" in en.REGLAS
    assert 'docker compose -p "$JERRY_COMPOSE_PROYECTO"' in en.REGLAS and "fc-*" in en.REGLAS


# ---------------------------------------------------------------- agente de Kiro por papel

@pytest.fixture
def gw(en, tmp_path):
    g = tmp_path / "gw"
    (g / "perfiles").mkdir(parents=True)
    (g / "perfiles" / "encargo.md").write_text("perfil encargo")
    (g / "perfiles" / "operador.md").write_text("perfil operador")
    en.KIRO_DELEGADO = g / "kiro-delegate.mjs"
    return g


def test_perfil_kiro_por_papel(en, gw, monkeypatch):
    monkeypatch.setattr(en, "juan_jid", lambda: J_JUAN)
    assert en.perfil_kiro({"para": f"wa:{J_ANA}"}) == "encargo"
    assert en.perfil_kiro({"para": f"wa:{J_JUAN}", "de_juan": True, "operador": True}) == "operador"
    assert en.perfil_kiro({"para": f"wa:{J_ANA}", "de_juan": True, "operador": True}) == "encargo"   # no es modo operador
    (gw / "perfiles" / "operador.md").unlink()
    assert en.perfil_kiro({"para": f"wa:{J_JUAN}", "de_juan": True, "operador": True}) is None   # sin el perfil, el de antes
    (en.STATE / "encargos-perfil-off").write_text("")
    assert en.perfil_kiro({"para": f"wa:{J_ANA}"}) is None


def test_correr_kiro_pasa_el_perfil_y_el_proyecto_de_docker(en, gw, tmp_path):
    d = tmp_path / "enc"
    d.mkdir()
    vistos = []

    def correr_en_grupo(cmd, **kw):
        vistos.append((cmd, kw))
        return subprocess.CompletedProcess(cmd, 0, "## Resultado", "")
    k = types.SimpleNamespace(correr_en_grupo=correr_en_grupo)
    # 23-nov (Juan: «saca la bolsa de kiro»): Kiro va por claude-tarea --proveedor kiro --modelo, con todo abierto
    en.CLAUDE_TAREA = tmp_path / "claude-tarea"
    en.CLAUDE_TAREA.write_text("#!/bin/sh\n")
    ok, _, alias = en.correr_kiro(k, d, "prompt", "1123-171718-informe", "opus", "xhigh", perfil="encargo")
    cmd, kw = vistos[0]
    assert ok and cmd[0] == str(en.CLAUDE_TAREA) and cmd[cmd.index("--proveedor") + 1] == "kiro"
    assert cmd[cmd.index("--modelo") + 1] == "claude-opus-5.5" and cmd[cmd.index("--kiro-unlock") + 1] == "all"
    assert cmd[cmd.index("--tipo") + 1] == "jerry-encargo" and "PROMPT-kiro.md" in cmd[-1]
    assert "prompt" in (d / "PROMPT-kiro.md").read_text()
    assert kw["env"]["JERRY_COMPOSE_PROYECTO"] == en.proyecto_compose("1123-171718-informe") and kw["env"]["JERRY_ENCARGO"]
    en.correr_kiro(k, d, "prompt", "1123-171718-informe", "opus", "xhigh", perfil="operador")
    assert vistos[1][0][vistos[1][0].index("--tipo") + 1] == "jerry-operador"
    # vuelta atrás: sin claude-tarea, kiro-delegate como antes (sin --perfil)
    en.CLAUDE_TAREA = tmp_path / "no-existe"
    en.correr_kiro(k, d, "prompt", "1123-171718-informe", "opus", "xhigh", perfil="encargo")
    assert vistos[2][0][1] == str(en.KIRO_DELEGADO) and "--perfil" not in vistos[2][0] and vistos[2][0][vistos[2][0].index("--unlock") + 1] == "all"


# 26-nov (Juan: «esas fallas resuélvelas o, si ya no importan, elimínalas»): se quitaron las pruebas de kiro-delegate.mjs
# con --perfil. Eran de la versión del 23-nov (etapa 1) que nunca se instaló: ese mismo día los encargos pasaron a
# claude-tarea (el perfil va en PROMPT-kiro.md) y kiro-delegate quedó solo de vuelta atrás, sin --perfil. Como
# correr.sh no copiaba el delegado, se saltaban siempre (34). La versión y sus pruebas siguen en ~/pipeline/tmp-op/perfiles-23nov/encargos/etapa1/.
