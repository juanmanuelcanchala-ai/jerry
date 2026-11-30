TESTS DE FRONT DE FUNNELCHAT (skill funnelchat-frontend, 21-nov). Aplica SOLO si el cambio toca .tsx, .jsx o .css de un front. El detalle está en ~/pipeline/contexto/funnelchat-frontend/SKILL.md, sección 6.
- vitest + testing-library junto al archivo. dashboard, account, auth y stats: pnpm test. conversations, chat y communities: pnpm exec vitest run <archivo>. nova: npm test. panel: Jest. backoffice y manage: lint + build.
- Prueba lo que ve la persona, no las clases: getByRole con el nombre accesible completo (por ejemplo /75 grupos/); el tooltip se abre con hover Y con foco de teclado (findByRole('tooltip')).
- Cada estado nuevo (cargando con role="status", error con role="alert" y reintento, vacío, deshabilitado, sin permiso) lleva su caso.
- Cada clave i18n nueva va en es, en y pt: corre el test de paridad del front.
- No edites tests que ya existían: los casos nuevos van en archivos nuevos (por ejemplo, Badge.variants.test.tsx). En el dashboard de accounts, los componentes con Tooltip traen su propio TooltipProvider, porque los tests los montan sueltos.
