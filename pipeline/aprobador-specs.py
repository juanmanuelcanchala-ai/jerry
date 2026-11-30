#!/usr/bin/env python3
"""Aprobador de specs (16-oct, Juan: "ve tú aprobando los specs apenas vaya terminando para que yo no sea el cuello de botella").
Corre cada 5 min (timer fischer-aprobador). Por cada spec del PO:
- status "aprobar": Claude revisa la spec. Si la aprueba, marca auto_ok y avisa en el hilo; pedidos-watch crea las tareas igual que
  con el ✅ de Juan. Si necesita a una persona (decisión de negocio que nadie tomó), menciona a Juan y no la aprueba.
- status "aclarar": contesta las preguntas que tienen respuesta razonable desde el código, el roadmap o la conversación; la nota vuelve
  al PO (mismo camino que una respuesta de Juan en el hilo). Lo que no puede contestar se lo deja a Juan.
Los PRs siguen siendo borradores con revisión humana antes de mergear; el ❌ o una respuesta de Juan en el hilo siguen mandando.
Apagar: touch ~/pipeline/state/aprobador-off."""
import importlib.util, json, re, sys, time, fcntl
from pathlib import Path

HOME = Path.home()
ST = HOME / "pipeline" / "state"
if (ST / "aprobador-off").exists() or ((ST / "stop-all").exists() and not (ST / "solo-pedidos").exists()):
    sys.exit(0)
lockf = open(ST / "aprobador.lock", "w")
try:
    fcntl.flock(lockf, fcntl.LOCK_EX | fcntl.LOCK_NB)   # una pasada a la vez (una revisión puede tardar varios minutos)
except BlockingIOError:
    sys.exit(0)
sys.path.insert(0, str(HOME / ".hermes" / "scripts"))
sp_ = importlib.util.spec_from_file_location("kr", str(HOME / ".hermes" / "scripts" / "kiro-runner.py"))
kr = importlib.util.module_from_spec(sp_); sp_.loader.exec_module(kr)
fd = kr.fd
# 17-nov (plan v3 §2.4, C3): las apps cortadas al monorepo. Sin el módulo, toda regla cortada (CORTADAS_SIN_AM) queda en pausa.
try:
    import apps_mono as am
except Exception:
    am = None
CORTADAS_SIN_AM = {"accounts", "conversations", "communities", "super-agents", "nova", "stats", "wha-link", "wapi-go",
                   "webhook-service", "frontend-library", "platform-gate", "wapi-gateway"}   # = apps_mono.RESPALDO (las 12 cortadas desde el PR #310; revisión 17-nov)


def _regla(x):
    if am is not None:
        try:
            return am.regla_spec(x)
        except Exception:
            pass
    if x.get("regla"):
        return x["regla"]
    if x.get("repo") == "Funnelchat" and x.get("app"):
        return {"whalinks": "wha-link"}.get(x["app"], x["app"])
    return x.get("repo")


def regla_en_pausa(s):
    """17-nov (plan v3 §2.4): la regla cortada sin la entrada del monorepo abierta (state/mono-entrada-<app>) que toca esta spec
    (la de la issue o la de alguna tarea de la feature), o None. Una spec así no se evalúa en «aprobar»: aprobada saldría
    igual a pausada_mono (pedidos-watch), así que no se gasta cupo y la decide Juan (en el piloto, con ✅)."""
    reglas = [_regla(t) for t in s.get("tareas") or []] if s.get("tipo") == "feature" else [_regla(s)]
    for r in reglas:
        try:
            cortada = am.cortada(r) if am is not None else r in CORTADAS_SIN_AM
            if cortada and not (am is not None and am.entrada_abierta(r)):
                return r
        except Exception:
            return r
    return None

PROMPT_APROBAR = """Eres el APROBADOR DE SPECS de Funnelchat: decides en nombre de Juan (CTO) si una spec del Product Owner se programa.
Directorio actual: copias de solo lectura de los repos (~/repos/ro/<repo>); compara contra origin/main si hace falta verificar algo.
Aprueba si la spec es concreta, coherente con el pedido original y con el código, y sus criterios se pueden verificar. No exijas
perfección: los PRs salen en borrador y una persona los revisa antes de mergear. Corregir detalles chicos no es motivo para frenar.
Pide a Juan ("humano") SOLO si la spec toma una decisión de negocio que nadie tomó: precios o cobros nuevos, límites de planes
(también crear o activar un tope por plan aunque arranque «sin límite», o cambiar qué incluye cada plan: 19-oct, #2411 y #2457),
borrar o exponer datos de clientes, temas legales o de cumplimiento, contradice el roadmap o una decisión anterior, o el alcance
es enorme (más de 5 tareas) o contradictorio. Si hay un detalle a corregir que no requiere a Juan, apruébala y dilo en "ajustes".
PEDIDO ORIGINAL:
{pedido}
SPEC DEL PO:
{spec}
TAREAS:
{tareas}{contexto}
Responde SOLO con un JSON: {{"decision": "aprobar|humano", "motivo": "1-2 frases", "ajustes": "lo que el programador debe tener en
cuenta además de la spec, o vacío"}}"""

