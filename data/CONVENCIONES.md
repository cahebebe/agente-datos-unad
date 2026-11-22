# Convenciones del esquema

Datos históricos de caracterización y matrícula de estudiantes UNAD
(2019-2026), consolidados en una base SQLite normalizada.

## Qué hay aquí

- `data/Caracterizacion/`, `data/Estudiante/`: CSV fuente, ISO-8859-1,
  delimitador `;`. No editar — son la fuente de verdad, el ETL siempre parte
  de ellos.
- `scripts/etl/schema.sql`: tablas base (idempotente, `CREATE TABLE IF NOT EXISTS`).
- `scripts/etl/views.sql`: vistas de conveniencia + normalización de dominios
  (`sexo_norm`, `estrato_norm`) — no destructivo, se recrean en cada corrida.
- `scripts/etl/build_db.py`: ETL (solo librería estándar de Python, sin
  dependencias externas).
- `data/unad.db`: base SQLite generada (~1.7 GB, no se versiona).

## Regenerar / actualizar la base de datos

```bash
python3 scripts/etl/build_db.py --data-root data --db data/unad.db              # incremental (default): solo carga periodos/archivos nuevos
python3 scripts/etl/build_db.py --data-root data --db data/unad.db --rebuild    # borra unad.db y reconstruye todo desde cero (~3-4 min)
```

El modo incremental es seguro de correr repetidamente: por archivo, si su
periodo (+ nivel / tipo de prueba) ya tiene filas cargadas, se omite sin
leerlo. Un periodo nuevo (código UNAD que no esté en `PERIODOS` dentro de
`build_db.py`) se detecta y se agrega solo, parseando la línea de título del
propio CSV — no hace falta tocar el código para un periodo futuro.

## Convenciones del esquema

- `periodo_id` es el código UNAD tal cual (611, 1141, 2204…), no un
  surrogate — úsalo directo al filtrar por periodo.
- `caracterizacion_respuesta` es EAV (formato largo): cada estudiante solo
  respondió una fracción aleatoria del banco de preguntas, así que la mayoría
  de columnas de una hipotética tabla ancha estarían vacías. Para "todas las
  respuestas de un estudiante en un periodo", hacer JOIN por
  `caracterizacion_id`. `respuesta` es `INTEGER` (0 o 10: puntaje de esa
  pregunta puntual, no el texto de la opción elegida — la fuente no guarda
  eso).
- El puntaje del intento vive en `caracterizacion.puntaje_final` (columna
  propia), **no** como fila en `caracterizacion_respuesta`/`pregunta` — la
  columna fuente "Puntaje Final" no es una pregunta, es el resultado del
  intento completo. El ETL ya la enruta ahí sola, no reintroducirla al EAV.
- `encuesta_respuesta` sí es una tabla ancha (143 columnas) porque su
  esquema es idéntico en los 40 periodos fuente — no EAV. La correspondencia
  columna → pregunta original / grupo está en `encuesta_pregunta` (el mapeo
  a grupo es aproximado).
- De esas 143 columnas, 74 son `INTEGER` que referencian una `dim_*`
  (categórica normalizada), 55 son `INTEGER` 0/1 (`S`/`N` u otro booleano
  origen), 3 son `INTEGER` directo (edad, estrato, escala 1-10) y 1 es fecha
  ISO — solo 8 quedaron `TEXT` libre (respuesta abierta de alta cardinalidad).
  El mapeo columna → tratamiento está en `encuesta_pregunta.tipo_dato` /
  `.tabla_dominio` (consultable) y en `ENCUESTA_KIND` dentro de
  `build_db.py` (fuente de verdad para el ETL).
- 4 de esas `dim_*` (hermanos, hijos, personas a cargo, tamaño de grupo
  familiar) tienen id **semántico** fijo (0=Ninguno, 1=Uno..3=Tres, 4=Más de
  tres), no autoincrement por orden de carga — ver `DIM_SEED` en
  `build_db.py`. Una dimensión de conteo nueva con ese mismo patrón debe
  seguir la misma convención ahí, no autoincrement.
- Todo campo de texto pasó por reparación de mojibake (`fix_mojibake` en
  `build_db.py`) — no reintroducir doble-decodificación aguas abajo.
