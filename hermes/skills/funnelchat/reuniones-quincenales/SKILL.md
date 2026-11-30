---
name: reuniones-quincenales
description: "Histórico de las reuniones de métricas quincenales del equipo de FunnelChat (28-jul a 17-nov-2026): cifras por dominio, hallazgos y compromisos de cada deck, y la serie de Nova por quincena. Cárgala para comparar el reporte semanal, o cualquier métrica de hoy, contra lo que se mostró antes."
version: 1.0.0
author: Juan Cano
metadata:
  hermes:
    tags: [funnelchat, metricas, reuniones, comparativas, reporte-semanal]
---

# Reuniones de métricas quincenales: histórico para comparar

Juan pidió el 24-nov-2026 que Jerry tenga los decks de las reuniones quincenales anteriores en su memoria, para hacer comparativas.

**Solo datos de producto y negocio, por dominio**, como en el reporte semanal: uso, costos, cobros, calidad, disponibilidad, issues y PRs.

- Juan decidió el 24-nov que el seguimiento de cada desarrollador «ya no aplica». Por eso se sacaron:
  - el cumplimiento de compromisos («4 de 5»);
  - tareas y tarjetas del roadmap, y su avance;
  - reuniones con clientes;
  - tipos de PR y commits;
  - trabajo interno y lo que generó Jerry.
- No los uses ni los pidas en comparativas.

Úsala cuando:

- armes o comentes el reporte semanal por dominio;
- alguien pregunte cómo venía una métrica antes;
- quieras decir si algo mejoró o empeoró contra lo que se presentó al equipo.

## Qué hay en esta carpeta

| Archivo               | Qué es                                                                                                                                                                                                                       |
| --------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `fichas/<fecha>.md`   | Una ficha por reunión, por dominio. Trae cifras con periodo, anterior y variación, hallazgos y los huecos del deck.                                                                                 |
| `series.json`         | Todas las cifras de todas las reuniones, una por fila. Sirve para buscar por dominio o indicador.                                                                                                                            |
| `nova-quincenas.json` | Nova por quincena, del 27-jul al 15-nov: usos, cuentas, costo USD, fallidas, tiempos, satisfacción, casos de Soporte y MCP. Sale de los datos con que Juan armó su sección. Cubre también las 3 reuniones cuyo deck no está. |

## Reuniones

| Reunión | Sesión | Periodo reportado     | Deck                                                                     | En esta carpeta                                                                      |
| ------- | ------ | --------------------- | ------------------------------------------------------------------------ | ------------------------------------------------------------------------------------ |
| 28-jul  | 4      | 14 al 28 de julio     | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA02AAAAAAAAAAA | ficha                                                                               |
| 11-ago  | 5      | 27-jul al 9-ago       | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA03AAAAAAAAAAA | solo Nova, en nova-quincenas.json (el deck pide iniciar sesión)                      |
| 25-ago  | 6      | 10 al 23 de agosto    | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA04AAAAAAAAAAA | solo Nova, en nova-quincenas.json (el deck pide iniciar sesión)                      |
| 8-sep   | 7      | 25-ago al 7-sep       | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA05AAAAAAAAAAA | ficha                                                                               |
| 22-sep  | 8      | 8 al 21 de septiembre | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA06AAAAAAAAAAA | ficha                                                                               |
| 6-oct   | 9      | 22-sep al 5-oct       | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA07AAAAAAAAAAA | ficha                                                                               |
| 20-oct  | 10     | 5 al 18 de octubre    | https://docs.google.com/presentation/d/AAAAAAAAAAAAAAAAAAAA08AAAAAAAAAAA | solo Nova, en nova-quincenas.json (el deck pide iniciar sesión)                      |
| 3-nov   | 11     | 19-oct al 1-nov       | https://claude.ai/artifact/AAAAAAAAAAAAAAAAAAAA01                        | ficha                                                                               |
| 17-nov  | 12     | 2 al 15 de noviembre  | https://claude.ai/artifact/AAAAAAAAAAAAAAAAAAAA02                        | ficha; algunas diapositivas quedaron sin llenar (ver «Calidad de los datos») |

## Cómo comparar sin equivocarse

- **Quincena contra semana.** Las reuniones miden dos semanas y el reporte semanal mide una (lunes a domingo, hora Bogotá).
  - Compara tasas y porcentajes tal cual.
  - Para un total (mensajes, costo, usos), suma dos semanas del reporte o divide la quincena entre 2, y dilo.
- **Las definiciones cambiaron.** Antes del 3-nov los decks no siempre sacaban cuentas internas, no siempre decían el corte y a veces mezclaban acumulados con la quincena.
  - Mira el «periodo» de cada cifra y la sección «Calidad de los datos» de la ficha antes de compararla.
  - Si las definiciones no coinciden, dilo en vez de dar una variación.
- **Por dominio, nunca por desarrollador.** Los decks viejos van por módulo y por persona; las fichas ya están pasadas a los dominios del reporte semanal:
  - Accounts → pagos y suscripciones;
  - Conversations → mensajes;
  - SuperAgente IA → cobros por IA;
  - Communities → comunidades;
  - NOVA → nova;
  - Infraestructura → infraestructura.
  - No atribuyas cifras a personas.
- **Todas las cifras están comprobadas contra el deck.** Si una ficha dice «sin verificar», confírmala en el deck original (link en la tabla) antes de usarla.
- **Nova.** Para la evolución de Nova usa `nova-quincenas.json`, no las fichas. Cuando una quincena se midió en varias reuniones, vale la medición más reciente.
  - El costo real semanal de Nova sale del reporte semanal desde el 24-nov (assistant.usage_log, sin cuentas internas).

## Ejemplos

- «¿Cómo venía el costo de AWS?»: en `series.json`, filtra dominio=infraestructura e indicador con «AWS». La ficha del 17-nov trae la serie de 6 quincenas (24/8 a 2/11) con y sin Kiro.
- «¿Nova creció?»: en `nova-quincenas.json`, los usos pasaron de 1.930 (27/7–9/8) a 13.409 (2/11–15/11), y el costo de 298 a 1.705 USD por quincena.
