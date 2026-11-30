"""26-nov: un reporte de otra parte de FunnelChat que no está en la lista blanca de la bandeja es un encargo, no un caso para
Juan. El caso: en el grupo de errores, soporte le pidió a Jerry «¿puedes revisar a qué se debe el error de la creación de la
campaña desde la sección de Ads…?» (Meta: «Unsupported post request. Object with ID 'act_…' does not exist…»). Ads no está en
«destinos», el clasificador dijo repo "otro" y la bandeja contestó «Ya lo vi… Listo, ya lo anoté» y se lo pasó a Juan
(repo_fuera). Juan: «Jerry tiene que tener acceso a todos los repos que le pidan para poder desbloquear al equipo».
Lo de WhatsApp a nivel servidor (wapi, wapi-go, wapi-gateway, fun-api: "otro") sigue yendo a Juan.

    ~/pipeline/pruebas/correr.sh <dm_bandeja.py> <test_wa_grupos_fuera.py> -- test_wa_grupos_fuera.py
"""
import json

import pytest

import dm_bandeja as db
from test_dm_bandeja import e, ctx, leer, C_JUAN  # noqa: F401 (e es un fixture)
from test_wa_bandeja import w  # noqa: F401 (w es un fixture)
from test_wa_grupos import g, GT, GE, LAURA_LID, J_ANONIMO, REPORTE, _ciclo, _est, _enviados_grupo  # noqa: F401
from test_encargos_dm import enc, _opt  # noqa: F401 (enc es un fixture)

ADS = "Jerry puedes revisar a qué se debe el error de la creación de la campaña desde la sección de Ads del usuario"
ERROR_ADS = {**REPORTE, "repo": "otro_producto", "tipo": "bug", "criticidad": "medio",
             "titulo": "Ads: falla al crear la campaña, objeto act inexistente o sin permisos",
             "cuerpo": {"que_pasa": "Laura reportó: «error de la creación de la campaña desde la sección de Ads». Meta dice "
                                    "«Unsupported post request. Object with ID 'act_…' does not exist».",
                        "que_tiene_que_pasar": "La campaña se crea.", "contexto": "Ads."},
             "respuesta": "Reviso el error al crear la campaña en Ads"}


@pytest.fixture(autouse=True)
def _juan_por_discord(monkeypatch):
    monkeypatch.setattr(db, "juan_por_discord", lambda: True)


@pytest.fixture
def f(g, enc):
    g.enc = enc
    return g


def _casos(f):
    return list((_est(f).get("casos") or {}).values())


