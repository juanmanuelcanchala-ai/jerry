
EN fun-api los tests son de Go (manda sobre `fctest` y `pytest` de arriba, que aquí no aplican):
- Archivos `*_test.go` junto al código, table-driven, en el estilo del archivo vecino; un archivo nuevo vale, con helpers que lleven el prefijo del tema.
- Córrelos con `~/pipeline/repo-tests/fun-api.sh <worktree> origin/main puntual <dir>/x_test.go` (en este VPS no hay `go`).
- Deben FALLAR con el código actual por una aserción. Un test que nombra una función, un campo o una métrica que todavía no existe no compila y tumba todo el paquete: escribe aquí solo los tests del comportamiento que YA existe y está mal; los de lo que todavía no existe los escribe el programador junto con el código.
- Cubre las filas IN SCOPE de la tabla «Pedidos del issue» que describen un defecto reproducible, no solo la primera.
- Esperas sobre efectos del broker con `require.Eventually` de 5 s (el CI corre con `-race` y carga).
