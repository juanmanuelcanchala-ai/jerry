#!/usr/bin/env python3
"""Informe de un lote de la flota: lotes/<lote>/INFORME.md a partir de lo recogido de cada máquina.

    python3 informe.py <carpeta del lote>

Los JSON vienen de agentes: cualquier campo puede faltar, ser null o tener otro tipo. Nada de eso debe tumbar
el informe; una tarea que no se puede leer sale con una fila de error.
"""
import json
import sys
from datetime import datetime, timezone
from pathlib import Path


def leer(p):
    try:
        x = json.loads(Path(p).read_text(encoding='utf-8'))
        return x if isinstance(x, dict) else None
    except Exception:
        return None


def lista(x):
    if x is None or x is False or x == '' or x == 0:
        return []
    return x if isinstance(x, list) else [x]


def texto(x, n=None):
    s = x if isinstance(x, str) else ('' if x is None else json.dumps(x, ensure_ascii=False))
    return s[:n] if n else s


def obj(x):
    return x if isinstance(x, dict) else {}


def minutos(e):
    try:
        ini = datetime.fromisoformat(str(e['inicio']).replace('Z', '+00:00'))
        fin = datetime.fromisoformat(str(e['fin']).replace('Z', '+00:00')) if e.get('fin') else datetime.now(timezone.utc)
        return round((fin - ini).total_seconds() / 60)
    except Exception:
        return None


def celda(x):
    return texto(x).replace('|', '\\|').replace('\n', ' ') if x not in (None, '') else '—'


def alertas(ch, res, v):
    a = []
    for k, txt in [('migraciones_editadas', 'edita migraciones existentes'), ('commits_con_coautor', 'commits con coautor'),
                   ('cambios_sin_commit', 'cambios sin commit'), ('archivos_sensibles', 'archivos sensibles'),
                   ('tests_borrados', 'borra o renombra tests'),
                   ('fuera_de_la_app', 'toca fuera de la app (¿publicar un paquete o desplegar otra app?)')]:
        if isinstance(ch.get(k), list) and ch.get(k):
            a.append(f"{txt}: {', '.join(map(texto, ch[k]))[:300]}")
    for k, txt in [('en_main', 'commits en main'), ('rama_distinta', f"quedó en la rama {texto(ch.get('rama'))}"),
                   ('resuelto_sin_commits', 'dice resuelto pero no hay commits')]:
        if ch.get(k) is True:
            a.append(txt)
    if isinstance(ch.get('commits_fuera_de_la_rama'), int) and ch['commits_fuera_de_la_rama'] > 0:
        a.append(f"{ch['commits_fuera_de_la_rama']} commit(s) quedaron fuera de la rama (ver commits-fuera-de-la-rama-r*.patch)")
    if ch.get('rama') == '':
        a.append('el repo quedó con HEAD separado')
    if lista(ch.get('migraciones_nuevas')):
        a.append(f"migraciones nuevas (revisar a mano): {', '.join(map(texto, lista(ch['migraciones_nuevas'])))}")
    if res.get('requiere_migracion') is True:
        a.append('requiere migración')
    if res.get('front_sin_verificar') is True:
        a.append('front sin verificar')
    if v:
        if v.get('tests_pasan') is False:
            a.append('el verificador dice que los tests no pasan')
        if v.get('test_falla_sin_arreglo') in ('no', 'no_probado'):
            a.append(f"test sin arreglo: {v.get('test_falla_sin_arreglo')}")
        if isinstance(v.get('rojos_nuevos'), list) and v.get('rojos_nuevos'):
            a.append(f"rojos nuevos: {', '.join(map(texto, lista(v.get('rojos_nuevos'))))[:300]}")
    return a