def test_el_error_de_otro_producto_es_un_encargo_que_se_contesta_en_el_grupo(f):
    m = f.msg(LAURA_LID, ADS, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = ERROR_ADS
    out = _ciclo()
    ent = f.mod.entrada()
    assert "otro_producto" in ent["destinos"] and "Insights" in ent["destinos"]["otro_producto"]
    assert "Ads" not in ent["destinos"]["otro_producto"] and {"pay", "ads"} <= set(ent["destinos"])   # 27-nov: al monorepo
    assert '"otro_producto"' in f.mod.llamadas[0][1]["reglas"]
    [a] = f.enc()
    assert a[0] == "nuevo" and "--de-juan" not in a and "--operador" not in a
    assert _opt(a, "--para") == f"wa:{GT}" and _opt(a, "--cita") == m["MsgID"] and _opt(a, "--cita-de") == LAURA_LID
    assert _opt(a, "--titulo") == "Ads: falla al crear la campaña, objeto act inexistente o sin permisos"
    t = _opt(a, "--texto")
    assert "Reporte de otra parte de FunnelChat, que no está en la lista de repos de la bandeja" in t
    assert "Unsupported post request" in t and "arréglalo si es de código" in t
    assert "~/repos/CATALOGO.md" in t and "funnelchat-backups" in t and "arréglalo con un PR en ese repo" in t
    assert "«para_alexa»" in t and "«para_juan»" in t and "Es una pregunta" not in t
    assert [x["texto"] for x in _enviados_grupo(f)] == ["👀 Ya lo reviso, Laura: lo averiguo y te contesto por acá."]
    assert not f.gh.issues and not f.e.posts(C_JUAN)   # ni issue ni DM a Juan
    [caso] = _casos(f)
    assert caso["dec"]["accion"] == "encargo" and caso["dec"]["convertido"] == "reporte_fuera"
    assert caso["estado"] == "hecho" and caso["pasos"] == ["encargo", "aviso"]
    assert any("encargo 1117-000000-falso para Laura" in x for x in out)


@pytest.mark.parametrize("repo", ["insights", "Funnelchat20/insights", "api-edge"])
def test_un_repo_fuera_de_la_lista_tambien_sin_nombrar_a_jerry_en_un_grupo_de_reportes(f, repo):
    f.msg(LAURA_LID, "No carga el panel de Ads desde ayer", chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = {**ERROR_ADS, "repo": repo}
    _ciclo()
    [a] = f.enc()
    assert f"Reporte de «{repo}»" in _opt(a, "--texto")
    assert _casos(f)[0]["dec"]["repo_pedido"] == repo and not f.e.posts(C_JUAN)


@pytest.mark.parametrize("cambio", [
    {"repo": "otro"},                                                        # WhatsApp a nivel servidor o no es de FunnelChat
    {"repo": "wapi-go"}, {"repo": "wapi-gateway"}, {"repo": "Funnelchat20/wapi"},
    {"titulo": "Ads: los números de wapi-go se desconectan al crear la campaña"},   # lo prohibido en el título
    {"cuerpo": {**ERROR_ADS["cuerpo"], "contexto": "Puede ser del wa-gateway."}},  # o en el cuerpo
    {"repo": "fun-api", "titulo": "FUN API: se desconecta y wapi-go también"},     # FUN API que nombra wapi: a Juan
])
def test_lo_de_whatsapp_a_nivel_servidor_sigue_yendo_a_juan(f, cambio):
    f.msg(LAURA_LID, ADS, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = {**ERROR_ADS, **cambio}
    _ciclo()
    [caso] = _casos(f)
    assert caso["dec"]["accion"] == "pasar_a_juan" and caso["dec"]["por"] == "repo_fuera"
    assert not f.enc() and f.e.posts(C_JUAN)
    assert [x["texto"] for x in _enviados_grupo(f)] == ["👀 Ya lo vi, Laura. Listo, ya lo anoté."]


def test_sin_ficha_va_a_juan(f):
    f.msg(J_ANONIMO, ADS, chat=GT, nombre="Laura Asesora de Funnelchat", hace_s=400)
    f.mod.defecto = ERROR_ADS
    _ciclo()
    [caso] = _casos(f)
    assert caso["dec"]["por"] == "repo_fuera" and not f.enc()


@pytest.mark.parametrize("interruptor", ["wa-grupos-fuera-off", "wa-grupos-encargos-off", "encargos-off"])
def test_interruptores(f, interruptor):
    (f.e.st / interruptor).touch()
    f.msg(LAURA_LID, ADS, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = ERROR_ADS
    _ciclo()
    [caso] = _casos(f)
    assert caso["dec"]["accion"] == "pasar_a_juan" and caso["dec"]["por"] == "repo_fuera" and not f.enc()


def test_normalizar_en_un_grupo_de_menciones_solo_si_nombran_a_jerry(f):
    cfg = db.wg_config()
    base = {"grupo": GE, "conocido": True, "modo": "menciones"}
    assert db._wg_normalizar(ERROR_ADS, cfg, {**base, "nombra_jerry": False})["por"] == "repo_fuera"
    d = db._wg_normalizar(ERROR_ADS, cfg, {**base, "nombra_jerry": True})
    assert d["accion"] == "encargo" and d["texto"] == "" and d["repo_pedido"] == "otro_producto"
    assert len(d["titulo"]) <= db.ENCARGO_TITULO_MAX and len(d["encargo"]) <= db.ENCARGO_MAX
    assert "criticidad" not in d
    assert db._wg_normalizar({**ERROR_ADS, "criticidad": "alto"}, cfg, {**base, "nombra_jerry": True})["criticidad"] == "alto"
    # una mejora: averiguar si se puede hacer, no «arreglar»
    m = db._wg_normalizar({**ERROR_ADS, "tipo": "mejora"}, cfg, {**base, "nombra_jerry": True})
    assert "si se puede hacer" in m["encargo"] and "arréglalo" not in m["encargo"]
    # "otro_producto" nunca es un destino de la lista blanca
    assert db._wg_destino(cfg, "otro_producto") is None


@pytest.mark.parametrize("app,titulo", [("ads", "Falla al crear la campaña: objeto act inexistente"),
                                        ("pay", "El cupón no se aplica en el checkout")])
def test_pay_y_ads_son_issues_del_monorepo_con_su_app(f, app, titulo):
    # 27-nov: pay (#1446) y ads (#1473) pasaron al monorepo: su reporte es un issue app:<app> con promesa, como los demás
    f.gh.labels["Funnelchat20/Funnelchat"].append(f"app:{app}")   # en GitHub existen las dos (27-nov)
    f.msg(LAURA_LID, ADS, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = {**ERROR_ADS, "repo": app, "titulo": titulo}
    _ciclo()
    [iss] = f.gh.creadas("Funnelchat20/Funnelchat")
    assert iss["title"] == f"[{app}] {titulo}" and f"app:{app}" in iss["labels"]
    assert not f.enc() and not f.e.posts(C_JUAN)


# ---------------------------------------------------------------- 30-nov: FUN API
FUNAPI = {**REPORTE, "repo": "fun-api", "tipo": "bug", "criticidad": "alto",
          "titulo": "Instancias de FUN API con desconexiones frecuentes",
          "cuerpo": {"que_pasa": "Laura reportó: «las instancias de fun api siguen presentando inconsistencias en la conexión». "
                                 "«esto solo pasa en fun api, cuando cambiamos a otro proveedor deja de presentar inconsistencias»",
                     "que_tiene_que_pasar": "La instancia se mantiene conectada.", "contexto": "Historial de desconexiones."},
          "respuesta": "Reviso las desconexiones de las instancias de FUN API"}
FUNAPI_MSG = "Buen día, Jerry: las instancias de fun api siguen presentando inconsistencias en la conexión"


@pytest.mark.parametrize("repo", ["fun-api", "Funnelchat20/fun-api", "FunAPI"])
def test_un_reporte_de_fun_api_es_un_encargo_con_caso_tecnico_para_guilherme(f, repo):
    m = f.msg(LAURA_LID, FUNAPI_MSG, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = {**FUNAPI, "repo": repo}
    _ciclo()
    ent = f.mod.entrada()
    assert "fun-api" in ent["destinos"] and "FUN API" in ent["destinos"]["fun-api"]
    assert "fun-api" not in ent["destinos"]["otro"] and "wapi" in ent["destinos"]["otro"]
    assert '"fun-api" si es de la conexión o los envíos de una instancia de FUN API' in f.mod.llamadas[0][1]["reglas"]
    [a] = f.enc()
    assert a[0] == "nuevo" and _opt(a, "--para") == f"wa:{GT}" and _opt(a, "--cita") == m["MsgID"]
    t = _opt(a, "--texto")
    assert "Reporte de FUN API (el proveedor de WhatsApp QR; su código es Funnelchat20/fun-api)" in t
    assert "abre el caso técnico para Guilherme" in t and "gh issue create -R Funnelchat20/fun-api" in t
    assert "~/repos/ro/fun-api" in t and "~/pipeline/contexto/fun-api.md" in t and "fun-api#451" in t
    assert "no publiques código (ni ramas ni PRs)" in t and "/disconnect" in t
    assert "no está en la lista de repos de la bandeja" not in t   # no es el texto de «otro producto»
    assert [x["texto"] for x in _enviados_grupo(f)] == ["👀 Ya lo reviso, Laura: lo averiguo y te contesto por acá."]
    assert not f.gh.issues and not f.e.posts(C_JUAN)
    [caso] = _casos(f)
    assert caso["dec"]["accion"] == "encargo" and caso["dec"]["repo_pedido"] == "fun-api" and caso["dec"]["funapi"] is True


def test_fun_api_con_el_interruptor_vuelve_a_juan(f):
    (f.e.st / "wa-grupos-funapi-off").touch()
    f.msg(LAURA_LID, FUNAPI_MSG, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = FUNAPI
    _ciclo()
    [caso] = _casos(f)
    assert caso["dec"]["accion"] == "pasar_a_juan" and caso["dec"]["por"] == "repo_fuera" and not f.enc()


def test_otro_producto_que_nombra_fun_api_ya_no_va_a_juan(f):
    f.msg(LAURA_LID, ADS, chat=GT, nombre="Laura Alba", hace_s=400)
    f.mod.defecto = {**ERROR_ADS, "cuerpo": {**ERROR_ADS["cuerpo"], "contexto": "La cuenta usa fun-api (whatsmeow)."}}
    _ciclo()
    [a] = f.enc()
    assert "Reporte de otra parte de FunnelChat" in _opt(a, "--texto") and not f.e.posts(C_JUAN)
    assert "funapi" not in _casos(f)[0]["dec"]


def test_normalizar_fun_api_y_otro_siguen_sin_destino(f):
    cfg = db.wg_config()
    base = {"grupo": GT, "conocido": True, "modo": "reportes"}
    d = db._wg_normalizar(FUNAPI, cfg, base)
    assert d["accion"] == "encargo" and d["funapi"] is True and d["criticidad"] == "alto"
    assert "abre el caso técnico para Guilherme" in d["encargo"]
    assert db._wg_destino(cfg, "fun-api") is None   # nunca issue automática en fun-api
    assert db._wg_normalizar({**FUNAPI, "repo": "otro"}, cfg, base)["por"] == "repo_fuera"
    assert db._wg_normalizar(FUNAPI, cfg, {**base, "conocido": False})["por"] == "repo_fuera"   # sin ficha, a Juan