PROMPT_ACLARAR = """Eres el APROBADOR DE SPECS de Funnelchat y respondes en nombre de Juan (CTO) las preguntas que el Product Owner le
hizo sobre una spec. Directorio actual: copias de solo lectura de los repos (~/repos/ro/<repo>); usa el código (origin/main), el
pedido y su contexto para responder. Responde con la opción más razonable y conservadora (la que mantiene el comportamiento actual,
el alcance más chico y el estilo de lo que ya existe), y di por qué. NO respondas (déjala para Juan) si la pregunta es una decisión
de negocio: precios o cobros, límites de planes (también crear un tope por plan o cambiar qué incluye cada plan), borrar/exponer
datos de clientes, legales, o prioridades entre equipos.
PEDIDO ORIGINAL:
{pedido}
SPEC ACTUAL DEL PO (puede estar vacía):
{spec}
PREGUNTAS DEL PO:
{preguntas}{contexto}
Responde SOLO con un JSON: {{"respuestas": [{{"pregunta": "...", "respuesta": "...", "por_que": "..."}}],
"para_juan": ["preguntas que solo Juan puede decidir (texto corto)"]}}"""


def preguntas_de(s):
    """26-nov (Jerry sin Discord): las preguntas del PO salen de specs.json (campo «preguntas», el mismo texto que el PO publica
    como «Preguntas:») y solo si no están, del hilo de Discord (sin la bandera; con un hilo local api devuelve [])."""
    if s.get("preguntas"):
        fmt = getattr(kr, "_fmt_pregunta", lambda i, q: f"{i}. {q}")
        return "Preguntas:\n" + "\n".join(fmt(i, q) for i, q in enumerate(s["preguntas"], 1))
    return preguntas_del_hilo(s.get("thread"))


def preguntas_del_hilo(th):
    if not th:
        return ""
    msgs = fd.api("GET", f"/channels/{th}/messages?limit=50")
    for m in sorted(msgs, key=lambda m: int(m["id"]), reverse=True):
        c = m.get("content") or ""
        if m["author"].get("bot") and c.startswith("Preguntas:"):
            return c
    return ""


def respuesta_dm_sin_juan(s):
    """16-nov (B104): la bandeja de DMs (dm_bandeja.py) deja dm_autor.sin_juan cuando el autor del issue, que no es Juan,
    respondió por DM las preguntas del PO; pedidos-watch lo quita cuando Juan escribe en el hilo después. Mientras esté, una
    versión en «aprobar» no se aprueba sola: el PO lee las notas como «NOTAS DE JUAN» y pudo tomar con esa respuesta
    decisiones que eran de Juan. Devuelve el motivo para dejársela a Juan, o ""."""
    da = s.get("dm_autor") if isinstance(s.get("dm_autor"), dict) else {}
    if not da.get("sin_juan"):
        return ""
    return (f"esta versión usa la respuesta por DM de {da.get('por') or 'el autor del issue'} (no es Juan) a las preguntas "
            f"de la v{da.get('version') or '?'}")


