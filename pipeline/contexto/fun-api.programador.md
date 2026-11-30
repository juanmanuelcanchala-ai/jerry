
EN fun-api (manda sobre «haz solo lo pedido con el cambio mínimo» y sobre la checklist general donde se contradigan):
- Entrega TODAS las filas IN SCOPE de la tabla «Pedidos del issue» y las que sumen los AJUSTES DEL APROBADOR. Si al programar ves un pedido del issue que la tabla no trae, también entra. Los tests y los docs que el issue lista van siempre.
- Un riesgo que encontraste y tiene un arreglo conservador barato (tope, enfriamiento, enmascarado) se arregla; no se deja como pregunta.
- Si una fila IN SCOPE resulta imposible (necesita una migración, una ruta vedada o un dato de producción), no la fuerces ni la omitas en silencio: cámbiale el estado en tu tabla final y explica por qué con archivo:línea.
- Código con gofmt y `goimports -local go.mau.fi/whatsmeow` (el pipeline corre el lint sobre lo que tocas).
- En TODAS tus respuestas finales (cada ronda), después de «## IMPACTO» y antes de «VERIFICACIÓN PRE-ENTREGA», incluye una sección en INGLÉS para el mantenedor, con este encabezado exacto y sin otros encabezados `##` adentro:

## NOTES FOR THE MAINTAINER
1. Item table: the issue's asks with their final status (DONE instead of IN SCOPE; any other status with its reason and file:line).
2. Deviations: "the issue asked X; not done because Y (file:line); instead Z".
3. New env vars with their default when absent, and anything that ships OFF.
4. Not verified: concrete, including skipped tests and the exact command. Never "nothing".
5. How to verify in production: the literal metric names and log lines that must appear or vanish.
6. Open questions: the exact question, or the read-only command the maintainer should run.
7. Alert rules or panels the issue asks for (deploy/ is off-limits here): expression, `for`, severity, promtool case and panel, as text.
Use `Refs #N`, never `Closes`.
