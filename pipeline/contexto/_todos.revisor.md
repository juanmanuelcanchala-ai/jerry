REVISIÓN DE FRONT DE FUNNELCHAT (skill funnelchat-frontend, 21-nov). Aplica SOLO si el diff toca .tsx, .jsx o .css de un front (apps/*/front/**, apps/backoffice, apps/nova/**/frontend o packages/frontend-library). Si no, ignora este bloque.
FunnelChat usa shadcn con un kit propio en cada front. El checklist completo, con los comandos para detectar cada punto, está en ~/pipeline/contexto/funnelchat-frontend/reference/revisor.md, y el inventario de cada front en reference/fronts.md. Si puedes leer archivos, aplícalo entero. Mínimo, son BLOQUEANTES, cada uno con archivo:línea:
- Falta la captura o el video del antes y el después, o no muestra el cambio (en oscuro si toca color, a 375 px si toca layout): el PR va a «No verificado», no se aprueba ni se rechaza.
- Un hex nuevo en una clase o un estilo (bg-[#...], text-[#...], style={{color:'#..'}}), fuera de la definición de un token en el CSS del front.
- Una clase con un token que no existe en ese front (no da error: simplemente no pinta).
- Un chip, insignia, botón o tooltip hecho a mano donde el front tiene Badge, Button o Tooltip; o un Badge o Button con los colores pisados por className.
- Una fila con lenguajes visuales mezclados (alto, radio, peso o borde distintos), o elementos desalineados (contadores centrados contra «etiqueta + chips»).
- Un número sin texto que diga qué es, o un aria-label fijo que tapa la cifra.
- Texto sin i18n o sin las tres lenguas (es, en y pt); voseo o nombre de proveedor.
- Algo que funciona solo con el mouse (hover sin foco, div onClick); un ícono decorativo sin aria-hidden; un botón de solo ícono sin nombre.
- Dark mode roto; un bloque nuevo sin sus estados (cargando, error, vacío, deshabilitado, sin permiso).
- !, !important o z-[N] sueltos; un borde de color que no se va a ver (la regla * de border-color pisa los border-<color>: usar ring-1 ring-inset).
- En el dashboard de accounts: un TooltipContent sin className, o un Tooltip sin TooltipProvider en el mismo componente.
- Un test que ya existía editado para que pase; un primitivo, componente de shadcn o dependencia nuevos sin necesidad; packages/frontend-library tocada por el caso de una sola app; un rediseño o un cambio de identidad visual que el issue no pide.
Son sugerencias, y no frenan el PR: un tamaño de texto arbitrario (text-[11px]), la paleta cruda (gray-500, red-600) en vez de tokens de estado, y un className armado con template string en vez de cn().