- `estudiante` es la unión de todo ID visto en cualquier fuente (matrícula,
  caracterización, encuesta) — por diseño no hay FKs huérfanas.
- Sexo: `dim_sexo` (1=M, 2=F, 3=I) es el dominio compartido por `matricula`,
  `caracterizacion` y `encuesta_respuesta.sexo` — las 3 guardan `INTEGER`
  FK, ninguna texto crudo. Estrato: `encuesta_respuesta.estrato` y
  `matricula.estrato_social` son ambas `INTEGER` 0-6 (sin tabla de dominio,
  ya son numéricas). `v_caracterizacion`,
  `v_caracterizacion_respuesta`, `v_encuesta` y `v_matricula` resuelven
  `sexo_norm`/`sexo_nombre` desde `dim_sexo`, no hace falta CASE a mano.
- `matricula` no tiene ninguna columna de texto crudo: `sexo`
  (`dim_sexo`), `zona_residencia` (`dim_zona_residencia`, compartida con
  encuesta), `escuela`/`zona` (`dim_escuela_matricula`/`dim_zona_matricula`
  — **propias**, códigos cortos ECBTI/ZCBC, no confundir con
  `dim_escuela`/`dim_zona` de la encuesta que usa nombres largos, son
  formatos distintos del mismo concepto y no se mezclan), `centro`/
  `departamento_residencia`/`municipio_residencia` (`dim_centro`/
  `dim_departamento_residencia`/`dim_municipio_residencia`, propias) y
  `programa` (`dim_programa`, compartida con la encuesta). `v_matricula`
  resuelve todas a texto legible.
- Programa académico: `dim_carrera(id, valor)` es el nombre de carrera
  canónico (mayúsculas, sin tildes, `ESP.` expandido) deduplicado y
  **compartido** entre `matricula.programa` y `encuesta_respuesta.programa`
  (vía `dim_programa(id, carrera_id, datos_adicionales)`, que es lo que esas
  dos columnas realmente referencian). Resolver siempre con
  `resolve_programa()` en `build_db.py`, nunca escribir en `dim_carrera` a
  mano (enrutar ahí una respuesta de texto libre contamina `dim_carrera`).
  `encuesta_respuesta.por_favor_indique_el_programa_que_le_hubiera_gus`
  ("qué hubiera preferido estudiar") es un campo distinto — va a su propia
  `dim_programa_deseado`, **no** a `dim_carrera`.
- `periodo.tipo_id` referencia `dim_tipo_periodo` (Ordinario=1,
  Complementario=2); `periodo.semestre` es `INTEGER` (1=I, 2=II), no texto
  romano. La tabla `PERIODOS` en `build_db.py` se mantiene con los
  literales originales (`"I"`, `"Ordinario"`) por legibilidad — la
  conversión a id pasa siempre por `periodo_row()`, no duplicarla.
- Dominios de texto tipeado a mano con duplicados por tilde/eñe/espacio
  (indígenas, carreras, municipios, "otro especifique"...): usar
  `normalize_text()` + `resolve_dim_normalized()` (`kind='lookup_norm'` en
  `ENCUESTA_KIND`), no `resolve_dim()` exacto.
  `normalize_text()` no repara corrupción irreversible (un `?` literal de
  mojibake sin recuperar queda igual a propósito). Para un duplicado real
  que `normalize_text` no atrapa (typo, palabra de más/menos — no
  tilde/mayúscula) usar una tabla de alias en código (`CARRERA_ALIAS` es el
  ejemplo, aplicado en `canonicalize_carrera()`), **no** una migración SQL
  puntual sobre `unad.db` — un `--rebuild` la deshace en silencio.
- Para "qué hizo un estudiante en un periodo" (matrícula + pruebas + encuesta
  a la vez), usar `v_estudiante_periodo` en vez de armar el UNION a mano.
- Target de deserción temprana para el proyecto de ML: `v_target_desercion_temprana`
  (definición oficial UNAD) — un
  `id_estudiante` por fila (solo estudiantes nuevos, no censurados, **sin
  anio_ingreso=2019** — ver nota de censura por izquierda más abajo), con
  `retencion` (0/1) según si volvió a matricular en el semestre-cohorte
  inmediatamente siguiente. Para features, JOIN contra `encuesta_respuesta`
  por `(id_estudiante, primer_periodo=periodo_id)` — 415,039 filas totales
  (rango `anio_ingreso` 2020-2026), 74.45% retención.
