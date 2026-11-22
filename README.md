# Agente texto a SQL para los datos abiertos de la UNAD

Producto tecnológico del trabajo de grado *Sistema conversacional basado en modelos de lenguaje para la consulta y análisis de datos abiertos de la UNAD*, de la Maestría en Ciencia de Datos y Analítica de la Universidad Nacional Abierta y a Distancia (UNAD), ECBTI, 2026.

El repositorio contiene tres componentes:

1. **ETL**: consolida los archivos de matrícula y caracterización estudiantil del [Portal de Datos Abiertos de la UNAD](https://datos.unad.edu.co/) en una base SQLite normalizada (`unad.db`).
2. **Agente conversacional**: responde preguntas en lenguaje natural con un modelo de lenguaje local servido por Ollama. Consulta la base mediante una herramienta SQL de solo lectura.
3. **Evaluación**: un banco de 30 preguntas planteadas como hipótesis a partir de cifras de los informes oficiales de la UNAD. Incluye sus consultas SQL de referencia, la calificación automática y las trazas de las 120 ejecuciones reportadas en el documento.

Solo usa la biblioteca estándar de Python, sin dependencias que instalar.

## Contenido

| Ruta | Qué es |
|---|---|
| `scripts/etl/build_db.py` | ETL de los CSV fuente a `unad.db` |
| `scripts/etl/schema.sql`, `scripts/etl/views.sql` | Tablas base y vistas de la base consolidada, con comentarios sobre las columnas y decisiones principales (diccionario de datos) |
| `data/CONVENCIONES.md` | Convenciones y particularidades del esquema que el agente recibe en su prompt de sistema |
| `scripts/ask.py` | Agente texto a SQL (bucle de razonamiento y acción con la herramienta `run_sql`) |
| `scripts/diagnostico.py` | Diagnóstico de calidad de datos y riesgo de reidentificación (k-anonimato) |
| `evaluacion/banco_preguntas.json` | Las 30 preguntas, su nivel, la cifra oficial, la fuente y la **consulta SQL de referencia** de cada una |
| `evaluacion/claves.json` | Valores que debe contener la conclusión del agente, calculados con las consultas de referencia |
| `evaluacion/construir_banco.py` | Construye `banco_preguntas.json` y `claves.json` contra `unad.db` |
| `evaluacion/evaluar.py` | Corre el banco contra los modelos y guarda las trazas |
| `evaluacion/calificar.py` | Califica las corridas y resume las cuatro métricas |
| `evaluacion/resultados/` | Corridas, trazas y calificación de la evaluación reportada (v1 inicial y v2 ajustada, 20 y 21 de noviembre de 2026) |
| `evaluacion/corrida_prueba_2026-11-20/` | Corrida de prueba previa, con la que se precisó la redacción de siete preguntas |

### Nota sobre el texto de las convenciones

`data/CONVENCIONES.md` conserva las convenciones que recibió el agente en su prompt durante la evaluación. Respecto de esa versión cambian el título del archivo, el encabezado con que se inserta en el prompt y las rutas, adaptadas a la estructura de este repositorio. Además, en este archivo y en los comentarios del ETL se quitaron las remisiones a notas de trabajo que no forman parte del repositorio. Las decisiones de diseño están comentadas en el código y en `schema.sql` y `views.sql`.

## Requisitos y versiones usadas

| Componente | Versión usada en el documento |
|---|---|
| Python | 3.14.4 (requiere 3.10 o superior) |
| SQLite | El incluido en Python (`sqlite3`) |
| Ollama | 0.40.2 |
| `gpt-oss:20b` | ID de Ollama `9ba9cc2b4e02`: 20.900 millones de parámetros, cuantización MXFP4 |
| `mistral-small:24b` | ID de Ollama `8039dd90c113`: Mistral Small 3, 23.600 millones de parámetros, cuantización Q4_K_M |
| GPU | NVIDIA GeForce RTX 5060 Ti de 16 GB |

Las etiquetas de Ollama pueden apuntar a otra versión del modelo con el tiempo. Para reproducir los resultados, compare el ID que muestra `ollama list` con los de la tabla.

## Uso

### 1. Descargar los datos

Descargue los CSV del [Portal de Datos Abiertos de la UNAD](https://datos.unad.edu.co/) en `data/` con esta estructura:

```
data/
├── Estudiante/{Profesional,Tecnologica,Especializacion,Maestria}/Estudiantes_UNAD_Periodo_<periodo>_Nivel_<n>.csv
└── Caracterizacion/
    ├── {1_CompetenciasDigitales,2_LecturaCritica,3_RazonamientoCuantitativo,5_Biologia,6_Fisica,7_Quimica}/*.csv
    ├── 4_Ingles/{v1,v2}/*.csv
    └── 8_Encuesta/encuestas_caracterizacion_periodo_<periodo>.csv
```

El documento usa 480 archivos, de los periodos 611 (2019) a 2204 (16-04 de 2026), descargados por última vez el 22 de agosto de 2026. Los CSV usan `;` como separador y codificación ISO-8859-1.

### 2. Construir la base

```bash
python3 scripts/etl/build_db.py --data-root data --db data/unad.db --rebuild
```

Genera `data/unad.db` (aproximadamente 1,7 GB). El agente lo busca en esa ruta.

### 3. Preparar los modelos

```bash
ollama pull gpt-oss:20b
ollama pull mistral-small:24b
```

### 4. Consultar

```bash
python3 scripts/ask.py --selftest      # verifica el filtro de solo lectura, sin modelo ni base
python3 scripts/ask.py "¿Cuántos estudiantes nuevos tuvo la UNAD en 2025 por zona?"
python3 scripts/ask.py --model mistral-small:24b "..."
```

El agente imprime cada consulta que ejecuta y su conclusión final.

### 5. Diagnóstico de calidad y reidentificación

```bash
python3 scripts/diagnostico.py data/unad.db
```

### 6. Repetir la evaluación

```bash
python3 evaluacion/evaluar.py --version 1   # instrucciones iniciales
python3 evaluacion/evaluar.py --version 2   # instrucciones ajustadas tras la prueba piloto
python3 evaluacion/calificar.py             # escribe resultados/calificacion.csv y resultados/resumen.md
```

`evaluar.py` sobrescribe la carpeta `evaluacion/resultados/v1` o `v2` de la versión que se corre. `calificar.py` se puede correr sin GPU sobre las corridas incluidas en `evaluacion/resultados/` y reproduce la Tabla 8 del documento.

## Cómo se califica

La métrica principal es la **exactitud de la respuesta**: una respuesta es correcta cuando su conclusión en lenguaje natural contiene todos los valores que arroja la consulta SQL de referencia de esa pregunta.

- Los conteos deben coincidir exactamente, salvo una unidad de tolerancia en los conteos de la encuesta.
- Los porcentajes admiten una diferencia de 0,06 puntos, que cubre el redondeo a un decimal.
- Una respuesta que contiene solo parte de los valores se registra como parcial y no cuenta como correcta.

Es una adaptación de la exactitud de ejecución de Spider y BIRD, que compara directamente los resultados de dos consultas, por lo que sus cifras no son directamente comparables. Las otras tres métricas son la tasa de error SQL, el número de consultas por pregunta y el tiempo de respuesta.

## Alcance de la seguridad y de los datos

- Los datos son abiertos: la UNAD los publica sin identificadores directos.
- Aun así, la combinación de atributos puede singularizar personas. Por eso el agente no reporta grupos de menos de cinco estudiantes (k ≥ 5). Esta regla reduce el riesgo de reidentificación, pero no lo elimina.
- El agente solo acepta `SELECT`/`WITH` (y vistas temporales). Además, abre la base con `mode=ro`, de modo que no puede modificarla aunque el filtro fallara.
- No se hicieron pruebas de inyección de prompt ni una auditoría de seguridad del sistema completo.

## Licencia

MIT. Ver `LICENSE`.

## Cómo citar

Bermúdez Betancur, C. H. (2026). *Agente texto a SQL para los datos abiertos de la UNAD* (Versión 1.0) [Software].
