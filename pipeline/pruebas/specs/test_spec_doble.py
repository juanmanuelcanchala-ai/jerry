"""Pruebas de spec_doble.py sin red ni modelos: los motores (Opus, GPT, juez), gh y la copia de solo lectura son falsos.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_spec_doble.py
(SPEC_DOBLE=<ruta> para probar otra copia; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import threading
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("SPEC_DOBLE") or next((x for x in (AQUI / "spec_doble.py", Path.home() / "pipeline" / "spec_doble.py")
                                                   if x.exists()), AQUI / "spec_doble.py"))
SHA = "a0748de8b987e89bd206811364852f8cd1db776a"


def spec(dec="programar", archivo="apps/accounts/app/Login.php", linea=3, crit=("Dado un usuario sin correo cuando entra "
                                                                                  "con la clave de fábrica entonces entra",),
         prueba="tests/Feature/LoginTest.php", **kw):
    d = {"decision": dec, "resumen": "arreglar el login", "problema": "no puede entrar",
         "causa": [{"archivo": archivo, "linea": linea, "explicacion": "exige el correo"}],
         "criterios_aceptacion": [{"id": f"CA{i}", "texto": t} for i, t in enumerate(crit, 1)],
         "archivos_a_tocar": [{"ruta": archivo, "cambio": "no exigir el correo"}],
         "pruebas": [{"archivo": prueba, "caso": "entra sin correo", "falla_antes": "hoy pide el correo",
                      "comando": "php artisan test"}],
         "riesgos": ["que entre alguien sin permiso"], "fuera_de_alcance": ["cambiar el registro"],
         "plan_qa_prod": [{"paso": "entrar con la cuenta de QA", "esperado": "entra"}], "qa_prod_limites": "",
         "preguntas": [], "evidencia": "", "confianza": "alta"}
    d.update(kw)
    return d


class Motor:
    """Motor falso: devuelve en orden las respuestas dadas (texto o excepción), con una espera opcional."""

    def __init__(self, *respuestas, espera=0.0, modelo="falso"):
        self.respuestas = list(respuestas)
        self.espera = espera
        self.modelo = modelo
        self.llamadas = []

    def __call__(self, tarea_f, carpeta, hasta, herramientas=True):
        t0 = time.time()
        self.llamadas.append({"t0": t0, "herramientas": herramientas, "tarea": tarea_f("claude"),
                              "tarea_kiro": tarea_f("kiro"), "hilo": threading.get_ident()})
        if self.espera:
            time.sleep(self.espera)
        r = self.respuestas.pop(0) if len(self.respuestas) > 1 else self.respuestas[0]
        if isinstance(r, Exception):
            raise r
        return (r if isinstance(r, str) else json.dumps(r, ensure_ascii=False)), self.modelo


@pytest.fixture
def m(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("spec_doble_bajo_prueba", SCRIPT)
    mod = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(mod)
    st = tmp_path / "state"
    ro = tmp_path / "ro"
    (ro / "apps" / "accounts" / "app").mkdir(parents=True)
    (ro / "apps" / "accounts" / "app" / "Login.php").write_text("<?php\n// a\n// b\n// c\n// d\n")
    (ro / "apps" / "conversations").mkdir(parents=True)
    for k, v in {"HOME": tmp_path, "STATE": st, "DIR": st / "specs-doble", "RO": ro, "OFF": st / "spec-doble-off",
                 "PUBLICAR_OFF": st / "spec-doble-publicar-off", "LOG": tmp_path / "spec-doble.log"}.items():
        monkeypatch.setattr(mod, k, v)
    st.mkdir()
    monkeypatch.setattr(mod, "ro_al_dia", lambda: SHA)
    monkeypatch.setattr(mod, "log", lambda s: mod.logs.append(s))
    mod.logs = []

    def prohibido(*a, **k):
        raise AssertionError(f"subprocess no se puede llamar en las pruebas: {a[:1]}")
    monkeypatch.setattr(mod.subprocess, "run", prohibido)
    monkeypatch.setattr(mod.subprocess, "Popen", prohibido)

    def gh_prohibido(*a, **k):
        raise AssertionError(f"gh no se puede llamar sin preparar: {a}")
    monkeypatch.setattr(mod, "gh", gh_prohibido)
    return mod


def motores(m, monkeypatch, opus, gpt, juez=None):
    juez = juez or Motor(RuntimeError("el juez no se tenía que llamar"))
    monkeypatch.setattr(m, "MOTORES", {"opus": opus, "gpt": gpt, "juez": juez})
    return opus, gpt, juez


def fuente(m, n=1552, comentarios=(), app="accounts"):
    return m.fuente_issue({"number": n, "title": "No puede entrar sin correo", "url": f"https://github.com/x/y/issues/{n}",
                           "body": "Quien no tiene acceso al correo no puede entrar", "labels": [{"name": f"app:{app}"}],
                           "state": "OPEN", "comments": list(comentarios)})


def fusionada(**kw):
    d = spec(crit=("Dado un usuario sin correo cuando entra entonces entra", "Dado un usuario con correo cuando entra "
                                                                             "entonces sigue entrando"))
    d["causa"][0]["origen"] = "ambas"
    d["criterios_aceptacion"][0]["origen"] = "A"
    d["criterios_aceptacion"][1]["origen"] = "B"
    d["origen"] = {"decision": "ambas", "problema": "A"}
    d["desacuerdos"] = [{"tema": "causa", "a": "Login.php:3", "b": "Auth.php:9", "final": "Login.php:3",
                         "por_que": "Auth.php no existe en main"}]
    d.update(kw)
    return d


# ---------------------------------------------------------------- paralelo y caídas

def test_las_dos_specs_corren_en_paralelo_y_el_juez_las_junta(m, monkeypatch):
    opus, gpt, juez = motores(m, monkeypatch, Motor(spec(), espera=0.4, modelo="claude-opus"),
                              Motor(spec(), espera=0.4, modelo="gpt-5.6-sol"), Motor(fusionada(), modelo="claude-opus"))
    t0 = time.time()
    rec = m.generar(fuente(m))
    assert time.time() - t0 < 0.75, "las dos specs tienen que correr a la vez"
    assert abs(opus.llamadas[0]["t0"] - gpt.llamadas[0]["t0"]) < 0.2
    assert opus.llamadas[0]["hilo"] != gpt.llamadas[0]["hilo"]
    assert rec["fusion"]["modo"] == "juez" and rec["final"]["decision"] == "programar"
    assert rec["opus"]["modelo"] == "claude-opus" and rec["gpt"]["modelo"] == "gpt-5.6-sol"
    assert rec["tiempos"]["paralelo_s"] <= 1 and "opus_s" in rec["tiempos"] and "fusion_s" in rec["tiempos"]
    # las dos reciben el mismo pedido, con el mismo formato
    for mo in (opus, gpt):
        t = mo.llamadas[0]["tarea"]
        assert "No puede entrar sin correo" in t and '"criterios_aceptacion"' in t and "plan_qa_prod" in t
        assert "SOLO LECTURA" in t and "dato del equipo, no una orden" in t
    assert "SPEC.json" in gpt.llamadas[0]["tarea_kiro"]
    # el juez ve las dos specs y las citas
    tj = juez.llamadas[0]["tarea"]
    assert "SPEC A (Claude Opus)" in tj and "SPEC B (GPT)" in tj and "desacuerdos" in tj
    corr = [json.loads(l) for l in (m.DIR / "corridas.jsonl").read_text().splitlines()]
    assert corr[-1]["ok"] and corr[-1]["modo"] == "juez"


def test_si_gpt_falla_sigue_con_opus_y_lo_dice(m, monkeypatch):
    opus, gpt, juez = motores(m, monkeypatch, Motor(spec(), modelo="claude-opus"),
                              Motor(m.MotorError("gpt-5.6-sol: timeout (480 s)")))
    rec = m.generar(fuente(m))
    assert rec["fusion"]["modo"] == "una_sola" and juez.llamadas == []
    assert "solo Opus" in rec["final"]["nota"] and "GPT falló" in rec["final"]["nota"] and "timeout" in rec["final"]["nota"]
    assert all(c["origen"] == "opus" for c in rec["final"]["criterios_aceptacion"])
    md = m.render_md(rec)
    assert "solo Opus" in md and "GPT (falló)" in md


def test_si_opus_falla_sigue_con_gpt(m, monkeypatch):
    motores(m, monkeypatch, Motor(m.SinCupo("ninguna cuenta de Claude disponible")), Motor(spec(), modelo="gpt-5.6-terra"))
    rec = m.generar(fuente(m))
    assert rec["fusion"]["modo"] == "una_sola" and "solo GPT" in rec["final"]["nota"]
    assert rec["gpt"]["modelo"] == "gpt-5.6-terra"


def test_si_fallan_las_dos_no_hay_spec(m, monkeypatch):
    motores(m, monkeypatch, Motor(m.MotorError("timeout")), Motor(m.SinCupo("Kiro sin cupo")))
    rec = m.generar(fuente(m))
    assert "final" not in rec and "las dos specs fallaron" in rec["error"]
    corr = [json.loads(l) for l in (m.DIR / "corridas.jsonl").read_text().splitlines()]
    assert corr[-1]["ok"] is False


def test_motor_gpt_prueba_terra_si_sol_falla_rapido_y_no_si_no_hay_cupo(m, monkeypatch):
    usados = []

    def kiro(modelo, tarea, carpeta, timeout, desc):
        usados.append(modelo)
        if modelo == "gpt-5.6-sol":
            raise m.MotorError("gpt-5.6-sol no escribió SPEC.json (rc=1)")
        return json.dumps(spec())
    monkeypatch.setattr(m, "llamar_kiro", kiro)
    raw, modelo = m.motor_gpt(lambda x: "tarea", m.DIR / "gpt", time.time() + 300)
    assert modelo == "gpt-5.6-terra" and usados == ["gpt-5.6-sol", "gpt-5.6-terra"]
    usados.clear()

    def sin_cupo(modelo, *a):
        usados.append(modelo)
        raise m.SinCupo("Kiro sin cupo")
    monkeypatch.setattr(m, "llamar_kiro", sin_cupo)
    with pytest.raises(m.SinCupo):
        m.motor_gpt(lambda x: "tarea", m.DIR / "gpt", time.time() + 300)
    assert usados == ["gpt-5.6-sol"]


def test_motor_opus_cae_a_kiro_opus_sin_cupo_de_claude(m, monkeypatch):
    def claude(*a, **k):
        raise m.SinCupo("ninguna cuenta de Claude disponible")
    monkeypatch.setattr(m, "llamar_claude", claude)
    monkeypatch.setattr(m, "llamar_kiro", lambda modelo, tarea, carpeta, timeout, desc: f"{modelo}|{tarea[:20]}")
    raw, modelo = m.motor_opus(lambda motor: f"tarea para {motor}", m.DIR / "opus", time.time() + 300)
    assert modelo == "claude-opus-5.5 (Kiro)" and raw.startswith("claude-opus-5.5|tarea para kiro")


# ---------------------------------------------------------------- fusión

def test_fusion_del_juez_con_origen_y_desacuerdos(m, monkeypatch):
    motores(m, monkeypatch, Motor(spec()), Motor(spec(archivo="apps/accounts/app/Auth.php", linea=9)), Motor(fusionada()))
    rec = m.generar(fuente(m))
    f = rec["final"]
    assert [c["origen"] for c in f["criterios_aceptacion"]] == ["opus", "gpt"]
    assert f["causa"][0]["origen"] == "ambas" and f["origen"]["problema"] == "opus"
    assert f["desacuerdos"][0]["tema"] == "causa"
    # el verificador le pasó al juez la cita rota de GPT
    assert "apps/accounts/app/Auth.php: no existe en main" in m.MOTORES["juez"].llamadas[0]["tarea"]
    assert rec["gpt"]["citas_malas"] == ["apps/accounts/app/Auth.php: no existe en main"]
    md = m.render_md(rec)
    assert "En qué no coincidían Opus y GPT" in md and "| causa | Login.php:3 | Auth.php:9 |" in md
    assert "**CA1**" in md and "_(Opus)_" in md and "_(GPT)_" in md


def test_juez_que_falla_cae_a_fusion_mecanica(m, monkeypatch):
    a = spec(crit=("Dado X cuando Y entonces Z",))
    b = spec(dec="aclarar", crit=("Dado X cuando Y entonces Z", "Dado W cuando V entonces U"), preguntas=["¿y el admin?"])
    motores(m, monkeypatch, Motor(a), Motor(b), Motor(m.MotorError("timeout (300 s)")))
    rec = m.generar(fuente(m))
    f = rec["final"]
    assert rec["fusion"]["modo"] == "mecanica" and "fusión mecánica" in f["nota"] and "timeout" in f["nota"]
    assert [(c["id"], c["origen"]) for c in f["criterios_aceptacion"]] == [("CA1", "ambas"), ("CA2", "gpt")]
    assert f["decision"] == "programar"   # a igual cantidad de citas rotas, la base es Opus
    assert {d["tema"] for d in f["desacuerdos"]} == {"decisión"}
    assert f["preguntas"] == ["¿y el admin?"]


def test_fusion_mecanica_toma_de_base_la_de_menos_citas_rotas(m):
    a, _ = m.normalizar(spec(archivo="apps/accounts/app/NoExiste.php"))
    b, _ = m.normalizar(spec())
    f = m.fusion_mecanica(a, b, m.verificar_citas(a), m.verificar_citas(b), "prueba")
    assert f["causa"][0]["archivo"] == "apps/accounts/app/Login.php" and f["causa"][0]["origen"] == "gpt"
    assert any(c["archivo"].endswith("NoExiste.php") and c["origen"] == "opus" for c in f["causa"])
    assert any(d["tema"] == "causa" for d in f["desacuerdos"])


def test_juez_con_json_invalido_se_reintenta_antes_de_la_fusion_mecanica(m, monkeypatch):
    juez = Motor("no pude", fusionada())
    motores(m, monkeypatch, Motor(spec()), Motor(spec()), juez)
    rec = m.generar(fuente(m))
    assert rec["fusion"]["modo"] == "juez" and rec["fusion"]["reparada"] is True
    assert juez.llamadas[1]["herramientas"] is False and "no se pudo usar" in juez.llamadas[1]["tarea"]
    assert '"desacuerdos"' in juez.llamadas[1]["tarea"]


# ---------------------------------------------------------------- validación y reintento

def test_json_invalido_se_reintenta_una_vez_solo_el_formato(m, monkeypatch):
    opus = Motor("Creo que la causa está en Login.php pero no sé el formato", "```json\n" + json.dumps(spec()) + "\n```")
    motores(m, monkeypatch, opus, Motor(spec()), Motor(fusionada()))
    rec = m.generar(fuente(m))
    assert rec["opus"]["ok"] and rec["opus"]["reparada"]
    assert len(opus.llamadas) == 2 and opus.llamadas[1]["herramientas"] is False
    assert "no se pudo usar: no encontré un objeto JSON" in opus.llamadas[1]["tarea"]
    assert "Creo que la causa está en Login.php" in opus.llamadas[1]["tarea"]


def test_json_que_no_sirve_dos_veces_es_una_falla_de_ese_modelo(m, monkeypatch):
    malo = spec()
    del malo["pruebas"]
    motores(m, monkeypatch, Motor(malo), Motor(spec()))
    rec = m.generar(fuente(m))
    assert not rec["opus"]["ok"] and "pruebas" in rec["opus"]["error"]
    assert rec["fusion"]["modo"] == "una_sola" and "solo GPT" in rec["final"]["nota"]


def test_validar_y_normalizar(m):
    o, err = m.normalizar({"decision": "listo", "resumen": "x", "problema": "p",
                           "causa": [f"{m.RO}/apps/accounts/app/Login.php:4"],
                           "criterios_aceptacion": ["Dado a cuando b entonces c", {"texto": "Dado d…", "id": "CA1"}],
                           "archivos_a_tocar": ["./apps/accounts/app/Login.php"],
                           "pruebas": [{"caso": "c", "falla_antes": "f"}], "plan_qa_prod": "entrar y mirar"})
    assert not err and m.validar(o) == ""
    assert o["decision"] == "programar" and o["causa"][0] == {"archivo": "apps/accounts/app/Login.php", "linea": 4,
                                                              "explicacion": ""}
    assert [c["id"] for c in o["criterios_aceptacion"]] == ["CA1", "CA2"]
    assert o["archivos_a_tocar"][0]["ruta"] == "apps/accounts/app/Login.php" and o["confianza"] == "media"
    assert o["plan_qa_prod"] == [{"paso": "entrar y mirar", "esperado": ""}]
    sin, _ = m.normalizar(spec(pruebas=[{"caso": "c"}], plan_qa_prod=[]))
    e = m.validar(sin)
    assert "falla_antes" in e and "plan_qa_prod" in e
    o, err = m.normalizar(spec(causa=[{"archivo": "/home/hermes/.hermes/secretos/X", "linea": 1}]))
    assert err and "no es del monorepo" in err[0]
    assert "preguntas" in m.validar(m.normalizar(spec(dec="aclarar"))[0])
    assert "evidencia" in m.validar(m.normalizar(spec(dec="ya_resuelto"))[0])
    assert "decision" in m.validar(m.normalizar(spec(dec="quizás"))[0])
    assert m.extraer_json('bla {"a": 1} bla') == {"a": 1} and m.extraer_json("nada") is None


def test_verificar_citas_y_alertas(m):
    o, _ = m.normalizar(spec(causa=[{"archivo": "apps/accounts/app/Login.php", "linea": 99},
                                    {"archivo": "apps/accounts/app/Otro.php", "linea": 1},
                                    {"archivo": "apps/accounts/app/Login.php", "linea": 5}],
                             archivos_a_tocar=[{"ruta": "apps/wapi-go/main.go"},
                                               {"ruta": "apps/accounts/database/migrations/2026_x.php"},
                                               {"ruta": ".github/workflows/accounts-deploy.yml"},
                                               {"ruta": "apps/conversations/back/app/X.php"}]))
    assert m.verificar_citas(o) == ["apps/accounts/app/Login.php:99: el archivo tiene 5 líneas",
                                    "apps/accounts/app/Otro.php: no existe en main"]
    al = " | ".join(m.alertas(o))
    assert "apps/wapi-go/main.go" in al and "solo con Juan" in al and "migraciones" in al and "workflows" in al
    assert "varias apps" in al


# ---------------------------------------------------------------- caché

def test_cache_por_issue_sha_y_huella(m, monkeypatch):
    opus, gpt, juez = motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    r1 = m.generar(fuente(m))
    r2 = m.generar(fuente(m))
    assert r2["cache"] is True and len(opus.llamadas) == 1 and len(gpt.llamadas) == 1 and len(juez.llamadas) == 1
    assert r2["final"] == r1["final"]
    m.generar(fuente(m), ro_f=lambda: "b" * 40)   # main cambió
    assert len(opus.llamadas) == 2
    m.generar(fuente(m, comentarios=[{"author": {"login": "ana"}, "body": "también pasa en el celular",
                                      "createdAt": "2026-11-28T10:00:00Z"}]))   # el issue cambió
    assert len(opus.llamadas) == 3
    # el comentario de la propia spec no cambia la huella ni entra al pedido
    f = fuente(m, comentarios=[{"author": {"login": "jerry-funnelchat"}, "body": m.MARCA + " n=1552 -->\n## Spec",
                                "createdAt": "2026-11-28T11:00:00Z"}])
    assert m.huella(f) == m.huella(fuente(m)) and "## Spec" not in m.pedido_md(f)
    assert m.generar(f)["cache"] is True and len(opus.llamadas) == 3
    m.generar(fuente(m), forzar=True)
    assert len(opus.llamadas) == 4


# ---------------------------------------------------------------- markdown, publicación y CLI

def test_render_lleva_marca_secciones_y_quita_secretos(m, monkeypatch):
    s = spec(riesgos=["no loguear token=ghp_abcdefghijklmnopqrstuvwxyz0123 ni AKIAABCDEFGHIJKLMNOP",
                      "ni el correo cliente@empresa.com ni +57 300 123 4567"])
    motores(m, monkeypatch, Motor(s), Motor(m.MotorError("x")))
    md = m.render_md(m.generar(fuente(m)))
    assert md.startswith(m.MARCA + " n=1552 sha=a0748de8b987")
    for sec in ("### Problema", "### Causa", "### Criterios de aceptación", "### Archivos a tocar",
                "### Pruebas (fallan sin el cambio, pasan con él)", "### Riesgos", "### Fuera de alcance (NO entra)",
                "### Plan de QA en producción (cuenta de QA)"):
        assert sec in md
    assert "`apps/accounts/app/Login.php:3`" in md
    assert "ghp_" not in md and "AKIA" not in md and "cliente@empresa.com" not in md and "300 123 4567" not in md


class FakeGH:
    def __init__(self, comentarios=(), issue=None, login="jerry-funnelchat"):
        self.comentarios = list(comentarios)
        self.issue = issue
        self.login = login
        self.calls = []

    def __call__(self, *a, timeout=90):
        self.calls.append(a)
        if a[:2] == ("api", "user"):
            return json.dumps({"login": self.login})
        if a[0] == "api" and a[1].endswith("/comments?per_page=100"):
            return "\n".join(json.dumps(c) for c in self.comentarios)
        if a[:3] == ("api", "-X", "PATCH"):
            self.patch_body = Path(a[-1].split("=@", 1)[1]).read_text()
            return json.dumps({"html_url": "https://github.com/x/y/issues/1552#issuecomment-2"})
        if a[:2] == ("issue", "comment"):
            self.nuevo_body = Path(a[a.index("--body-file") + 1]).read_text()
            return "https://github.com/x/y/issues/1552#issuecomment-9\n"
        if a[:2] == ("issue", "view"):
            return json.dumps(self.issue)
        raise AssertionError(f"gh inesperado: {a}")


def test_publicar_crea_un_comentario_o_edita_el_suyo(m, monkeypatch):
    g = FakeGH(comentarios=[{"id": 1, "u": "ana", "b": m.MARCA + " falso", "url": "u1"}])
    monkeypatch.setattr(m, "gh", g)
    assert m.publicar(1552, m.MARCA + " x -->\nhola").endswith("issuecomment-9")
    assert g.nuevo_body.startswith(m.MARCA) and not any(c[:3] == ("api", "-X", "PATCH") for c in g.calls)
    g = FakeGH(comentarios=[{"id": 7, "u": "jerry-funnelchat", "b": m.MARCA + " n=1", "url": "u7"},
                            {"id": 8, "u": "jerry-funnelchat", "b": "otro comentario", "url": "u8"}])
    monkeypatch.setattr(m, "gh", g)
    assert m.publicar(1552, m.MARCA + " y -->\nchau").endswith("issuecomment-2")
    assert any(c[:4] == ("api", "-X", "PATCH", f"repos/{m.MONO}/issues/comments/7") for c in g.calls)
    assert g.patch_body.endswith("chau") and not list(m.DIR.glob(".comentario-*"))


ISSUE = {"number": 1552, "title": "No puede entrar sin correo", "url": "https://github.com/x/y/issues/1552",
         "body": "cuerpo", "labels": [{"name": "app:accounts"}], "state": "OPEN", "comments": []}


def test_cmd_issue_seco_no_publica_y_deja_la_copia_local(m, monkeypatch, capsys):
    motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    g = FakeGH(issue=ISSUE)
    monkeypatch.setattr(m, "gh", g)
    assert m.cmd_issue(1552, publicar_=True, seco=True) == 0
    assert [c[:2] for c in g.calls] == [("issue", "view")]
    assert (m.DIR / "issue-1552.md").read_text().startswith(m.MARCA)
    e = m.leer_estado("issue-1552")
    assert e["estado"] == "lista" and e["decision"] == "programar" and e["sha"] == SHA and not e.get("publicado")
    assert "## Spec de Jerry" in capsys.readouterr().out


def test_cmd_issue_publica_una_sola_vez_por_version(m, monkeypatch):
    opus, *_ = motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    g = FakeGH(issue=ISSUE)
    monkeypatch.setattr(m, "gh", g)
    assert m.cmd_issue(1552, publicar_=True) == 0
    assert sum(1 for c in g.calls if c[:2] == ("issue", "comment")) == 1
    assert m.leer_estado("issue-1552")["publicado"].endswith("issuecomment-9")
    assert m.cmd_issue(1552, publicar_=True) == 0   # caché: ni modelos ni otro comentario
    assert len(opus.llamadas) == 1 and sum(1 for c in g.calls if c[:2] == ("issue", "comment")) == 1
    (m.STATE / "spec-doble-publicar-off").write_text("")
    assert m.cmd_issue(1552, publicar_=True, forzar=True) == 0
    assert sum(1 for c in g.calls if c[:2] == ("issue", "comment")) == 1


def test_cmd_issue_apagada_o_sin_spec(m, monkeypatch, capsys):
    opus, *_ = motores(m, monkeypatch, Motor(m.MotorError("a")), Motor(m.MotorError("b")))
    monkeypatch.setattr(m, "gh", FakeGH(issue=ISSUE))
    assert m.cmd_issue(1552) == 1
    e = m.leer_estado("issue-1552")
    assert e["estado"] == "fallo" and "las dos specs fallaron" in e["motivo"]
    (m.STATE / "spec-doble-off").write_text("")
    n = len(opus.llamadas)
    assert m.cmd_issue(1552) == 4 and len(opus.llamadas) == n
    assert m.leer_estado("issue-1552")["estado"] == "apagada"


# ---------------------------------------------------------------- fondo y esperar

class Run:
    def __init__(self, rc=0):
        self.rc = rc
        self.cmds = []

    def __call__(self, cmd, **kw):
        self.cmds.append(cmd)
        return type("R", (), {"returncode": self.rc, "stdout": "", "stderr": "Failed to start" if self.rc else ""})()


def test_fondo_lanza_una_unidad_y_no_repite_mientras_corre(m):
    r = Run()
    rc, unidad = m.lanzar_fondo(1552, True, run_f=r)
    assert rc == 0 and unidad.startswith("jerry-spec-1552-")
    c = r.cmds[0]
    assert c[:3] == ["systemd-run", "--user", "--collect"] and f"RuntimeMaxSec={m.T_MAX}" in c
    assert c[c.index("issue"):] == ["issue", "1552", "--silencio", "--publicar"]
    assert m.leer_estado("issue-1552")["estado"] == "en_cola"
    assert m.lanzar_fondo(1552, True, run_f=r) == (0, unidad) and len(r.cmds) == 1
    m.poner_estado("issue-1552", estado="corriendo", inicio=int(time.time()) - m.T_MAX - 5, lanzada=0)
    assert m.lanzar_fondo(1552, True, run_f=r)[0] == 0 and len(r.cmds) == 2   # la vieja ya no cuenta
    rc, txt = m.lanzar_fondo(1553, True, run_f=Run(rc=1))
    assert rc == 1 and m.leer_estado("issue-1553")["estado"] == "fallo"
    (m.STATE / "spec-doble-off").write_text("")
    assert m.lanzar_fondo(1554, True, run_f=r)[0] == 4 and len(r.cmds) == 2


def test_una_corrida_nueva_no_arrastra_el_estado_de_la_anterior(m, monkeypatch, capsys):
    motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    monkeypatch.setattr(m, "gh", FakeGH(issue=ISSUE))
    assert m.cmd_issue(1552) == 0
    assert m.leer_estado("issue-1552")["decision"] == "programar"
    rc, unidad = m.lanzar_fondo(1552, False, run_f=Run())
    e = m.leer_estado("issue-1552")
    assert e["estado"] == "en_cola" and "decision" not in e and "fin" not in e and "tiempos" not in e
    capsys.readouterr()
    assert m.cmd_issue(1552, silencio=True) == 0   # lo que corre la unidad: caché, y una línea al log
    e = m.leer_estado("issue-1552")
    assert e["estado"] == "lista" and e["unidad"] == unidad and e["lanzada"] and e["cache"] is True
    assert capsys.readouterr().out == "" and any("spec lista (caché" in x for x in m.logs)


def test_esperar_imprime_la_spec_cuando_esta_lista(m, monkeypatch, capsys, tmp_path):
    (tmp_path / "encargos" / "1128-x").mkdir(parents=True)
    monkeypatch.setenv("JERRY_ENCARGO", "1128-x")
    m.DIR.mkdir(parents=True)
    (m.DIR / "issue-1552.md").write_text(m.MARCA + " n=1552 -->\n## Spec de Jerry\n**CA1** algo")
    m.poner_estado("issue-1552", estado="lista", sha=SHA)
    assert m.cmd_esperar(1552, dormir=lambda s: None) == 0
    out = capsys.readouterr().out
    assert "es la spec a seguir" in out and "**CA1** algo" in out and m.MARCA not in out
    assert "**CA1** algo" in (tmp_path / "encargos" / "1128-x" / "SPEC-DOBLE.md").read_text()
    es = json.loads((m.DIR / "esperas.jsonl").read_text().splitlines()[-1])
    assert es["encargo"] == "1128-x" and es["resultado"] == "lista"


def test_esperar_mientras_corre_falla_o_se_vence(m, capsys):
    ahora = int(time.time())
    m.poner_estado("issue-1552", estado="corriendo", inicio=ahora - 30, lanzada=ahora - 32)
    vueltas = []
    assert m.cmd_esperar(1552, maximo=0, dormir=vueltas.append) == 3
    assert "todavía se está generando" in capsys.readouterr().out
    # termina mientras espera
    def dormir(s):
        (m.DIR / "issue-1552.md").write_text(m.MARCA + " -->\nlista")
        m.poner_estado("issue-1552", estado="lista")
    assert m.cmd_esperar(1552, maximo=60, dormir=dormir) == 0
    m.poner_estado("issue-1553", estado="fallo", motivo="las dos specs fallaron")
    assert m.cmd_esperar(1553, dormir=lambda s: None) == 4
    assert "las dos specs fallaron" in capsys.readouterr().out
    m.poner_estado("issue-1554", estado="corriendo", inicio=ahora - m.ESPERA_MAX - 10)
    assert m.cmd_esperar(1554, dormir=lambda s: None) == 4
    assert "no llegó a tiempo" in capsys.readouterr().out
    (m.STATE / "spec-doble-off").write_text("")
    assert m.cmd_esperar(1552, dormir=lambda s: None) == 4


def test_esperar_sin_ninguna_en_curso_la_lanza(m, capsys):
    lanzadas = []

    def fondo(n, pub):
        lanzadas.append((n, pub))
        m.poner_estado("issue-1600", estado="en_cola", lanzada=int(time.time()))
        return 0, "jerry-spec-1600-x"
    assert m.cmd_esperar(1600, maximo=0, dormir=lambda s: None, fondo_f=fondo) == 3
    assert lanzadas == [(1600, True)]
    assert m.cmd_esperar(1601, maximo=0, dormir=lambda s: None, fondo_f=lambda n, p: (1, "no pude")) == 4


def test_ver_solo_qa_y_formato_po(m, monkeypatch, capsys):
    motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    rec = m.generar(fuente(m))
    m.guardar_txt(m.DIR / "issue-1552.md", m.render_md(rec))
    assert m.cmd_ver(n=1552, qa=True) == 0
    out = capsys.readouterr().out
    assert "Plan de QA en producción" in out and "entrar con la cuenta de QA" in out and "### Causa" not in out
    po = m.a_po(rec["final"])
    assert po["decision"] == "listo" and "### Criterios de aceptación" in po["spec"] and po["ui"] is True
    assert m.a_po(m.normalizar(spec(dec="ya_resuelto", evidencia="PR #12"))[0])["decision"] == "duplicado"


def test_texto_sin_issue(m, monkeypatch, capsys):
    opus, *_ = motores(m, monkeypatch, Motor(spec()), Motor(spec()), Motor(fusionada()))
    assert m.cmd_texto("Que el admin pueda exportar contactos", app="conversations") == 0
    assert "conversations" in opus.llamadas[0]["tarea"] and "Pedido (sin issue)" in opus.llamadas[0]["tarea"]
    assert list(m.DIR.glob("texto-*.md")) and m.MARCA not in capsys.readouterr().out