- **Censura por izquierda en 2019, excluida del target**: 611 es el primer
  periodo de toda la fuente, así que un estudiante que ya estudiaba antes
  de 2019 aparece por primera vez en los datos recién en 2019 y el ETL no
  puede distinguirlo de un ingreso nuevo real. Detectado por edad: "nuevos"
  2019 promediaban 28.2 años (18.7% mayores de 35) vs 24-27 años (8-17%
  mayores de 35) en 2020-2026 — sin razón demográfica real para que solo el
  primer año de la ventana sea más viejo, es artefacto del corte de la
  fuente. `v_target_desercion_temprana` ya excluye `anio_ingreso=2019`
  (era 517,768 filas/72.9% antes del filtro, con datos de 2019 incluidos y
  contaminados).
- `v_target_desercion_secuencial`: mismo concepto, grano
  (id_estudiante, semestre-cohorte) — una fila por CADA semestre en que el
  estudiante estuvo matriculado (no solo el ingreso), con `retencion`
  (matriculó en el semestre siguiente). Dos columnas de "es nuevo": `es_nuevo`
  (`numero_semestre_activo=1`, estructural — primer semestre OBSERVADO en la
  fuente, no implica ingreso nuevo real) y **`es_nuevo_confiable`** (mismo +
  `anio > 2019`, ya filtra la censura por izquierda) — usar siempre esta
  segunda para cualquier análisis de "estudiante nuevo", la primera se deja
  solo por trazabilidad. `numero_semestre_activo=1 AND es_nuevo_confiable=1`
  reproduce exacto `v_target_desercion_temprana` (415,039 filas, verificado).
  Consulta pesada (~6-7s), materializar en tabla si se vuelve consulta
  frecuente.
- `vf_desercion_features` (prefijo `vf_`, no `v_` — es específica del
  proyecto de ML, no una vista de conveniencia genérica sobre tablas base):
  tabla de entrenamiento lista, 402,813 filas (= "nuevos" 2020-2026 de
  `v_target_desercion_temprana` que sí tienen encuesta en su periodo de
  ingreso), 108 columnas — target (`retencion`), nivel/ubicación de
  `matricula` en el ingreso, y ~91 columnas de `encuesta_respuesta`
  seleccionadas a mano (se excluyeron: keys/metadata, geográfico duplicado
  con matricula, texto libre alta cardinalidad, `programa_deseado` por
  sparsity, y las 8 columnas de "Competencias" por riesgo de leakage
  temporal). Los ~28 checkboxes de deporte/arte/hábito puntual se colapsan
  a 4 flags resumen (`practica_deporte`, `practica_arte`,
  `interes_grupo_representativo`, `n_habitos_ambientales`).

## Al modificar el ETL

- Mantener solo la biblioteca estándar de Python (csv, sqlite3, hashlib,
  unicodedata), sin dependencias nuevas.
- Cualquier archivo fuente nuevo probablemente no calza exactamente con las
  40 periodos/columnas ya vistos — no
  asumir estructura fija, usar detección dinámica de encabezado como ya hace
  `find_header_row()`.
- No solo cambian columnas: un periodo nuevo puede cambiar el *formato* de
  un valor en una columna que antes era estable (desde 2201/2026,
  `8_Encuesta`'s `Id Estudiante` viene en base64 en vez de texto plano —
  `parse_estudiante_id()`). Si una corrida
  incremental termina sin error pero con 0 filas o un count sospechosamente
  bajo para un archivo con datos, inspeccionar el CSV crudo antes de asumir
  que está vacío.
- Tras cualquier cambio, correr el ETL completo y revisar el bloque de
  validación al final (filas huérfanas, `PRAGMA foreign_key_check`) antes de
  dar por bueno el resultado.
- `CREATE VIEW` en SQLite no valida columnas al crearse (perezoso) — si un
  cambio de esquema renombra/quita una columna que una vista de
  `views.sql` usaba, el `--rebuild` "aplica" la vista sin error igual, y
  recién explota al hacer `SELECT` sobre ella. Después de tocar el esquema
  de una tabla, probar un `SELECT * FROM v_<algo> LIMIT 1` de cada vista
  que la toque, no confiar en que `build_db.py` corrió sin errores.