def tarea(d, t):
    i = texto(t.get('id'))
    r = d / i / 'recogido'
    e = leer(r / 'estado.json') or leer(d / i / 'estado.json') or {}
    res = leer(r / 'entrega' / 'resultado.json') or {}
    ch = leer(r / 'entrega' / 'chequeos.json') or {}

    def num(p):
        x = p.stem.split('-')[-1]
        return int(x) if x.isdigit() else 0
    vs = sorted((r / 'entrega').glob('veredicto-*.json'), key=num)
    v = leer(vs[-1]) if vs else None
    costo = e.get('costo_usd') if isinstance(e.get('costo_usd'), (int, float)) else 0
    cuentas = [texto(c).split('@')[0] for c in lista(e.get('cuentas'))]
    ver = texto((v or {}).get('veredicto')) or ('—' if not e else 'sin verificar')
    est = texto(res.get('estado')) or texto(e.get('fase')) or 'sin datos'
    commits = ch.get('commits')
    fila = (f"| {celda(i)} | {celda(t.get('issue'))} | {celda(est)} | {celda(ver)} | {celda(e.get('ronda'))} | "
            f"{celda(commits)} | {celda(minutos(e) if e.get('inicio') else None)} | {costo:.2f} | {celda(', '.join(cuentas))} |")
    s = [f"## {i}{' · issue #' + texto(t.get('issue')) if t.get('issue') else ''}", '']
    s.append(f"- Fase: `{texto(e.get('fase')) or '—'}` · resultado: **{est}** · veredicto: **{ver}** · máquina `{texto(e.get('agente')) or '—'}`")
    if res.get('resumen'):
        s.append(f"- Qué se hizo: {texto(res['resumen'])}")
    if res.get('causa_raiz'):
        s.append(f"- Causa raíz: {texto(res['causa_raiz'])}")
    pe = obj(res.get('pr_existente'))
    if pe.get('numero'):
        s.append(f"- PR existente #{texto(pe['numero'])}: {texto(pe.get('evaluacion'))}")
    if v and v.get('resumen'):
        s.append(f"- Verificador: {texto(v['resumen'])}")
    for p in ((v or {}).get('problemas') if isinstance((v or {}).get('problemas'), list) else [])[:8]:
        s.append(f"  - {texto(p)}")
    for a in alertas(ch, res, v):
        s.append(f"- ⚠ {a}")
    if lista(res.get('decisiones')):
        s.append('- Decisiones sin poder preguntar: ' + '; '.join(map(texto, lista(res['decisiones'])))[:600])
    if lista(res.get('hallazgos')):
        s.append('- Hallazgos fuera de alcance: ' + '; '.join(map(texto, lista(res['hallazgos'])))[:600])
    if res.get('notas_entorno'):
        s.append(f"- Entorno: {texto(res['notas_entorno'], 400)}")
    if e.get('aviso'):
        s.append(f"- ⚠ Aviso de la máquina: `{texto(e['aviso'])}`")
    if e.get('motivo') and texto(e.get('fase')).startswith('pausada'):
        s.append(f"- Pausada por `{texto(e['motivo'])}` (retomar: `flota reintentar {d.name} {i}`)")
    medios = [obj(x) for x in lista(res.get('medios'))]
    archivos_medios = sorted(p for p in (r / 'entrega' / 'medios').glob('*') if p.is_file()) if (r / 'entrega' / 'medios').is_dir() else []
    if medios or archivos_medios:
        s.append('- Evidencia visual: ' + '; '.join(
            [f"`{r / 'entrega' / texto(x.get('archivo'))}` ({texto(x.get('tipo'))}: {texto(x.get('que_muestra'))})" for x in medios if x.get('archivo')]
            or [f"`{p}`" for p in archivos_medios]))
    elif res.get('toca_front') is True:
        s.append('- ⚠ Toca el front y no trae evidencia visual (antes/después o video)')
    pat = r / 'entrega' / 'cambios.patch'
    if pat.exists() and pat.stat().st_size:
        s.append(f"- Parche: `{pat}` ({texto(commits)} commit(s), rama `{texto(ch.get('rama_esperada') or ch.get('rama'))}`) · informe del agente: `{r / 'entrega' / 'informe.md'}`")
    s.append('')
    return fila, '\n'.join(s), costo, cuentas, ver, est


def main():
    d = Path(sys.argv[1])
    lote = leer(d / 'lote.json') or {}
    filas, secciones = [], []
    tot = {'costo': 0.0, 'cuentas': set(), 'veredictos': {}, 'resultados': {}}
    for t in lista(lote.get('tareas')):
        t = obj(t)
        try:
            fila, sec, costo, cuentas, ver, est = tarea(d, t)
        except Exception as ex:  # una tarea ilegible no tumba el informe
            i = texto(t.get('id'))
            fila, sec, costo, cuentas, ver, est = (f"| {celda(i)} | — | error al leer | — | — | — | — | 0.00 | — |",
                                                   f"## {i}\n\n- ⚠ No pude leer lo recogido: {ex}\n", 0, [], 'error', 'error')
        filas.append(fila)
        secciones.append(sec)
        tot['costo'] += costo
        tot['cuentas'].update(cuentas)
        tot['veredictos'][ver] = tot['veredictos'].get(ver, 0) + 1
        tot['resultados'][est] = tot['resultados'].get(est, 0) + 1
    cab = [f"# Lote {texto(lote.get('lote')) or d.name} · {texto(lote.get('app')) or 'general'}", '',
           f"Generado {datetime.now().strftime('%d-%m-%Y %H:%M')}. {len(filas)} tareas · "
           f"costo de modelo informado por Claude Code: US$ {tot['costo']:.2f} (en cuentas de suscripción no se cobra; sirve para comparar) · "
           f"cuentas: {', '.join(sorted(tot['cuentas'])) or '—'}.", '',
           'Veredictos: ' + ', '.join(f"{k} {n}" for k, n in sorted(tot['veredictos'].items())) + '  ',
           'Resultados: ' + ', '.join(f"{k} {n}" for k, n in sorted(tot['resultados'].items())), '',
           '| Tarea | Issue | Resultado | Veredicto | Rondas | Commits | Min | US$ | Cuentas |',
           '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    (d / 'INFORME.md').write_text('\n'.join(cab + filas + [''] + secciones), encoding='utf-8')


if __name__ == '__main__':
    main()
