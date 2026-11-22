-- UNAD datos: esquema relacional (SQLite)
-- Tablas estaticas. encuesta_respuesta se crea en build_db.py (columnas derivadas de la fuente).
-- Nota: PRAGMA foreign_keys se controla desde build_db.py (OFF durante la carga
-- masiva, ON para validar al final); no se fija aqui para no pisar ese control.

-- Dominios fijos compartidos entre varias tablas (matricula, caracterizacion,
-- encuesta_respuesta, periodo) -- se definen primero porque varias tablas de
-- abajo los referencian.

CREATE TABLE IF NOT EXISTS dim_sexo (
    sexo_id INTEGER PRIMARY KEY,
    codigo  TEXT NOT NULL UNIQUE,
    nombre  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dim_zona_residencia (
    id    INTEGER PRIMARY KEY,
    valor TEXT NOT NULL UNIQUE   -- Urbana | Rural
);

CREATE TABLE IF NOT EXISTS dim_tipo_periodo (
    tipo_id INTEGER PRIMARY KEY,
    nombre  TEXT NOT NULL UNIQUE   -- Ordinario | Complementario
);

-- Registro canonico de carreras/programas academicos, deduplicado (mayusculas,
-- sin tildes, "ESP." expandido a "ESPECIALIZACION").
-- Compartido por matricula.programa y encuesta_respuesta.programa/
-- .por_favor_indique_el_programa_que_le_hubiera_gus (vía dim_programa o
-- directo, segun el campo).
CREATE TABLE IF NOT EXISTS dim_carrera (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    valor TEXT NOT NULL UNIQUE
);

-- Una "oferta" concreta de una carrera: la carrera (dim_carrera) + lo que
-- traia el texto original entre parentesis (resolucion, aclaracion, "codigo
-- SNIES 1684", etc.), o '' si no traia nada. Es lo que referencian
-- matricula.programa y encuesta_respuesta.programa.
CREATE TABLE IF NOT EXISTS dim_programa (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    carrera_id        INTEGER NOT NULL REFERENCES dim_carrera(id),
    datos_adicionales TEXT NOT NULL DEFAULT '',
    UNIQUE (carrera_id, datos_adicionales)
);

-- Dominios de matricula sin equivalente exacto en encuesta_respuesta (codigos
-- cortos ECBTI/ZCBC... vs nombres largos de la encuesta -- no se mezclan).
CREATE TABLE IF NOT EXISTS dim_escuela_matricula (
    id     INTEGER PRIMARY KEY,
    codigo TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS dim_zona_matricula (
    id     INTEGER PRIMARY KEY,
    codigo TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS dim_centro (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    valor TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS dim_departamento_residencia (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    valor TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS dim_municipio_residencia (
    id    INTEGER PRIMARY KEY AUTOINCREMENT,
    valor TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS periodo (
    periodo_id          INTEGER PRIMARY KEY,   -- codigo UNAD (611, 1141, 2204, ...)
    anio                INTEGER NOT NULL,
    semestre            INTEGER NOT NULL CHECK (semestre IN (1,2)),   -- 1=I, 2=II
    tipo_id             INTEGER NOT NULL REFERENCES dim_tipo_periodo(tipo_id),
    etiqueta             TEXT NOT NULL,        -- normalizada, p.ej. '16-01', '8-03'
    etiqueta_original    TEXT NOT NULL,        -- tal cual aparece en la fuente
    nombre_raw          TEXT NOT NULL          -- linea de titulo de un archivo fuente (trazabilidad)
);

CREATE TABLE IF NOT EXISTS nivel_formacion (
    nivel_id    INTEGER PRIMARY KEY,   -- coincide con el sufijo Nivel_N del nombre de archivo
    nombre      TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS estudiante (
    id_estudiante   INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS matricula (
    matricula_id            INTEGER PRIMARY KEY AUTOINCREMENT,
    id_estudiante            INTEGER NOT NULL REFERENCES estudiante(id_estudiante),
    periodo_id                INTEGER NOT NULL REFERENCES periodo(periodo_id),
    nivel_id                INTEGER NOT NULL REFERENCES nivel_formacion(nivel_id),
    edad                    INTEGER,
    sexo                    INTEGER REFERENCES dim_sexo(sexo_id),
    estrato_social            INTEGER,   -- 0..6, ya venia como digito en la fuente
    zona_residencia            INTEGER REFERENCES dim_zona_residencia(id),
    escuela                    INTEGER REFERENCES dim_escuela_matricula(id),
    programa                INTEGER REFERENCES dim_programa(id),
    zona                    INTEGER REFERENCES dim_zona_matricula(id),
    centro                    INTEGER REFERENCES dim_centro(id),
    departamento_residencia    INTEGER REFERENCES dim_departamento_residencia(id),
    municipio_residencia        INTEGER REFERENCES dim_municipio_residencia(id),
    UNIQUE (id_estudiante, periodo_id, nivel_id)
);
CREATE INDEX IF NOT EXISTS idx_matricula_estudiante ON matricula(id_estudiante);
CREATE INDEX IF NOT EXISTS idx_matricula_periodo    ON matricula(periodo_id);
CREATE INDEX IF NOT EXISTS idx_matricula_programa   ON matricula(programa);

CREATE TABLE IF NOT EXISTS prueba_tipo (
    prueba_tipo_id  INTEGER PRIMARY KEY,   -- 1..7, coincide con el prefijo de carpeta Caracterizacion/N_*
    codigo          TEXT NOT NULL UNIQUE,
    nombre          TEXT NOT NULL
);

-- Un registro por (estudiante, periodo, tipo de prueba): la "cabecera" de un intento.
CREATE TABLE IF NOT EXISTS caracterizacion (
    caracterizacion_id INTEGER PRIMARY KEY AUTOINCREMENT,
    id_estudiante        INTEGER NOT NULL REFERENCES estudiante(id_estudiante),
    periodo_id            INTEGER NOT NULL REFERENCES periodo(periodo_id),
    prueba_tipo_id        INTEGER NOT NULL REFERENCES prueba_tipo(prueba_tipo_id),
    sexo                INTEGER REFERENCES dim_sexo(sexo_id),  -- mismo dominio que encuesta_respuesta.sexo
    puntaje_final        INTEGER,   -- columna "Puntaje Final" de la fuente: puntaje del intento, no una pregunta
    UNIQUE (id_estudiante, periodo_id, prueba_tipo_id)
);
CREATE INDEX IF NOT EXISTS idx_caracterizacion_estudiante ON caracterizacion(id_estudiante);
CREATE INDEX IF NOT EXISTS idx_caracterizacion_periodo    ON caracterizacion(periodo_id);

-- Banco de preguntas por tipo de prueba. El numero y texto de preguntas cambia
-- entre periodos (banco aleatorio/evolutivo); se deduplica por hash del texto.
CREATE TABLE IF NOT EXISTS pregunta (
    pregunta_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    prueba_tipo_id  INTEGER NOT NULL REFERENCES prueba_tipo(prueba_tipo_id),
    texto           TEXT NOT NULL,
    texto_hash      TEXT NOT NULL,
    UNIQUE (prueba_tipo_id, texto_hash)
);
CREATE INDEX IF NOT EXISTS idx_pregunta_prueba ON pregunta(prueba_tipo_id);

-- Formato largo (EAV): cada estudiante solo responde un subconjunto de
-- preguntas del banco (test adaptativo/aleatorizado) -> evita una tabla ancha
-- dispersa en su mayoria vacia.
CREATE TABLE IF NOT EXISTS caracterizacion_respuesta (
    caracterizacion_id INTEGER NOT NULL REFERENCES caracterizacion(caracterizacion_id),
    pregunta_id         INTEGER NOT NULL REFERENCES pregunta(pregunta_id),
    orden_columna        INTEGER NOT NULL,   -- posicion original en el csv fuente
    respuesta            INTEGER,   -- puntaje de esa pregunta: 0 (mal) o 10 (bien), nunca texto libre
    PRIMARY KEY (caracterizacion_id, pregunta_id)
);
CREATE INDEX IF NOT EXISTS idx_respuesta_pregunta ON caracterizacion_respuesta(pregunta_id);

-- Encuesta (8_Encuesta): esquema estable (142 preguntas identicas, verificado
-- por hash, en los 40 periodos) -> tabla ancha directa, no EAV.
CREATE TABLE IF NOT EXISTS encuesta_grupo (
    grupo_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre      TEXT NOT NULL UNIQUE,
    orden       INTEGER NOT NULL
);

-- Metadatos de cada columna de encuesta_respuesta (mapeo columna_sql -> texto
-- original de la pregunta y su grupo aproximado). tipo_dato/tabla_dominio
-- documentan como quedo normalizada la columna:
-- 'texto' (libre, sin cambios), 'booleano' (0/1), 'entero', 'fecha' (ISO),
-- o 'fk' (columna_sql pasa a ser INTEGER referenciando tabla_dominio).
CREATE TABLE IF NOT EXISTS encuesta_pregunta (
    orden_columna   INTEGER PRIMARY KEY,   -- posicion 0-based en el csv fuente
    grupo_id        INTEGER REFERENCES encuesta_grupo(grupo_id),
    columna_sql     TEXT NOT NULL UNIQUE,
    texto_original  TEXT NOT NULL,
    tipo_dato       TEXT NOT NULL DEFAULT 'texto',
    tabla_dominio   TEXT
);
