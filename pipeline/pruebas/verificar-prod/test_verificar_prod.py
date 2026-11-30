"""Pruebas de verificar-prod.py sin red (23-nov, vigilantes ciegos): gh, la API y los bundles de producción son falsos; la
copia de solo lectura es un repo git de verdad en una carpeta temporal.

PYTHONPATH=~/pipeline/pruebas/pylib python3 -m pytest -q test_verificar_prod.py
(VERIFICAR_PROD=<ruta> para probar otra copia del script; por defecto, la de esta carpeta o la de ~/pipeline)
"""
import importlib.util
import json
import os
import subprocess
import time
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
SCRIPT = Path(os.environ.get("VERIFICAR_PROD") or next((x for x in (AQUI / "verificar-prod.py", Path.home() / "pipeline" / "verificar-prod.py")
                                                 if x.exists()), AQUI / "verificar-prod.py"))
TEXTO = "Ya puedes exportar tus contactos desde el chat"
RUTA = "reportes/exportar-contactos"


def git(cwd, *a):
    env = {"PATH": "/usr/bin:/bin", "HOME": str(cwd), "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    return subprocess.run(["git", *a], cwd=cwd, env=env, capture_output=True, text=True, check=True).stdout.strip()


def repo_git(raiz, nombre, pref):
    """Un repo con un commit base y el merge del PR (agrega TEXTO al chat y RUTA al back), con las rutas de pref."""
    d = raiz / nombre
    (d / f"{pref}front/chat/src").mkdir(parents=True)
    (d / f"{pref}back/routes").mkdir(parents=True)
    (d / f"{pref}front/chat/src/x.ts").write_text('export const a = "Texto viejo que ya estaba";\n')
    (d / f"{pref}back/routes/api.php").write_text("<?php\nRoute::get('viejo', [A::class, 'x']);\n")
    git(d, "init", "-q", "-b", "main")
    git(d, "add", ".")
    git(d, "commit", "-q", "-m", "base")
    (d / f"{pref}front/chat/src/x.ts").write_text(f'export const a = "Texto viejo que ya estaba";\nexport const b = "{TEXTO}";\n')
    (d / f"{pref}back/routes/api.php").write_text(f"<?php\nRoute::get('viejo', [A::class, 'x']);\n"
                                                  f"Route::get('{RUTA}', [A::class, 'y']);\n")
    git(d, "commit", "-q", "-am", "pr")
    head = git(d, "rev-parse", "HEAD")
    diff = git(d, "diff", "HEAD^1", "HEAD")
    return head, diff


def iso(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


@pytest.fixture
def vp(tmp_path, monkeypatch):
    sp = importlib.util.spec_from_file_location("verificar_prod_prueba", str(SCRIPT))
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    ro, st = tmp_path / "ro", tmp_path / "state"
    ro.mkdir()
    st.mkdir()
    monkeypatch.setattr(m, "RO", ro)
    monkeypatch.setattr(m, "ST", st)
    monkeypatch.setattr(m, "EST_F", st / "verificar-prod.json")
    monkeypatch.setattr(m, "REG_F", st / "produccion.jsonl")
    monkeypatch.setattr(m, "AVISAR_BAJADA_F", st / "verificar-prod-avisar-bajada")
    monkeypatch.setattr(m, "bajadas_libreria", lambda *a: [])
    m.prs, m.avisos, m.bundles, m.pedidos = {}, [], [], []
    sh_real = m.sh

    def sh(*a, timeout=120):
        if a[0] == "gh":
            num = a[3]
            if a[1:3] == ("pr", "view"):
                return json.dumps(m.prs[num]["view"])
            if a[1:3] == ("pr", "diff"):
                return m.prs[num]["diff"]
            raise AssertionError(a)
        if a[0] == "git" and "fetch" in a:
            return ""
        return sh_real(*a, timeout=timeout)
    monkeypatch.setattr(m, "sh", sh)

    def bundle(url):
        m.bundles.append(url)
        return (f'var x="{TEXTO}";' if m.sirve_nuevo else "var x='nada';"), 12
    m.sirve_nuevo = True
    monkeypatch.setattr(m, "bundle", bundle)

    def get(url, limite=8_000_000, cuerpo=True):
        m.pedidos.append(url)
        return (401 if url.rstrip("/").endswith(RUTA) else 404), "", url
    monkeypatch.setattr(m, "get", get)
    monkeypatch.setattr(m, "ruta_completa", lambda repo, head, f, linea: RUTA if RUTA in linea else None)
    monkeypatch.setattr(m, "avisar", lambda texto: m.avisos.append(texto))
    return m


def pr_mono(vp, num="1040", merged_hace_h=2):
    head, diff = repo_git(vp.RO, "Funnelchat", "apps/conversations/")
    vp.prs[num] = {"view": {"mergeCommit": {"oid": head}, "mergedAt": iso(time.time() - merged_hace_h * 3600),
                            "files": [{"path": "apps/conversations/front/chat/src/x.ts"},
                                      {"path": "apps/conversations/back/routes/api.php"}]}, "diff": diff}
    return f"https://github.com/Funnelchat20/funnelchat/pull/{num}"   # en minúsculas, como llega


def test_copia_sin_distinguir_mayusculas(vp):
    (vp.RO / "Funnelchat").mkdir()
    (vp.RO / "conversations").mkdir()
    assert vp.copia("funnelchat") == "Funnelchat"
    assert vp.copia("Funnelchat") == "Funnelchat"
    assert vp.copia("conversations") == "conversations"
    assert vp.copia("nada") == "nada"


def test_apps_del_pr(vp):
    assert vp.apps_del_pr("Funnelchat", ["apps/nova/nova/frontend/a.ts", "apps/conversations/back/x.php", "README.md",
                                         "apps/x"]) == {"nova": "apps/nova/", "conversations": "apps/conversations/"}
    assert vp.apps_del_pr("conversations", ["front/chat/a.ts"]) == {"conversations": ""}


def test_monorepo_front_y_back_verificados(vp):
    res, det = vp.verificar({"pr": pr_mono(vp)})
    assert res == "verificado", det
    assert "chat-v2.funnelchat.app ya sirve" in det and "agent-chat-v2.funnelchat.app ya sirve" in det
    assert f"la ruta nueva /{RUTA}" in det or f"/api/{RUTA}" in det or RUTA in det
    assert sorted(vp.bundles) == ["https://agent-chat-v2.funnelchat.app/", "https://chat-v2.funnelchat.app/"]
    assert any(u.startswith("https://conversations-api.funnelchat.app/") for u in vp.pedidos)


def test_monorepo_front_que_no_aparece(vp):
    vp.sirve_nuevo = False
    res, det = vp.verificar({"pr": pr_mono(vp)})
    assert res == "no_aparece" and "ninguno de" in det


def test_repo_viejo_sigue_igual(vp):
    head, diff = repo_git(vp.RO, "conversations", "")
    vp.prs["2634"] = {"view": {"mergeCommit": {"oid": head}, "mergedAt": iso(time.time() - 3600), "files": []}, "diff": diff}
    res, det = vp.verificar({"pr": "https://github.com/Funnelchat20/conversations/pull/2634"})
    assert res == "verificado", det


def test_lo_mergeado_hace_mas_de_48_h_queda_antiguo_sin_mirar(vp):
    res, det = vp.verificar({"pr": pr_mono(vp, merged_hace_h=72)})
    assert res == "antiguo" and "antiguo, no verificado" in det
    assert vp.bundles == [] and vp.pedidos == []


def _evento(vp, url, hace_min=50):
    t = int(time.time() - hace_min * 60)
    vp.REG_F.write_text(json.dumps({"ts": t, "evento": "produccion", "pr": url, "titulo": "[x] algo", "repo": "Funnelchat"})
                        + "\n")
    vp.EST_F.write_text(json.dumps({"hechos": {}, "pendientes": {}, "desde": t - 60}))


def test_main_avisa_lo_reciente(vp):
    url = pr_mono(vp)
    _evento(vp, url)
    vp.main()
    assert len(vp.avisos) == 1 and vp.avisos[0].startswith("🔎")
    assert json.loads(vp.EST_F.read_text())["hechos"][url]["resultado"] == "verificado"


def test_main_no_avisa_lo_antiguo(vp):
    url = pr_mono(vp, merged_hace_h=96)   # p. ej. una promesa vieja que prod-mono anota recién ahora
    _evento(vp, url)
    vp.main()
    assert vp.avisos == []
    assert json.loads(vp.EST_F.read_text())["hechos"][url]["resultado"] == "antiguo"
    [ev] = [json.loads(l) for l in vp.REG_F.read_text().splitlines() if '"verificado"' in l]
    assert ev["resultado"] == "antiguo" and "no verificado" in ev["detalle"]


def test_ruta_sin_tramo_fijo_no_prueba_nada(vp, monkeypatch):
    """monorepo#970: el prefijo vive en otro archivo y la ruta queda «» o «{tagId}»: pedir la raíz de la API (200) no prueba
    que la ruta nueva exista."""
    (vp.RO / "Funnelchat").mkdir()
    f = "apps/conversations/back/routes/api/interop.php"
    vp.prs["970"] = {"view": {"mergeCommit": {"oid": "abc"}, "mergedAt": iso(time.time() - 3600), "files": [{"path": f}]},
                     "diff": f"--- a/{f}\n+++ b/{f}\n@@ -0,0 +1,2 @@\n+    Route::post('', [T::class, 'store']);\n"
                             "+    Route::put('{tagId}', [T::class, 'update']);\n"}
    monkeypatch.setattr(vp, "ruta_completa", lambda repo, head, f, linea: "" if "post(''" in linea else "{tagId}")
    monkeypatch.setattr(vp, "get", lambda url, limite=0, cuerpo=True: ((404 if "zz-fischer" in url else 200), "", url))
    res, det = vp.verificar({"pr": "https://github.com/Funnelchat20/funnelchat/pull/970"})
    assert res == "sin_superficie", det


def test_rutas_nuevas_no_cuenta_las_que_solo_cambian(vp):
    """monorepo#611: a una ruta que ya existía se le agrega un middleware; no es «nueva» (su prefijo vive en otro archivo y
    daba un 404 falso)."""
    f = "apps/conversations/back/routes/api/payments.php"
    archivos = {f: (["    Route::get('funnel', [S::class, 'funnel'])->middleware('throttle:reads')->middleware(L::class);",
                     "    Route::post('nueva', [S::class, 'x']);",
                     "    Route::get(PROBE.'/limit', fn () => 1);"],
                    ["    Route::get('funnel', [S::class, 'funnel'])->middleware('throttle:reads');"]),
                "apps/conversations/front/chat/x.ts": (["Route::get('no', x)"], [])}
    assert {l.split("(")[1][:8] for _, l in vp.rutas_nuevas(archivos)} == {"'nueva',", "PROBE.'/"}


def test_agujas_no_toma_comentarios(vp):
    """monorepo#946: las 3 «agujas» salían de comentarios (JSDoc) que el bundle minificado no trae: daba un ⚠️ falso."""
    repo_git(vp.RO, "Funnelchat", "apps/communities/")
    base = git(vp.RO / "Funnelchat", "rev-parse", "HEAD^1")
    archivos = {"apps/communities/front/src/A.tsx": ([
        "/** Body with the changes; only shown when `changeCount > 0`. */",
        ' * (`size="xs" fallback="initial"`) and the public campaign link.',
        '  // "Texto de un comentario de línea"',
        '  {/* "Texto de un comentario de JSX" */}',
        f'  const t = "{TEXTO}";'], [])}
    assert vp.agujas(archivos, "Funnelchat", base) == [TEXTO]


def test_agujas_comillas_vacias_no_emparejan_dos_literales(vp):
    """monorepo#774: en «idsKey === '' ? [] : idsKey.split(',')» la regex con mínimo 6 no consumía las comillas vacías y
    emparejaba la segunda de '' con la primera de ',': aguja «? [] : idsKey.split(» que el bundle minificado no trae (⚠️ falso)."""
    linea = "  const ids = idsKey === '' ? [] : idsKey.split(',');"
    assert [m[2] for m in vp.LITERAL_RE.finditer(linea)] == ["", ","]
    repo_git(vp.RO, "Funnelchat", "apps/conversations/")
    base = git(vp.RO / "Funnelchat", "rev-parse", "HEAD^1")
    archivos = {"apps/conversations/front/chat/src/B.tsx": ([linea, f"  const t = '{TEXTO}';"], [])}
    assert vp.agujas(archivos, "Funnelchat", base) == [TEXTO]


def test_front_sin_js_queda_sin_superficie(vp, monkeypatch):
    """monorepo#562: backoffice.funnelchat.io está detrás de Cloudflare Access: responde 200 sin ningún JS. No se miró nada:
    no es «ninguno de N textos» ni no_aparece (⚠️ y hallazgo falsos), queda sin_superficie con el motivo."""
    monkeypatch.setattr(vp, "bundle", lambda url: (vp.bundles.append(url), ("<html>login</html>", 0))[1])
    monkeypatch.setattr(vp, "APIS", {})
    res, det = vp.verificar({"pr": pr_mono(vp)})
    assert res == "sin_superficie", det
    assert "0 revisados" in det and "ninguno" not in det
    assert len(vp.bundles) == 2


def test_monorepo_solo_la_app_del_evento(vp):
    """El evento «produccion» confirma el deploy de una app: las demás apps que toque el PR pueden desplegarse más tarde."""
    url = pr_mono(vp)   # toca apps/conversations/
    res, det = vp.verificar({"pr": url, "app": "communities"})
    assert res == "sin_superficie", det
    assert vp.bundles == [] and vp.pedidos == []
    res, det = vp.verificar({"pr": url, "app": "conversations"})
    assert res == "verificado", det
