"""23-nov (mono-herramientas): el reporte diario cuenta los encargos (~/encargos/<id>/estado.json y ENTREGA.json), que
son el grueso del trabajo desde el corte al monorepo, y los merges del monorepo. Sin red: kanban, gh y «hermes send» falsos.

    ~/pipeline/pruebas/correr.sh <carpeta>/daily-report.py <carpeta>/test_daily_report_encargos.py
"""
import importlib.util
import json
import os
import subprocess
import time
import types
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
PR = "https://github.com/Funnelchat20/Funnelchat/pull/"


@pytest.fixture
def dr(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    spec = importlib.util.spec_from_file_location("daily_report_prueba", AQUI / "daily-report.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    monkeypatch.setattr(m, "HOME", tmp_path)
    monkeypatch.setattr(m, "STATE", tmp_path / "pipeline" / "state")
    monkeypatch.setattr(m, "OUTDIR", tmp_path / "pipeline" / "reportes")
    monkeypatch.setattr(m, "ENCARGOS", tmp_path / "encargos")
    (tmp_path / "pipeline" / "state").mkdir(parents=True)
    (tmp_path / "encargos").mkdir()
    return m


def _enc(dr, eid, estado, *, creado=None, terminado=None, clave="", de_juan=False, entrega=None, prs=None, mtime=None):
    d = dr.ENCARGOS / eid
    d.mkdir()
    ahora = time.time()
    st = {"id": eid, "titulo": f"Encargo {eid}", "estado": estado, "clave": clave, "de_juan": de_juan,
          "creado_at": int(creado if creado is not None else ahora - 600), "intentos": []}
    if terminado is not None:
        st["terminado_at"] = int(terminado)
    if entrega is not None:
        st["entrega"] = entrega
    (d / "estado.json").write_text(json.dumps(st))
    if prs is not None:
        (d / "ENTREGA.json").write_text(json.dumps({"texto": "listo", "archivos": [], "prs": prs}))
    if mtime is not None:
        os.utime(d / "estado.json", (mtime, mtime))
    return d


def _armar(dr, since):
    ahora = time.time()
    viejo = since - 5 * 86400
    _enc(dr, "a-pasada", "terminado", terminado=ahora - 60, clave="pasada-prs-auto-1123", de_juan=True, entrega="entregado",
         prs=[{"clave": "Funnelchat#1", "pr": PR + "10"}, {"clave": "Funnelchat#2", "pr": PR + "11/"}, {"x": 1}, "basura"])
    _enc(dr, "b-no-entrego", "terminado", terminado=ahora - 60, entrega="falló la entrega: wacli a 573001112233 no respondió",
         prs=[{"clave": "Funnelchat#3", "pr": PR + "12"}])
    _enc(dr, "c-sin-terminar", "sin_terminar", clave="auto:Funnelchat#5")
    _enc(dr, "d-corriendo", "corriendo", clave="novedad:Funnelchat#9")
    _enc(dr, "e-en-cola", "en_cola", clave="sentry:CONV-1")
    _enc(dr, "f-cancelado", "cancelado", de_juan=True)
    # de otro día: no cuenta en la ventana, pero su PR salió hoy a producción
    _enc(dr, "g-viejo", "terminado", creado=viejo, terminado=viejo + 600, entrega="entregado", prs=[{"pr": PR + "20"}],
         mtime=viejo + 600)
    _enc(dr, "h-sin-terminar-viejo", "sin_terminar", creado=viejo, mtime=viejo + 600)
    _enc(dr, "i-del-equipo", "terminado", terminado=ahora - 30, entrega="sin entrega: lo usa quien lo lanzó", prs=[])
    (dr.ENCARGOS / "roto").mkdir()
    (dr.ENCARGOS / "roto" / "estado.json").write_text("{no es json")


def test_encargos_cuenta_la_ventana(dr):
    since = time.time() - 3600
    _armar(dr, since)
    prod = [{"evento": "produccion", "pr": PR + "20/"}, {"evento": "produccion", "pr": PR + "99"},
            {"evento": "verificado", "pr": PR + "10"}, "basura", {"evento": "produccion", "pr": None}]
    r = dr.encargos(since, prod)
    assert r["nuevos"] == 7                    # todos menos g y h (de otro día) y el roto
    assert r["terminados"] == 2                # a-pasada e i-del-equipo; b no se pudo entregar
    assert r["fallidos"] == 2                  # b (entrega) y c (sin_terminar); h es de otro día
    assert r["cancelados"] == 1 and r["en_curso"] == 1 and r["en_espera"] == 1
    assert r["prs"] == 3                       # #10 y #11 de a, #12 de b (el PR se abrió aunque la entrega falló)
    assert r["prs_en_prod"] == 1               # solo #20 es de un encargo; #99 no, y «verificado» no es salida
    assert dict(r["origen"]) == {"pasadas de PRs": 1, "encargos-auto": 1, "novedades": 1, "Sentry": 1, "de Juan": 1,
                                 "del equipo": 2}
    assert sorted(r["fallas"]) == ["b-no-entrego: no se pudo entregar", "c-sin-terminar: sin_terminar"]
    assert "573001112233" not in json.dumps(r["fallas"])   # el error de la entrega puede traer un número: no sale


def test_sin_carpeta_de_encargos(dr):
    dr.ENCARGOS = dr.HOME / "no-existe"
    r = dr.encargos(time.time() - 3600, [])
    assert r["nuevos"] == r["terminados"] == r["prs"] == 0 and not r["origen"]


def test_estados_raros_no_tumban_la_cuenta(dr):
    """Un estado.json que es JSON pero no un objeto, o con tiempos que no son números, se salta o cuenta como sin fecha."""
    since = time.time() - 3600
    _enc(dr, "a-bien", "terminado", terminado=time.time() - 60, entrega="entregado")
    for nombre, cuerpo in (("lista", [1, 2]), ("texto", "hola"), ("nulo", None),
                           ("tiempos-texto", {"id": "x", "estado": "terminado", "creado_at": "ayer", "terminado_at": "x"}),
                           ("tiempos-lista", {"estado": "terminado", "creado_at": [1], "terminado_at": {"a": 1}})):
        (dr.ENCARGOS / nombre).mkdir()
        (dr.ENCARGOS / nombre / "estado.json").write_text(json.dumps(cuerpo))
    (dr.ENCARGOS / "a-bien" / "ENTREGA.json").write_text(json.dumps(["no", "es", "un", "objeto"]))
    r = dr.encargos(since, [{"evento": "produccion", "pr": 5}])
    assert r["nuevos"] == 1 and r["terminados"] == 1 and r["prs"] == 0 and r["prs_en_prod"] == 0


def test_si_encargos_falla_el_reporte_sale_igual(dr, monkeypatch):
    _, enviados = _falsos(dr, monkeypatch)

    def roto(*a, **k):
        raise RuntimeError("disco raro")
    monkeypatch.setattr(dr, "encargos", roto)
    dr.DRY = False
    dr.main()
    texto = "".join(enviados)
    assert "**Encargos**" in texto and "(encargos no disponibles: disco raro)" in texto
    assert "**Tarjetas de trabajo**" in texto and "encargo(s) no terminaron" not in texto
    data = json.loads(next((dr.OUTDIR).glob("*.json")).read_text())
    assert not any(k.startswith("encargos_") for k in data)          # sin ceros falsos para el «vs. ayer» de mañana


def _falsos(dr, monkeypatch, merges=7):
    llamadas = []

    def sh(*a, timeout=120):
        llamadas.append(a)
        if a[0] == "df":
            return "Filesystem Size Used Avail Use% Mounted on\n/dev/x 100G 40G 60G 40% /\n"
        if a[0] == "gh" and "Funnelchat20/Funnelchat" in a:
            return json.dumps([{"number": n} for n in range(merges)])
        return "[]"

    enviados = []

    def run(args, **kw):
        if args[:2] == ["hermes", "send"]:
            enviados.append(kw.get("input") or "")
        return types.SimpleNamespace(stdout="", stderr="", returncode=0)

    monkeypatch.setattr(dr, "sh", sh)
    monkeypatch.setattr(subprocess, "run", run)
    (dr.HOME / "pipeline" / "kiro-runner.log").write_text("")
    return llamadas, enviados


def test_reporte_completo_con_encargos(dr, monkeypatch):
    since = time.time() - 86400 + 120          # sin daily-report-last: la ventana es de 24 h
    _armar(dr, since)
    (dr.STATE / "produccion.jsonl").write_text(json.dumps({"ts": int(time.time()) - 100, "evento": "produccion",
                                                           "repo": "Funnelchat", "pr": PR + "20", "issues": ["Funnelchat#7"]}) + "\n")
    llamadas, enviados = _falsos(dr, monkeypatch)
    dr.DRY = False
    dr.main()
    texto = "".join(enviados)
    assert "**Encargos**" in texto
    assert "Nuevos: **7**" in texto and "terminados: **2**" in texto and "fallidos: **2**" in texto
    assert "PRs anotados en las entregas (los que cierran issues): **3**" in texto and "salieron a producción: **1**" in texto
    assert "pasadas de PRs 1" in texto and "del equipo 2" in texto
    assert "c-sin-terminar: sin_terminar" in texto and "573001112233" not in texto
    assert "encargo(s) no terminaron" in texto                        # «Qué mirar mañana»
    assert "Merges del equipo hoy: **7** (Funnelchat 7)" in texto      # el monorepo entra en los merges
    assert texto.index("**Encargos**") < texto.index("**Tarjetas de trabajo**")
    assert any(a[:2] == ("gh", "pr") and "Funnelchat20/Funnelchat" in a for a in llamadas)
    data = json.loads(next((dr.OUTDIR).glob("*.json")).read_text())
    assert (data["encargos_nuevos"], data["encargos_terminados"], data["encargos_fallidos"], data["encargos_prs"],
            data["encargos_prs_en_prod"], data["encargos_cancelados"]) == (7, 2, 2, 3, 1, 1)


def test_delta_contra_ayer_y_seco(dr, monkeypatch, capsys):
    _armar(dr, time.time() - 86400)
    dr.OUTDIR.mkdir(parents=True)
    (dr.OUTDIR / "2026-11-22.json").write_text(json.dumps({"encargos_nuevos": 5, "encargos_terminados": 2}))
    _, enviados = _falsos(dr, monkeypatch, merges=0)
    dr.DRY = True
    dr.main()
    out = capsys.readouterr().out
    assert enviados == []                                              # en seco no manda nada
    assert "Nuevos: **7** (+2 vs. ayer)" in out and "terminados: **2** (= ayer)" in out
    assert len(list(dr.OUTDIR.glob("*.json"))) == 1                   # ni guarda el reporte
    assert not (dr.STATE / "daily-report-last").exists()