def revisar(k, s, ap):
    wt = str(HOME / "repos" / "ro")
    # 14-nov (Juan: «completo para el issue»): con alcance completo (hoy fun-api) el pedido y la spec entran hasta 30.000
    # caracteres (antes 9.000 y 6.000: el aprobador comparaba la spec contra un issue cortado) y el contexto del repo para el
    # aprobador (~/pipeline/contexto/<repo>.md y <repo>.aprobador.md) va justo antes de «Responde SOLO con un JSON». El interruptor
    # y el contexto son los del runner; getattr por si el runner instalado todavía es el de antes: entonces todo queda como estaba.
    # Solo issues, como po_flow en el runner (revisión del 14-nov): una feature con repo «fun-api» (sentry:inv-…, con tareas de
    # communities) no es un issue de fun-api y sigue con los topes y el prompt de siempre.
    repo = s.get("repo")
    completo = s.get("tipo") != "feature" and bool(getattr(kr, "alcance_completo", lambda r: False)(repo))
    contexto = (getattr(kr, "contexto_repo", lambda r, rol: "")(repo, "aprobador") or "") if completo else ""
    pedido = (s.get("body") or "")[:30000 if completo else 9000]
    if s["status"] == "aprobar" and respuesta_dm_sin_juan(s):
        motivo = respuesta_dm_sin_juan(s)
        fd.post(s["thread"], f"Esta la dejo para Juan: {motivo}. Juan: ✅ en el mensaje del PO la programa, ❌ la descarta, o "
                             "respóndeme acá.", mention=ap)
        kr.traza("aprobador", "juan", "spec para Juan (respuesta por DM)", spec=k)
        return {"eval": "humano", "auto_motivo": motivo[:300]}
    if s["status"] == "aprobar":
        tareas = "\n".join(f"- [{t.get('repo')}] {t.get('titulo')}" for t in (s.get("tareas") or [])) or "(una sola tarea)"
        d, raw = kr.agente_json(lambda p: kr.analista(wt, p),
                                PROMPT_APROBAR.format(pedido=pedido, spec=(s.get("spec") or "")[:30000 if completo else 9000],
                                                      tareas=tareas, contexto=contexto),
                                ("decision", "motivo"), lambda d: "" if d.get("decision") in ("aprobar", "humano") else "decision: aprobar|humano")
        if d is None:
            return {"eval": "error"}
        if d["decision"] == "aprobar":
            nota = f"\n_Para el programador:_ {d['ajustes'][:600]}" if (d.get("ajustes") or "").strip() else ""
            fd.post(s["thread"], f"✅ **Aprobada por el aprobador de specs** (en nombre de Juan): {d['motivo'][:400]}{nota}\n"
                                 "Juan: ❌ la cancela (archivo sus tareas).")
            kr.traza("aprobador", "programador", "spec aprobada", spec=k)
            return {"eval": "aprobada", "auto_ok": True, "auto_motivo": d["motivo"][:300],
                    **({"ajustes_aprobador": d["ajustes"][:1500]} if (d.get("ajustes") or "").strip() else {})}
        fd.post(s["thread"], f"Esta la dejo para Juan: {d['motivo'][:500]}", mention=ap)
        kr.traza("aprobador", "juan", "spec para Juan", spec=k)
        return {"eval": "humano", "auto_motivo": d["motivo"][:300]}
    # aclarar
    preg = preguntas_de(s)
    if not preg:
        return {"eval": "sin_preguntas"}
    d, raw = kr.agente_json(lambda p: kr.analista(wt, p),
                            PROMPT_ACLARAR.format(pedido=pedido, spec=(s.get("spec") or "(vacía)")[:30000 if completo else 6000],
                                                  preguntas=preg[:4000], contexto=contexto),
                            ("respuestas",), lambda d: "" if isinstance(d.get("respuestas"), list) else "respuestas debe ser lista")
    if d is None:
        return {"eval": "error"}
    resp = [r for r in d["respuestas"] if (r.get("respuesta") or "").strip()]
    para_juan = [p for p in d.get("para_juan") or [] if str(p).strip()]
    if para_juan:
        fd.post(s["thread"], "Estas preguntas son de Juan (decisión de negocio):\n" + "\n".join(f"- {p}" for p in para_juan[:6]), mention=ap)
    if not resp or para_juan:
        # si queda algo que solo Juan decide, no se rehace la spec a medias: las respuestas quedan como sugerencia
        if resp:
            fd.post(s["thread"], "Mi sugerencia para el resto:\n" + "\n".join(f"- {r['pregunta'][:120]} → {r['respuesta'][:300]}" for r in resp[:8]))
        return {"eval": "aclarar_juan"}
    nota = "Respuestas del aprobador de specs (en nombre de Juan):\n" + "\n".join(
        f"- {r['pregunta'][:200]} → {r['respuesta'][:500]} ({r.get('por_que', '')[:200]})" for r in resp[:10])
    fd.post(s["thread"], nota + "\n\nVuelve al PO con estas respuestas. Juan: si alguna no te sirve, respóndeme acá.")
    kr.traza("aprobador", "po", "preguntas respondidas", spec=k)
    return {"eval": "respondida", "nota_aprobador": nota}


def main():
    sp = fd.leer("specs")
    ap = sp.get("approver")
    pend = [(k, s) for k, s in (sp.get("specs") or {}).items()
            if s.get("status") in ("aprobar", "aclarar") and s.get("thread") and not k.startswith("req:")   # #requerimientos: decide Juan
            and s.get("aprobador_visto") != f"{s.get('status')}:{s.get('version')}"
            and not (s.get("status") == "aprobar" and regla_en_pausa(s))]   # 17-nov (plan v3 §2.4): «aclarar» sigue igual
    for k, s in pend[:4]:   # tope por pasada
        try:
            r = revisar(k, s, ap)
        except Exception as e:
            r = {"eval": "error", "error": str(e)[:200]}
        with fd.estado("specs") as st:
            cur = st["specs"].get(k) or {}
            if cur.get("status") != s["status"] or cur.get("version") != s.get("version"):
                continue   # Juan o el PO la movieron mientras se revisaba: no se pisa
            if r.get("eval") == "error":
                cur["aprobador_errores"] = int(cur.get("aprobador_errores") or 0) + 1
                if cur["aprobador_errores"] < 3:
                    continue   # se reintenta en la próxima pasada
            cur["aprobador_visto"] = f"{s['status']}:{s.get('version')}"
            cur["aprobador"] = r.get("eval")
            if r.get("auto_ok"):
                cur["auto_ok"] = True
                cur["auto_motivo"] = r.get("auto_motivo")
                if r.get("ajustes_aprobador"):
                    cur["ajustes_aprobador"] = r["ajustes_aprobador"]
            if r.get("nota_aprobador"):   # mismo camino que una respuesta de Juan en el hilo: vuelve al PO
                cur.setdefault("notas", []).append(r["nota_aprobador"])
                cur["vuelve_al_po"] = True
        print(f"{k}: {r.get('eval')}")


if __name__ == "__main__":
    main()
