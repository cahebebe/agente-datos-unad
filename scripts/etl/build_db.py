#!/usr/bin/env python3
"""ETL: archivos fuente UNAD (CSV, ISO-8859-1) -> unad.db (SQLite normalizado).

Uso, desde la raiz del repositorio:
  python3 scripts/etl/build_db.py --data-root data --db data/unad.db             # incremental: omite lo ya cargado
  python3 scripts/etl/build_db.py --data-root data --db data/unad.db --rebuild   # borra unad.db y recarga todo

Las decisiones de diseno del esquema estan comentadas en schema.sql, views.sql
y en este archivo.
"""
import argparse
import base64
import csv
import glob
import hashlib
import os
import re
import sqlite3
import sys
import unicodedata
from itertools import zip_longest

HERE = os.path.dirname(os.path.abspath(__file__))
SCHEMA_SQL = os.path.join(HERE, "schema.sql")
VIEWS_SQL = os.path.join(HERE, "views.sql")

# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def fix_mojibake(s: str) -> str:
    """Repara texto UTF-8 mal decodificado como Latin-1 dentro del propio
    archivo (ej. 'SistÃ©mica' -> 'Sistémica'). Si no aplica, devuelve el
    original intacto (nunca lanza)."""
    if not s or "\xc3" not in s and "\xc2" not in s:
        return s
    try:
        repaired = s.encode("latin-1").decode("utf-8")
    except (UnicodeDecodeError, UnicodeEncodeError):
        return s
    return repaired


def read_csv_latin1(path):
    with open(path, "r", encoding="latin-1", newline="") as f:
        return [[fix_mojibake(c) for c in row] for row in csv.reader(f, delimiter=";")]


def find_header_row(rows, first_cell, max_scan=10):
    """Busca (case-insensitive, sin espacios) la fila cuyo primer valor sea
    first_cell, escaneando solo las primeras max_scan filas. Necesario porque
    un archivo (Estudiantes_UNAD_Periodo_2204_Nivel_5.csv) trae un aviso de
    error PHP antepuesto que desplaza el preambulo habitual de 2 lineas."""
    target = first_cell.strip().lower()
    for i, row in enumerate(rows[:max_scan]):
        if row and row[0].strip().lower() == target:
            return i
    return None


_slug_seen = {}


def slugify(text, maxlen=48, key=None):
    text = fix_mojibake(text)
    norm = unicodedata.normalize("NFKD", text)
    ascii_ = norm.encode("ascii", "ignore").decode("ascii")
    slug = re.sub(r"[^a-zA-Z0-9]+", "_", ascii_).strip("_").lower()
    if not slug:
        slug = "col"
    if slug[0].isdigit():
        slug = "c_" + slug
    slug = slug[:maxlen].rstrip("_") or "col"
    if key is not None:
        seen = _slug_seen.setdefault(key, {})
        base = slug
        n = seen.get(base, 0)
        if n:
            slug = f"{base}_{n+1}"
        seen[base] = n + 1
    return slug


def texto_hash(s):
    return hashlib.md5(s.encode("utf-8")).hexdigest()


def table_exists(con, name):
    return con.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


# ---------------------------------------------------------------------------
# Periodo dinamico: los 40 periodos conocidos estan en PERIODOS (verificados a
# mano). Si aparece un periodo_id nuevo (carga incremental con
# archivos posteriores), se parsea su titulo con la misma heuristica que se
# uso para construir esa tabla la primera vez.
# ---------------------------------------------------------------------------

def parse_periodo_titulo(periodo_id, titulo):
    anio_m = re.search(r"(\d{4})", titulo)
    sem_m = re.search(r"\b(I{1,2})\b\s*(?:PERIODO|Periodo)", titulo, re.I)
    etiqueta_m = re.search(r"(\d{1,2}\s*-\s*\d{1,2})", titulo)
    if not (anio_m and sem_m and etiqueta_m):
        return None
    anio = int(anio_m.group(1))
    semestre = sem_m.group(1).upper()
    tipo = "Complementario" if "complementario" in titulo.lower() else "Ordinario"
    etiqueta_original = etiqueta_m.group(1).replace(" ", "")
    a, b = etiqueta_original.split("-")
    etiqueta = f"{int(a):02d}-{int(b):02d}"
    return (periodo_id, anio, semestre, tipo, etiqueta, etiqueta_original, titulo.strip())


SEMESTRE_MAP = {"I": 1, "II": 2}
TIPO_PERIODO_MAP = {"Ordinario": 1, "Complementario": 2}


def periodo_row(row):
    """(periodo_id, anio, 'I'/'II', 'Ordinario'/'Complementario', etiqueta,
    etiqueta_original, nombre_raw) -> tupla lista para INSERT INTO periodo
    (semestre a entero, tipo a tipo_id de dim_tipo_periodo)."""
    pid, anio, sem, tipo, etq, etq_o, raw = row
    return (pid, anio, SEMESTRE_MAP[sem], TIPO_PERIODO_MAP[tipo], etq, etq_o, raw)


def ensure_periodo(con, periodo_id, titulo):
    if con.execute("SELECT 1 FROM periodo WHERE periodo_id=?", (periodo_id,)).fetchone():
        return
    parsed = parse_periodo_titulo(periodo_id, titulo or "")
    if parsed is None:
        print(f"  ! periodo {periodo_id} nuevo, titulo no parseable, se usa placeholder: {titulo!r}", file=sys.stderr)
        parsed = (periodo_id, 0, "I", "Ordinario", "??", "??", (titulo or f"Periodo {periodo_id}").strip())
    con.execute("INSERT OR IGNORE INTO periodo VALUES (?,?,?,?,?,?,?)", periodo_row(parsed))
    con.commit()
    print(f"  + periodo nuevo: {periodo_id} ({parsed[4]}, {parsed[1]} {parsed[2]}, {parsed[3]})")


# ---------------------------------------------------------------------------
# Dimension: periodo (40 periodos academicos, verificados manualmente contra
# la linea de titulo de los propios archivos fuente)
# ---------------------------------------------------------------------------

PERIODOS = [
    # periodo_id, anio, semestre, tipo, etiqueta, etiqueta_original, nombre_raw
    (611, 2019, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2019 I Periodo 16-01 (611) Nivel de formación Tecnología"),
    (612, 2019, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2019 I Periodo 16-02 (612) Nivel de formación Tecnología"),
    (613, 2019, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2019 I Periodo Complementario 8-03 (613) Nivel de formación Tecnología"),
    (614, 2019, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2019 II Periodo 16-04 (614) Nivel de formación Tecnología"),
    (615, 2019, "II", "Complementario", "08-05", "8-05", "Estudiantes del periodo 2019 II Periodo Complementario 8-05 (615) Nivel de formación Tecnología"),
    (761, 2020, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2020 I PERIODO 16-01 (761) Nivel de formación Tecnología"),
    (762, 2020, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2020 I PERIODO 16-02 (762) Nivel de formación Tecnología"),
    (763, 2020, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2020 I PERIODO COMPLEMENTARIO 8-03 (763) Nivel de formación Tecnología"),
    (764, 2020, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2020 II PERIODO16-04 (764) Nivel de formación Tecnología"),
    (765, 2020, "II", "Complementario", "08-05", "8-05", "Estudiantes del periodo 2020 II PERIODO COMPLEMENTARIO 8-05 (765) Nivel de formación Tecnología"),
    (766, 2020, "II", "Ordinario", "16-06", "16-06", "Estudiantes del periodo 2020 II PERIODO 16-06 (766) Nivel de formación Tecnología"),
    (951, 2021, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2021 I PERIODO 16-01 (951) Nivel de formación Tecnología"),
    (952, 2021, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2021 I PERIODO 16-02 (952) Nivel de formación Tecnología"),
    (953, 2021, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2021 I PERIODO COMPLEMENTARIO 8-03 (953) Nivel de formación Tecnología"),
    (954, 2021, "II", "Ordinario", "16-04", "16-4", "Estudiantes del periodo 2021 II PERIODO 16-4 (954) Nivel de formación Tecnología"),
    (955, 2021, "II", "Ordinario", "16-05", "16-05", "Estudiantes del periodo 2021 II PERIODO 16-05 (955) Nivel de formación Tecnología"),
    (1141, 2022, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2022 I PERIODO 16-01 (1141) Nivel de formación Tecnología"),
    (1142, 2022, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2022 I PERIODO 16-02 (1142) Nivel de formación Tecnología"),
    (1143, 2022, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2022 I PERIODO COMPLEMENTARIO 8-03 (1143) Nivel de formación Tecnología"),
    (1144, 2022, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2022 II PERIODO 16-04 (1144) Nivel de formación Tecnología"),
    (1145, 2022, "II", "Ordinario", "16-05", "16-05", "Estudiantes del periodo 2022 II PERIODO 16-05 (1145) Nivel de formación Tecnología"),
    (1391, 2023, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2023 I PERIODO 16-01 (1391) Nivel de formación Tecnología"),
    (1392, 2023, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2023 I PERIODO 16-02 (1392) Nivel de formación Tecnología"),
    (1393, 2023, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2023 I PERIODO COMPLEMENTARIO 8-03 (1393) Nivel de formación Tecnología"),
    (1394, 2023, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2023 II PERIODO 16-04 (1394) Nivel de formación Tecnología"),
    (1395, 2023, "II", "Ordinario", "16-05", "16-05", "Estudiantes del periodo 2023 II PERIODO 16-05 (1395) Nivel de formación Tecnología"),
    (1701, 2024, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2024 I PERIODO 16-01 (1701) Nivel de formación Tecnología"),
    (1702, 2024, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2024 I PERIODO 16-02 (1702) Nivel de formación Tecnología"),
    (1703, 2024, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2024 I PERIODO COMPLEMENTARIO 8-03 (1703) Nivel de formación Tecnología"),
    (1704, 2024, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2024 II PERIODO 16-04 (1704) Nivel de formación Tecnología"),
    (1705, 2024, "II", "Ordinario", "16-05", "16-05", "Estudiantes del periodo 2024 II PERIODO 16-05 (1705) Nivel de formación Tecnología"),
    (2031, 2025, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2025 I PERIODO 16-01 (2031) Nivel de formación Tecnología"),
    (2032, 2025, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2025 I PERIODO 16-02 (2032) Nivel de formación Tecnología"),
    (2033, 2025, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2025 I PERIODO COMPLEMENTARIO 8-03 (2033) Nivel de formación Tecnología"),
    (2034, 2025, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2025 II PERIODO 16-04 (2034) Nivel de formación Tecnología"),
    (2035, 2025, "II", "Ordinario", "16-05", "16-05", "Estudiantes del periodo 2025 II PERIODO 16-05 (2035) Nivel de formación Tecnología"),
    (2201, 2026, "I", "Ordinario", "16-01", "16-01", "Estudiantes del periodo 2026 I PERIODO 16-01 (2201) Nivel de formación Tecnología"),
    (2202, 2026, "I", "Ordinario", "16-02", "16-02", "Estudiantes del periodo 2026 I PERIODO 16-02 (2202) Nivel de formación Tecnología"),
    (2203, 2026, "I", "Complementario", "08-03", "8-03", "Estudiantes del periodo 2026 I PERIODO COMPLEMENTARIO 8-03 (2203) Nivel de formación Tecnología"),
    (2204, 2026, "II", "Ordinario", "16-04", "16-04", "Estudiantes del periodo 2026 II PERIODO 16-04 (2204) Nivel de formación Tecnología"),
]

NIVELES = [
    (2, "Profesional"),
    (3, "Especializacion"),
    (4, "Tecnologica"),
    (5, "Maestria"),
]

PRUEBA_TIPOS = [
    (1, "competencias_digitales", "Competencias Digitales"),
    (2, "lectura_critica", "Lectura Crítica"),
    (3, "razonamiento_cuantitativo", "Razonamiento Cuantitativo"),
    (4, "ingles", "Inglés"),
    (5, "biologia", "Biología"),
    (6, "fisica", "Física"),
    (7, "quimica", "Química"),
]

DIM_SEXO = [
    (1, "M", "Masculino"),
    (2, "F", "Femenino"),
    (3, "I", "Intersexual"),
]

DIM_ZONA_RESIDENCIA = [(1, "Urbana"), (2, "Rural")]
DIM_TIPO_PERIODO = [(1, "Ordinario"), (2, "Complementario")]

# Codigos cortos de matricula (Estudiante/*.csv) -- dominio fijo y conocido,
# distinto del texto largo que usa encuesta_respuesta para lo mismo (no se
# mezclan).
DIM_ESCUELA_MATRICULA = [
    (1, "ECACEN"), (2, "ECAPMA"), (3, "ECBTI"), (4, "ECEDU"),
    (5, "ECISA"), (6, "ECJP"), (7, "ECSAH"),
]
DIM_ZONA_MATRICULA = [
    (1, "ZAO"), (2, "ZCAR"), (3, "ZCBC"), (4, "ZCBOY"),
    (5, "ZCORI"), (6, "ZCSUR"), (7, "ZOCC"), (8, "ZSUR"),
]

# dim_* de encuesta cuyo id se fija a mano (0=Ninguno, 1=Uno..3=Tres, 4=Mas de
# tres) en vez de dejar que el autoincrement lo asigne en el orden en que
# aparecen en los CSV -- el id pasa a ser semantico (id=1 siempre es "Uno"),
# no un simple correlativo de carga. dim_tamano_grupo_familiar no tiene
# "Ninguno" (el minimo real es 1: uno mismo).
DIM_SEED = {
    "dim_cuantos_hermanos": [
        (0, "Ninguno"), (1, "Uno"), (2, "Dos"), (3, "Tres"), (4, "Más de tres"),
    ],
    "dim_cuantos_hijos": [
        (0, "Ninguno"), (1, "1"), (2, "2"), (3, "3"), (4, "Más de tres"),
    ],
    "dim_personas_a_cargo": [
        (0, "Ninguno"), (1, "1"), (2, "2"), (3, "3"), (4, "Más de tres"),
    ],
    "dim_tamano_grupo_familiar": [
        (1, "1"), (2, "2"), (3, "3"), (4, "Mas de tres"),
    ],
    "dim_antiguedad_cargo": [
        (1, "Menos de 1 año"), (2, "De 1 a 3 años"), (3, "De 3 a 5 años"),
        (4, "De 5 a 10 años"), (5, "10 años o más"),
    ],
    "dim_antiguedad_empresa": [
        (1, "Menos de 1 año"), (2, "1 a 3 años"), (3, "3 a 5 años"),
        (4, "5 a 10 años"), (5, "10 años o más"),
    ],
    "dim_tiempo_disponible": [
        (1, "1 a 4 horas por semana"), (2, "5 a 9 horas por semana"),
        (3, "10 o más horas por semana"),
    ],
    "dim_posicion_hermanos": [
        (1, "Ninguno"), (2, "Menor"), (3, "Intermedio"), (4, "Mayor"),
    ],
    "dim_rango_ingresos": [
        (1, "Menos de un salario mínimo"), (2, "Un salario mínimo"),
        (3, "Entre dos y tres salarios mínimos"), (4, "Más de tres salarios mínimos"),
        (5, "Salario integral"),
    ],
}


# ---------------------------------------------------------------------------
# Carga de dimensiones
# ---------------------------------------------------------------------------

def load_dimensions(con):
    con.executemany("INSERT OR IGNORE INTO dim_tipo_periodo VALUES (?,?)", DIM_TIPO_PERIODO)
    con.executemany("INSERT OR IGNORE INTO periodo VALUES (?,?,?,?,?,?,?)",
                     [periodo_row(r) for r in PERIODOS])
    con.executemany("INSERT OR IGNORE INTO nivel_formacion VALUES (?,?)", NIVELES)
    con.executemany("INSERT OR IGNORE INTO prueba_tipo VALUES (?,?,?)", PRUEBA_TIPOS)
    con.executemany("INSERT OR IGNORE INTO dim_sexo VALUES (?,?,?)", DIM_SEXO)
    con.executemany("INSERT OR IGNORE INTO dim_zona_residencia VALUES (?,?)", DIM_ZONA_RESIDENCIA)
    con.executemany("INSERT OR IGNORE INTO dim_escuela_matricula VALUES (?,?)", DIM_ESCUELA_MATRICULA)
    con.executemany("INSERT OR IGNORE INTO dim_zona_matricula VALUES (?,?)", DIM_ZONA_MATRICULA)
    con.commit()


# ---------------------------------------------------------------------------
# ETL: Estudiante/{Tecnologica,Profesional,Especializacion,Maestria}
# ---------------------------------------------------------------------------

FNAME_ESTUDIANTE = re.compile(r"Periodo_(\d+)_Nivel_(\d+)\.csv$")


def etl_matricula(con, data_root, stats, caches):
    cur = con.cursor()
    files = sorted(glob.glob(os.path.join(data_root, "Estudiante", "*", "*.csv")))
    for path in files:
        m = FNAME_ESTUDIANTE.search(os.path.basename(path))
        if not m:
            print(f"  ! nombre inesperado, se omite: {path}", file=sys.stderr)
            continue
        periodo_id, nivel_id = int(m.group(1)), int(m.group(2))
        if con.execute(
            "SELECT 1 FROM matricula WHERE periodo_id=? AND nivel_id=? LIMIT 1",
            (periodo_id, nivel_id),
        ).fetchone():
            stats["matricula_files_omitidos"] += 1
            continue

        rows = read_csv_latin1(path)
        hidx = find_header_row(rows, "Id")
        if hidx is None:
            print(f"  ! no se encontro encabezado 'Id' en: {path}", file=sys.stderr)
            continue
        ensure_periodo(con, periodo_id, rows[hidx - 1][0] if hidx > 0 else "")
        header = [c.strip() for c in rows[hidx]]
        data = [r for r in rows[hidx + 1:] if r and r[0].strip()]
        idx = {name: header.index(name) for name in
               ["Id", "Edad", "Sexo", "Estrato Social", "Zona de residencia", "Escuela",
                "Programa", "Zona", "Centro", "Departamento Residencia", "Municipio Residencia"]
               if name in header}

        ids = set()
        mat_rows = []
        for row in data:
            def g(name):
                i = idx.get(name)
                return row[i].strip() if i is not None and i < len(row) else None
            raw_id = g("Id")
            if not raw_id or not raw_id.isdigit():
                continue
            sid = int(raw_id)
            ids.add(sid)
            edad = g("Edad")
            mat_rows.append((
                sid, periodo_id, nivel_id,
                int(edad) if edad and edad.isdigit() else None,
                resolve_sexo(g("Sexo"), caches["sexo"]),
                int(g("Estrato Social")) if (g("Estrato Social") or "").strip().isdigit() else None,
                resolve_zona_residencia(g("Zona de residencia"), caches["zona_residencia"]),
                resolve_code(cur, caches["escuela_matricula"], "dim_escuela_matricula", "codigo", g("Escuela")),
                resolve_programa(cur, caches["carrera"], caches["programa"], g("Programa") or ""),
                resolve_code(cur, caches["zona_matricula"], "dim_zona_matricula", "codigo", g("Zona")),
                resolve_dim_normalized(cur, caches["dim"], "dim_centro", clean_raw(g("Centro"))),
                resolve_dim_normalized(cur, caches["dim"], "dim_departamento_residencia",
                                        clean_lugar(g("Departamento Residencia"))),
                resolve_dim_normalized(cur, caches["dim"], "dim_municipio_residencia",
                                        clean_lugar(g("Municipio Residencia"))),
            ))

        con.executemany("INSERT OR IGNORE INTO estudiante VALUES (?)", [(i,) for i in ids])
        con.executemany(
            """INSERT OR IGNORE INTO matricula
               (id_estudiante, periodo_id, nivel_id, edad, sexo, estrato_social,
                zona_residencia, escuela, programa, zona, centro,
                departamento_residencia, municipio_residencia)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            mat_rows,
        )
        con.commit()
        stats["matricula_files"] += 1
        stats["matricula_rows"] += len(mat_rows)
        print(f"  matricula <- {os.path.basename(path)}: {len(mat_rows)} filas")


# ---------------------------------------------------------------------------
# ETL: Caracterizacion/{1,2,3,5,6,7}_* y 4_Ingles/{v1,v2}  (formato EAV)
# ---------------------------------------------------------------------------

FNAME_PRUEBA = re.compile(r"Periodo_(\d+)_Prueba_(\d+)\.csv$")


def etl_caracterizacion_pruebas(con, data_root, stats, caches):
    cur = con.cursor()
    # (prueba_tipo_id, hash) -> pregunta_id, precargado para no releer el banco
    # de preguntas ya conocido en cada corrida incremental.
    pregunta_cache = {
        (ptid, h): pid for ptid, h, pid in
        cur.execute("SELECT prueba_tipo_id, texto_hash, pregunta_id FROM pregunta")
    }

    paths = sorted(glob.glob(os.path.join(data_root, "Caracterizacion", "[1235-7]_*", "*.csv")))
    paths += sorted(glob.glob(os.path.join(data_root, "Caracterizacion", "4_Ingles", "v*", "*.csv")))

    for path in paths:
        m = FNAME_PRUEBA.search(os.path.basename(path))
        if not m:
            print(f"  ! nombre inesperado, se omite: {path}", file=sys.stderr)
            continue
        periodo_id, prueba_tipo_id = int(m.group(1)), int(m.group(2))
        if con.execute(
            "SELECT 1 FROM caracterizacion WHERE periodo_id=? AND prueba_tipo_id=? LIMIT 1",
            (periodo_id, prueba_tipo_id),
        ).fetchone():
            stats["prueba_files_omitidos"] += 1
            continue

        rows = read_csv_latin1(path)
        hidx = find_header_row(rows, "Id Estudiante")
        if hidx is None:
            print(f"  ! no se encontro encabezado en: {path}", file=sys.stderr)
            continue
        ensure_periodo(con, periodo_id, rows[hidx - 1][0] if hidx > 0 else "")
        header = rows[hidx]
        data = [r for r in rows[hidx + 1:] if r and r[0].strip()]
        if not data:
            stats["prueba_files_vacios"] += 1
            continue

        preguntas_header = header[2:]
        # "Puntaje Final" no es una pregunta: es el puntaje del intento sobre
        # ese banco de preguntas. Se guarda aparte en caracterizacion.puntaje_final,
        # no se mete al EAV. col_pregunta_id queda con None en esa posicion.
        col_pregunta_id = []
        puntaje_col_idx = None
        for i, texto in enumerate(preguntas_header):
            texto = texto.strip() or "(sin enunciado)"
            if texto.lower() == "puntaje final":
                puntaje_col_idx = i
                col_pregunta_id.append(None)
                continue
            h = texto_hash(texto)
            key = (prueba_tipo_id, h)
            pid = pregunta_cache.get(key)
            if pid is None:
                cur.execute(
                    "INSERT OR IGNORE INTO pregunta (prueba_tipo_id, texto, texto_hash) VALUES (?,?,?)",
                    (prueba_tipo_id, texto, h),
                )
                if cur.lastrowid and cur.rowcount:
                    pid = cur.lastrowid
                else:
                    pid = cur.execute(
                        "SELECT pregunta_id FROM pregunta WHERE prueba_tipo_id=? AND texto_hash=?",
                        (prueba_tipo_id, h),
                    ).fetchone()[0]
                pregunta_cache[key] = pid
            col_pregunta_id.append(pid)

        def puntaje_de(row):
            if puntaje_col_idx is None:
                return None
            vals = row[2:]
            if puntaje_col_idx >= len(vals):
                return None
            v = vals[puntaje_col_idx].strip()
            return int(v) if v.isdigit() else None

        ids = set()
        car_rows = []
        for row in data:
            raw_id = row[0].strip()
            if not raw_id.isdigit():
                continue
            sid = int(raw_id)
            ids.add(sid)
            sexo_id = resolve_sexo(row[1] if len(row) > 1 else None, caches["sexo"])
            car_rows.append((sid, periodo_id, prueba_tipo_id, sexo_id, puntaje_de(row)))

        con.executemany("INSERT OR IGNORE INTO estudiante VALUES (?)", [(i,) for i in ids])
        con.executemany(
            "INSERT OR IGNORE INTO caracterizacion (id_estudiante, periodo_id, prueba_tipo_id, sexo, puntaje_final) VALUES (?,?,?,?,?)",
            car_rows,
        )
        con.commit()

        car_id_map = dict(cur.execute(
            "SELECT id_estudiante, caracterizacion_id FROM caracterizacion WHERE periodo_id=? AND prueba_tipo_id=?",
            (periodo_id, prueba_tipo_id),
        ).fetchall())

        eav_rows = []
        for row in data:
            raw_id = row[0].strip()
            if not raw_id.isdigit():
                continue
            car_id = car_id_map.get(int(raw_id))
            if car_id is None:
                continue
            for orden, (pid, val) in enumerate(zip_longest(col_pregunta_id, row[2:], fillvalue="")):
                if pid is None:
                    continue
                val = (val or "").strip()
                # respuesta es el puntaje de esa pregunta (0 o 10), no texto
                # libre. Si algun periodo futuro trae
                # algo no numerico ahi, se guarda NULL en vez de romper la carga.
                if val:
                    eav_rows.append((car_id, pid, orden, int(val) if val.isdigit() else None))

        con.executemany(
            "INSERT OR IGNORE INTO caracterizacion_respuesta (caracterizacion_id, pregunta_id, orden_columna, respuesta) VALUES (?,?,?,?)",
            eav_rows,
        )
        con.commit()
        stats["prueba_files"] += 1
        stats["prueba_respuestas"] += len(eav_rows)
        print(f"  caracterizacion <- {os.path.basename(path)}: {len(car_rows)} estudiantes, {len(eav_rows)} respuestas")


# ---------------------------------------------------------------------------
# ETL: Caracterizacion/8_Encuesta  (esquema ancho estable)
# ---------------------------------------------------------------------------

ENCUESTA_EXTRA_COL = "col_143_sin_nombre"

# Normalizacion de dominios de encuesta_respuesta (ENCUESTA_KIND, columna
# por columna). Cada columna que NO aparece aca queda
# 'texto' libre, sin tocar (respuesta abierta de alta cardinalidad: nombres
# de programa deseado, "otro" especifique, etc.).
#   bool_sn/bool_nosi -> INTEGER 0/1
#   entero            -> INTEGER (cast directo)
#   estrato           -> INTEGER 0..6 (mapeo de palabra)
#   fecha             -> TEXT ISO (YYYY-MM-DD)
#   sexo              -> INTEGER FK a dim_sexo (fijo, ver DIM_SEXO)
#   lookup            -> INTEGER FK a una dim_* generada de los valores vistos
ENCUESTA_KIND = {}
for _c in (
    "matricula_en_convenio", "raizal", "palenquero", "afrocolombiano",
    "otra_comunidad_negra", "rom", "victima_desplazado", "victima_acr",
    "funcionario_inpec", "recluso_inpec",
    "usted_depende_economicamente_de_alguien",
    "usted_tiene_familiares_estudiando_actualmente_o",
    "usted_ha_realizado_otros_estudios_antes_de_llega",
    "obtuvo_certificacion_o_diploma_de_estos_estudios",
    "usted_ha_tomado_cursos_virtuales",
    "el_programa_en_el_que_se_matriculo_representa_su",
    "computador_de_escritorio", "computador_portatil", "tableta",
    "telefono_inteligente",
    "el_lugar_donde_reside_cuenta_con_servicio_de_ene",  # ojo: esta es categorica (ver lookup abajo), NO booleana -> se corrige mas abajo
    "ha_usado_plataformas_virtuales_con_anterioridad",
    "maneja_paquetes_ofimaticos_como_office_word_exce",
    "ha_participado_en_foros_virtuales",
    "sabe_convertir_archivos_digitales_de_un_formato",
    "texto", "video", "organizadores_graficos", "animaciones",
    "debe_buscar_trabajo_para_continuar_sus_estudios",
    "baloncesto", "voleibol", "futbol_sala", "artes_marciales",
    "tenis_de_mesa", "ajedrez", "juegos_autoctonos",
    "esta_interesado_en_hacer_parte_de_un_grupo_repre",
    "teatro", "danza", "musica", "circo", "artes_plasticas", "cuenteria",
    "esta_interesado_en_hacer_parte_de_un_grupo_repre_2",
    "ritmos_modernos_salsa_bachata", "danza_clasica", "danza_contemporanea",
    "danza_folklorica_colombiana",
    "cuenta_ud_con_una_empresa_que_de_respuesta_a_una",
    "ahorras_de_agua_en_la_ducha_y_o_al_cepillarse",
    "usas_bombillas_ahorradoras",
    "desconectas_el_cargador_del_celular_cuando_no_es",
    "apagas_las_luces_que_no_se_requieran",
):
    ENCUESTA_KIND[_c] = ("bool_sn",)
# las dos "servicio de energia/internet" NO son S/N (son categoricas: Permanente/
# Intermitente/Escaso), se corrigen aca a lookup en vez de booleano:
del ENCUESTA_KIND["el_lugar_donde_reside_cuenta_con_servicio_de_ene"]

for _c in ("sistemica", "multiple"):
    ENCUESTA_KIND[_c] = ("bool_nosi",)

for _c in ("edad", "en_escala_de_1_a_10_su_dominio_del_instrumento_m"):
    ENCUESTA_KIND[_c] = ("entero",)

ENCUESTA_KIND["estrato"] = ("estrato",)
ENCUESTA_KIND["fecha_encuesta"] = ("fecha",)
ENCUESTA_KIND["sexo"] = ("sexo",)
ENCUESTA_KIND["zona_de_residencia"] = ("zona_residencia",)
ENCUESTA_KIND["programa"] = ("programa",)
# Texto libre de alta cardinalidad, pero domino real detras (nombre de
# programa deseado, cual grupo/necesidad) -- se deduplica por normalize_text
# en vez de dejarlas 'texto' crudo.
# OJO: NO reusar dim_carrera aca -- es respuesta abierta ("que le hubiera
# gustado estudiar"), no el nombre real de un programa matriculado; mezclarla
# con dim_carrera la contaminaria con miles de valores que no son carreras.
ENCUESTA_KIND["por_favor_indique_el_programa_que_le_hubiera_gus"] = ("lookup_norm", "dim_programa_deseado")
ENCUESTA_KIND["seleccione_en_cual"] = ("lookup_norm", "dim_grupo_artes_cultura")
ENCUESTA_KIND["especifique_a_cual_grupo_deportivo"] = ("lookup_norm", "dim_grupo_deportivo")
ENCUESTA_KIND["que_necesidad_cubre"] = ("lookup_norm", "dim_necesidad")

_LOOKUP = {
    "tipo_caracterizacion": "dim_tipo_caracterizacion",
    "pais": "dim_pais",
    "departamento": "dim_departamento",
    "ciudad": "dim_ciudad",
    "estado_civil": "dim_estado_civil",
    "zona": "dim_zona",
    "cead": "dim_cead",
    "escuela": "dim_escuela",
    "sensorial": "dim_sensorial",
    "fisica": "dim_fisica",
    "cognitiva": "dim_cognitiva",
    "ajustes_razonables": "dim_ajustes_razonables",
    "sensorial_v2": "dim_sensorial_v2",
    "intelectual": "dim_intelectual",
    "fisica_v2": "dim_fisica_v2",
    "mental_psicosocial": "dim_mental_psicosocial",
    "talento_excepcional": "dim_talento_excepcional",
    "cual_es_su_tipo_de_vivienda_actual": "dim_tipo_vivienda",
    "con_quien_vive_actualmente": "dim_con_quien_vive",
    "cuantas_personas_conforman_su_grupo_familiar_inc": "dim_tamano_grupo_familiar",
    "cuantos_hijos_tiene": "dim_cuantos_hijos",
    "cuantas_personas_tiene_a_su_cargo": "dim_personas_a_cargo",
    "cual_es_el_maximo_nivel_de_escolaridad_de_su_pad": "dim_nivel_escolaridad",
    "cual_es_el_maximo_nivel_de_escolaridad_de_su_mad": "dim_nivel_escolaridad",
    "cuantos_hermanos_tiene": "dim_cuantos_hermanos",
    "cual_es_la_posicion_entre_sus_hermanos": "dim_posicion_hermanos",
    "tipo_de_colegio_donde_termino_su_bachillerato": "dim_tipo_colegio",
    "la_modalidad_en_la_que_obtuvo_su_grado_de_bachil": "dim_modalidad_bachillerato",
    "cual_fue_el_ultimo_nivel_de_estudios_cursado": "dim_nivel_estudios_previo",
    "cuanto_tiempo_lleva_sin_estudiar": "dim_tiempo_sin_estudiar",
    "cual_es_la_principal_razon_para_elegir_el_progra": "dim_razon_elegir_programa",
    "cual_es_la_principal_razon_para_estudiar_en_la_u": "dim_razon_estudiar_unad",
    "el_lugar_donde_reside_cuenta_con_servicio_de_ene": "dim_servicio_energia",
    "el_lugar_donde_reside_cuenta_con_servicio_de_int": "dim_servicio_internet",
    "su_uso_del_correo_electronico_es": "dim_uso_correo",
    "cual_es_el_medio_que_mas_utiliza_para_comunicars": "dim_medio_comunicacion",
    "cual_es_su_situacion_laboral_actual": "dim_situacion_laboral",
    "a_que_sector_economico_pertenece": "dim_sector_economico",
    "cual_es_el_caracter_juridico_de_la_empresa": "dim_caracter_juridico_empresa",
    "cual_es_el_cargo_que_ocupa": "dim_cargo",
    "cual_es_su_antiguedad_en_el_cargo_actual": "dim_antiguedad_cargo",
    "que_tipo_de_contrato_tiene_actualmente": "dim_tipo_contrato",
    "cuanto_suman_sus_ingresos_mensuales": "dim_rango_ingresos",
    "con_que_tiempo_cuenta_para_desarrollar_las_activ": "dim_tiempo_disponible",
    "que_tipo_de_empresa_es": "dim_tipo_empresa",
    "hace_cuanto_tiempo_constituyo_su_empresa": "dim_antiguedad_empresa",
    "de_donde_provienen_los_recursos_economicos_con_l": "dim_origen_recursos",
    "si_usted_interpreta_un_instrumento_musical_por_f": "dim_instrumento_musical",
    "en_que_temas_de_emprendimiento_le_gustaria_recib": "dim_tema_emprendimiento",
    "cuales_cree_que_son_las_causas_mas_frecuentes_de": "dim_causa_estres",
    "a_traves_de_que_estrategias_le_gustaria_conocer": "dim_estrategia_autocuidado",
    "que_temas_le_gustaria_abordar_en_la_unad_para_su": "dim_tema_crecimiento_personal",
    "como_define_la_educacion_ambiental": "dim_definicion_educacion_ambiental",
    "le_cuesta_expresar_sus_emociones_con_palabras": "dim_frecuencia_expresion_emociones",
    "como_reacciona_ante_un_cambio_imprevisto_aparent": "dim_reaccion_cambio",
    "cuando_esta_estresado_o_tienes_varias_preocupaci": "dim_manejo_estres",
    "cuando_tiene_poco_tiempo_para_el_desarrollo_de_s": "dim_manejo_tiempo",
    "con_respecto_a_su_actitud_frente_la_vida_como_se": "dim_actitud_vida",
    "que_hace_cuando_presenta_alguna_dificultad_o_dud": "dim_manejo_dificultad_academica",
    "cuando_esta_afrontando_una_dificultad_personal_l": "dim_manejo_dificultad_personal",
    "en_terminos_generales_esta_satisfecho_con_quien": "dim_satisfaccion_personal",
    "como_actua_frente_a_una_discusion": "dim_actitud_discusion",
    "como_reacciona_ante_las_siguientes_situaciones_s": "dim_reaccion_situacion_social",
    "puntaje": "dim_nivel_bmv",
    "competencias_digitales": "dim_nivel_bmv",
    "lectura_critica": "dim_nivel_bmv",
    "razonamiento_cuantitativo": "dim_nivel_bmv",
    "ingles": "dim_nivel_bmv",
    "biologia": "dim_nivel_bmv",
    "fisica_2": "dim_nivel_bmv",
    "quimica": "dim_nivel_bmv",
}
for _c, _dim in _LOOKUP.items():
    ENCUESTA_KIND[_c] = ("lookup", _dim)
# indigena: mismo problema que carrera/municipio, muchas variantes del mismo
# nombre solo por tildes/enye/espacios -> deduplicar por normalize_text.
ENCUESTA_KIND["indigena"] = ("lookup_norm", "dim_indigena")

ESTRATO_MAP = {
    "cero": 0, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6,
    "0": 0, "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6,
}
SEXO_MAP = {"m": "M", "masculino": "M", "f": "F", "femenino": "F",
            "i": "I", "intersexual": "I"}


def resolve_sexo(raw, sexo_cache):
    """Crudo (M/F/I, Masculino/Femenino/Intersexual...) -> dim_sexo.sexo_id.
    Compartido por caracterizacion y encuesta_respuesta (mismo dominio)."""
    v = clean_raw(raw)
    if v is None:
        return None
    codigo = SEXO_MAP.get(v.strip().lower())
    return sexo_cache.get(codigo) if codigo else None


def parse_estudiante_id(raw):
    """Id Estudiante de 8_Encuesta: texto plano en periodos <= 2035, pero desde
    2201 (2026) la fuente lo entrega en base64 ('MTQzNzAwNA==' -> '1437004').
    Intenta digito directo primero, si no decodifica base64 -> digito."""
    raw = (raw or "").strip()
    if raw.isdigit():
        return int(raw)
    try:
        decoded = base64.b64decode(raw, validate=True).decode("ascii")
    except Exception:
        return None
    return int(decoded) if decoded.isdigit() else None


def clean_raw(v):
    """Blanco o artefacto de exportacion tipo '[20]' / '[Sin dato]' -> None."""
    v = (v or "").strip()
    if not v or (v.startswith("[") and v.endswith("]")):
        return None
    return v


def clean_lugar(raw):
    """Como clean_raw, pero ademas desenvuelve '{...}': si es puro numero
    ('{00101002}') es un codigo interno sin resolver -> None (mismo criterio
    que '[NN]' en encuesta); si es texto ('{OTRO}', '{Quebec}') se conserva
    el contenido sin las llaves. Usado en departamento/municipio de matricula."""
    v = clean_raw(raw)
    if v is None:
        return None
    if v.startswith("{") and v.endswith("}"):
        inner = v[1:-1].strip()
        if inner.isdigit():
            return None
        v = inner
    return v


def resolve_dim(cur, dim_cache, dim_table, valor):
    cache = dim_cache.setdefault(dim_table, {})
    if valor not in cache:
        cur.execute(f"INSERT OR IGNORE INTO {dim_table} (valor) VALUES (?)", (valor,))
        cache[valor] = cur.execute(
            f"SELECT id FROM {dim_table} WHERE valor=?", (valor,)
        ).fetchone()[0]
    return cache[valor]


def normalize_text(s):
    """Mayusculas + sin tildes/diacriticos + espacios colapsados. Clave de
    deduplicacion para dominios de texto libre tipeado a mano (indigenas,
    carreras, municipios...) donde el mismo valor real aparece escrito con
    distintas tildes/enyes/espacios. No repara
    corrupcion irreversible: un '?' literal de fix_mojibake queda igual a
    proposito, no se adivina."""
    if s is None:
        return None
    s = unicodedata.normalize("NFKD", s)
    # combinantes (tildes NFKD) + formato/control invisibles (soft-hyphen U+00AD
    # y similares que aparecen mezclados en texto tipeado a mano en la fuente).
    s = "".join(c for c in s if not unicodedata.combining(c)
                and unicodedata.category(c) not in ("Cf", "Cc"))
    s = re.sub(r"\s+", " ", s).strip().upper()
    return s or None


def resolve_dim_normalized(cur, dim_cache, dim_table, valor):
    """Como resolve_dim, pero la clave de deduplicacion es normalize_text(valor)
    y ese texto normalizado es lo que se guarda como 'valor' en la dim_* --
    dos crudos que solo difieren en tildes/mayusculas/espacios caen en la
    misma fila."""
    key = normalize_text(valor)
    if key is None:
        return None
    return resolve_dim(cur, dim_cache, dim_table, key)


def resolve_zona_residencia(raw, cache):
    """Urbana/Rural -> dim_zona_residencia.id. Compartido por matricula y
    encuesta_respuesta (mismo dominio, valores identicos en ambas fuentes)."""
    v = clean_raw(raw)
    return cache.get(v.strip().upper()) if v is not None else None


def resolve_code(cur, cache, dim_table, code_col, raw):
    """Dominio chico y fijo (ver DIM_ESCUELA_MATRICULA/DIM_ZONA_MATRICULA):
    normalmente el codigo ya esta pre-cargado en cache; si aparece uno nuevo
    e inesperado se agrega sobre la marcha (id autogenerado)."""
    v = clean_raw(raw)
    if v is None:
        return None
    if v not in cache:
        cur.execute(f"INSERT OR IGNORE INTO {dim_table} ({code_col}) VALUES (?)", (v,))
        row = cur.execute(f"SELECT id FROM {dim_table} WHERE {code_col}=?", (v,)).fetchone()
        cache[v] = row[0] if row else None
    return cache[v]


_PAREN_SUFFIX_RE = re.compile(r"\s*((?:RES\.?\s+)?\([^()]*\))\s*$", re.I)
_ESP_PREFIX_RE = re.compile(r"^ESP\.\s*", re.I)

# Duplicados de dim_carrera que normalize_text() no atrapa (variacion real de
# redaccion/typo en la fuente, no tilde/mayuscula) -- reportados y fusionados
# a mano una vez. Se fijan aca para que sobrevivan
# un --rebuild: la clave normalizada de la izquierda se reescribe a la de la
# derecha antes de resolver contra dim_carrera.
CARRERA_ALIAS = {
    "ADMINISTRACION EMPRESAS": "ADMINISTRACION DE EMPRESAS",
    "TECNOLOGIA EN DESAROLLO DE SOFTWARE": "TECNOLOGIA EN DESARROLLO DE SOFTWARE",
}


def split_programa(raw):
    """'NOMBRE CARRERA (Resolucion 123)' -> ('NOMBRE CARRERA', '(Resolucion 123)').
    Sin parentesis final -> (raw, ''). Tambien se traga un 'RES'/'Res.' suelto
    justo antes del parentesis (ej. 'NOMBRE RES (19845)') para que no quede
    pegado al nombre base (error real detectado en dim_carrera)."""
    raw = raw.strip()
    m = _PAREN_SUFFIX_RE.search(raw)
    if m:
        return raw[:m.start()].strip(), m.group(1)
    return raw, ""


def canonicalize_carrera(base):
    """Nombre base de una carrera -> forma canonica para dim_carrera:
    'ESP.' expandido a 'ESPECIALIZACION', comas normalizadas, mayusculas,
    sin tildes (normalize_text). Normaliza 'en lo posible': no
    resuelve toda variacion de redaccion, solo abreviaturas/tildes/casing."""
    base = _ESP_PREFIX_RE.sub("ESPECIALIZACION ", base)
    base = re.sub(r"\s*,\s*", ", ", base)
    key = normalize_text(base)
    return CARRERA_ALIAS.get(key, key)


def resolve_carrera(cur, carrera_cache, raw_base):
    key = canonicalize_carrera(raw_base)
    if key is None:
        return None
    if key not in carrera_cache:
        cur.execute("INSERT OR IGNORE INTO dim_carrera (valor) VALUES (?)", (key,))
        carrera_cache[key] = cur.execute(
            "SELECT id FROM dim_carrera WHERE valor=?", (key,)
        ).fetchone()[0]
    return carrera_cache[key]


def resolve_programa(cur, carrera_cache, programa_cache, raw):
    """Texto crudo de programa -> dim_programa.id, pasando por dim_carrera
    (carrera deduplicada) + los datos_adicionales (parentesis) tal cual."""
    v = clean_raw(raw)
    if v is None:
        return None
    base, extra = split_programa(v)
    carrera_id = resolve_carrera(cur, carrera_cache, base)
    if carrera_id is None:
        return None
    key = (carrera_id, extra)
    if key not in programa_cache:
        cur.execute(
            "INSERT OR IGNORE INTO dim_programa (carrera_id, datos_adicionales) VALUES (?,?)",
            key,
        )
        programa_cache[key] = cur.execute(
            "SELECT id FROM dim_programa WHERE carrera_id=? AND datos_adicionales=?", key,
        ).fetchone()[0]
    return programa_cache[key]


def transform_encuesta_value(col, raw, cur, caches):
    """Convierte el valor crudo de una columna de encuesta segun su tipo
    normalizado (ver ENCUESTA_KIND). Columnas ausentes de ENCUESTA_KIND son
    texto libre y no pasan por aca (se insertan crudas, ver etl_encuesta).
    caches: dict con 'dim', 'sexo', 'zona_residencia', 'carrera', 'programa'
    (ver caches_iniciales())."""
    kind = ENCUESTA_KIND[col][0]
    v = clean_raw(raw)
    if kind == "bool_sn":
        if v is None:
            return None
        return 1 if v.strip().upper() == "S" else (0 if v.strip().upper() == "N" else None)
    if kind == "bool_nosi":
        if v is None:
            return None
        return 1 if v.strip().lower() == "si" else (0 if v.strip().lower() == "no" else None)
    if kind == "entero":
        return int(v) if v is not None and v.isdigit() else None
    if kind == "estrato":
        return ESTRATO_MAP.get(v.lower()) if v is not None else None
    if kind == "fecha":
        if v is not None and len(v) == 8 and v.isdigit():
            return f"{v[0:4]}-{v[4:6]}-{v[6:8]}"
        return None
    if kind == "sexo":
        return resolve_sexo(raw, caches["sexo"])
    if kind == "zona_residencia":
        return resolve_zona_residencia(raw, caches["zona_residencia"])
    if kind == "lookup":
        dim_table = ENCUESTA_KIND[col][1]
        return resolve_dim(cur, caches["dim"], dim_table, v) if v is not None else None
    if kind == "lookup_norm":
        dim_table = ENCUESTA_KIND[col][1]
        return resolve_dim_normalized(cur, caches["dim"], dim_table, v) if v is not None else None
    if kind == "carrera":
        return resolve_carrera(cur, caches["carrera"], v) if v is not None else None
    if kind == "programa":
        return resolve_programa(cur, caches["carrera"], caches["programa"], raw)
    raise ValueError(f"tipo desconocido para columna {col}: {kind}")


def caches_iniciales(cur):
    """Caches compartidas entre etl_matricula, etl_caracterizacion_pruebas y
    etl_encuesta -- precargadas desde lo ya guardado, para que una corrida
    incremental no vuelva a resolver lo que ya existe (misma idea que
    pregunta_cache) y para que sexo/carrera/programa queden consistentes
    entre las 3 fuentes."""
    return {
        "sexo": dict(cur.execute("SELECT codigo, sexo_id FROM dim_sexo")),
        "zona_residencia": {v.upper(): i for v, i in
                             cur.execute("SELECT valor, id FROM dim_zona_residencia")},
        "escuela_matricula": dict(cur.execute("SELECT codigo, id FROM dim_escuela_matricula")),
        "zona_matricula": dict(cur.execute("SELECT codigo, id FROM dim_zona_matricula")),
        "carrera": dict(cur.execute("SELECT valor, id FROM dim_carrera")),
        "programa": {(cid, extra): pid for cid, extra, pid in
                     cur.execute("SELECT carrera_id, datos_adicionales, id FROM dim_programa")},
        "dim": {},
    }


def build_encuesta_schema(con, first_path):
    rows = read_csv_latin1(first_path)
    grupo_row = rows[3]      # fila 4: encabezados de grupo (merged cells -> celdas vacias)
    pregunta_row = rows[4]   # fila 5: texto real de cada pregunta (142 columnas)

    # grupos distintos, en orden de aparicion
    grupo_names = []
    for c in grupo_row:
        c = c.strip()
        if c and c not in grupo_names:
            grupo_names.append(c)
    con.executemany(
        "INSERT INTO encuesta_grupo (nombre, orden) VALUES (?,?)",
        [(n, i) for i, n in enumerate(grupo_names)],
    )
    grupo_id_by_name = dict(con.execute("SELECT nombre, grupo_id FROM encuesta_grupo").fetchall())

    # mapeo aproximado columna -> grupo: la fila de grupo tiene otra longitud
    # (celdas fusionadas exportadas con distinto ancho), por lo que se ubica
    # por posicion proporcional. Es una aproximacion, no una alineacion
    # exacta columna a columna.
    grupo_forward_filled = []
    last = None
    for c in grupo_row:
        c = c.strip()
        if c:
            last = c
        grupo_forward_filled.append(last)

    n_grupo = len(grupo_row)
    n_pregunta = len(pregunta_row)

    columnas = []  # (orden_columna, columna_sql, texto_original, grupo_id)
    slug_key = "encuesta"
    for i, texto in enumerate(pregunta_row):
        texto = texto.strip() or f"columna_{i}"
        col_sql = slugify(texto, key=slug_key)
        approx_idx = min(n_grupo - 1, round(i * n_grupo / max(n_pregunta, 1)))
        grupo_nombre = grupo_forward_filled[approx_idx] if grupo_forward_filled else None
        gid = grupo_id_by_name.get(grupo_nombre)
        columnas.append((i, gid, col_sql, texto))
    # columna extra sin nombre, presente en los datos (143a), preservada cruda
    columnas.append((n_pregunta, None, ENCUESTA_EXTRA_COL,
                      "(columna sin encabezado en la fuente; valor crudo preservado)"))

    KIND_TIPO_DATO = {
        "bool_sn": "booleano", "bool_nosi": "booleano", "entero": "entero",
        "estrato": "entero", "fecha": "fecha", "sexo": "fk", "lookup": "fk",
        "lookup_norm": "fk", "zona_residencia": "fk", "programa": "fk", "carrera": "fk",
    }
    KIND_TABLA_FIJA = {
        "sexo": "dim_sexo", "zona_residencia": "dim_zona_residencia",
        "programa": "dim_programa", "carrera": "dim_carrera",
    }
    pregunta_rows = []
    for orden, gid, col_sql, texto in columnas:
        spec = ENCUESTA_KIND.get(col_sql)
        tipo_dato = KIND_TIPO_DATO.get(spec[0], "texto") if spec else "texto"
        tabla_dominio = None
        if spec:
            tabla_dominio = KIND_TABLA_FIJA.get(spec[0]) or (
                spec[1] if spec[0] in ("lookup", "lookup_norm") else None)
        pregunta_rows.append((orden, gid, col_sql, texto, tipo_dato, tabla_dominio))
    con.executemany(
        """INSERT INTO encuesta_pregunta
           (orden_columna, grupo_id, columna_sql, texto_original, tipo_dato, tabla_dominio)
           VALUES (?,?,?,?,?,?)""",
        pregunta_rows,
    )
    con.commit()

    # dim_* dinamicas para columnas 'lookup'/'lookup_norm' (dim_sexo,
    # dim_zona_residencia, dim_carrera, dim_programa ya existen, son estaticas
    # -- ver schema.sql).
    dim_tables = sorted({v[1] for v in ENCUESTA_KIND.values() if v[0] in ("lookup", "lookup_norm")})
    for dim_table in dim_tables:
        con.execute(f"""
            CREATE TABLE IF NOT EXISTS {dim_table} (
                id    INTEGER PRIMARY KEY AUTOINCREMENT,
                valor TEXT NOT NULL UNIQUE
            )
        """)
        if dim_table in DIM_SEED:
            con.executemany(
                f"INSERT OR IGNORE INTO {dim_table} (id, valor) VALUES (?,?)",
                DIM_SEED[dim_table],
            )
    con.commit()

    def coldef(col_sql):
        if col_sql == "id_estudiante":
            return f'"{col_sql}" INTEGER NOT NULL REFERENCES estudiante(id_estudiante)'
        spec = ENCUESTA_KIND.get(col_sql)
        if spec is None:
            return f'"{col_sql}" TEXT'
        kind = spec[0]
        if kind == "fecha":
            return f'"{col_sql}" TEXT'
        if kind == "sexo":
            return f'"{col_sql}" INTEGER REFERENCES dim_sexo(sexo_id)'
        if kind == "zona_residencia":
            return f'"{col_sql}" INTEGER REFERENCES dim_zona_residencia(id)'
        if kind in ("programa", "carrera"):
            tabla = "dim_programa" if kind == "programa" else "dim_carrera"
            return f'"{col_sql}" INTEGER REFERENCES {tabla}(id)'
        if kind in ("lookup", "lookup_norm"):
            return f'"{col_sql}" INTEGER REFERENCES {spec[1]}(id)'
        return f'"{col_sql}" INTEGER'  # bool_sn, bool_nosi, entero, estrato

    col_defs = ",\n    ".join(coldef(c[2]) for c in columnas)
    con.executescript(f"""
        CREATE TABLE encuesta_respuesta (
            encuesta_id INTEGER PRIMARY KEY AUTOINCREMENT,
            periodo_id  INTEGER NOT NULL REFERENCES periodo(periodo_id),
            {col_defs},
            UNIQUE (id_estudiante, periodo_id)
        );
        CREATE INDEX idx_encuesta_estudiante ON encuesta_respuesta(id_estudiante);
        CREATE INDEX idx_encuesta_periodo    ON encuesta_respuesta(periodo_id);
    """)
    con.commit()
    return [c[2] for c in columnas]  # nombres de columna en orden


def etl_encuesta(con, data_root, stats, caches):
    paths = sorted(glob.glob(os.path.join(data_root, "Caracterizacion", "8_Encuesta", "*.csv")))
    if not paths:
        return
    if table_exists(con, "encuesta_respuesta"):
        col_names = [r[0] for r in con.execute(
            "SELECT columna_sql FROM encuesta_pregunta ORDER BY orden_columna"
        )]
    else:
        col_names = build_encuesta_schema(con, paths[0])
    id_pos = col_names.index("id_estudiante")
    kind_pos = [(i, c) for i, c in enumerate(col_names) if c in ENCUESTA_KIND]

    placeholders = ",".join(["?"] * (1 + len(col_names)))  # periodo_id + columnas
    insert_sql = f"INSERT OR IGNORE INTO encuesta_respuesta (periodo_id, {', '.join(f'\"{c}\"' for c in col_names)}) VALUES ({placeholders})"

    cur = con.cursor()

    for path in paths:
        fname = os.path.basename(path)
        pm = re.search(r"periodo_(\d+)\.csv$", fname)
        if not pm:
            print(f"  ! nombre inesperado, se omite: {path}", file=sys.stderr)
            continue
        periodo_id = int(pm.group(1))
        if con.execute(
            "SELECT 1 FROM encuesta_respuesta WHERE periodo_id=? LIMIT 1", (periodo_id,)
        ).fetchone():
            stats["encuesta_files_omitidos"] += 1
            continue

        rows = read_csv_latin1(path)
        ensure_periodo(con, periodo_id, rows[1][0] if len(rows) > 1 else "")
        data = [r for r in rows[5:] if r and r[0].strip()]

        ids = set()
        insert_rows = []
        for row in data:
            vals = list(zip_longest(range(len(col_names)), row, fillvalue=""))
            vals = [v[1] if v[1] is not None else "" for v in vals][:len(col_names)]
            while len(vals) < len(col_names):
                vals.append("")
            sid = parse_estudiante_id(vals[id_pos])
            if sid is None:
                continue
            vals[id_pos] = str(sid)
            ids.add(sid)
            for i, c in kind_pos:
                vals[i] = transform_encuesta_value(c, vals[i], cur, caches)
            insert_rows.append((periodo_id, *vals))

        con.executemany("INSERT OR IGNORE INTO estudiante VALUES (?)", [(i,) for i in ids])
        con.executemany(insert_sql, insert_rows)
        con.commit()
        stats["encuesta_files"] += 1
        stats["encuesta_rows"] += len(insert_rows)
        print(f"  encuesta <- {fname}: {len(insert_rows)} filas")


# ---------------------------------------------------------------------------
# Validacion posterior
# ---------------------------------------------------------------------------

def validate(con):
    print("\n=== Validacion ===")
    checks = [
        ("estudiante", "SELECT COUNT(*) FROM estudiante"),
        ("matricula", "SELECT COUNT(*) FROM matricula"),
        ("caracterizacion", "SELECT COUNT(*) FROM caracterizacion"),
        ("pregunta", "SELECT COUNT(*) FROM pregunta"),
        ("caracterizacion_respuesta", "SELECT COUNT(*) FROM caracterizacion_respuesta"),
        ("encuesta_respuesta", "SELECT COUNT(*) FROM encuesta_respuesta"),
    ]
    for name, sql in checks:
        n = con.execute(sql).fetchone()[0]
        print(f"  {name}: {n:,}")

    orphans = con.execute(
        "SELECT COUNT(*) FROM matricula m LEFT JOIN estudiante e ON e.id_estudiante=m.id_estudiante WHERE e.id_estudiante IS NULL"
    ).fetchone()[0]
    print(f"  matricula huerfanas (sin estudiante): {orphans}")

    fk_off = con.execute("PRAGMA foreign_key_check").fetchall()
    print(f"  violaciones de FK: {len(fk_off)}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(os.path.dirname(HERE), "unad.db"))
    ap.add_argument("--data-root", default=os.path.dirname(HERE))
    ap.add_argument("--rebuild", action="store_true",
                     help="borra la base y reconstruye todo desde cero (por defecto: incremental, omite lo ya cargado)")
    args = ap.parse_args()

    if args.rebuild and os.path.exists(args.db):
        for ext in ("", "-wal", "-shm"):
            p = args.db + ext
            if os.path.exists(p):
                os.remove(p)

    modo = "RECONSTRUCCION COMPLETA" if args.rebuild else "incremental (omite periodos/archivos ya cargados)"
    print(f"Modo: {modo}\n")

    con = sqlite3.connect(args.db)
    con.execute("PRAGMA foreign_keys = OFF")  # se reactiva tras la carga masiva
    con.execute("PRAGMA journal_mode = WAL")
    con.execute("PRAGMA synchronous = OFF")

    with open(SCHEMA_SQL, encoding="utf-8") as f:
        con.executescript(f.read())

    load_dimensions(con)
    # Compartida entre las 3 fuentes: sexo/carrera/programa deben resolver al
    # mismo id sin importar por cual ETL entraron primero.
    caches = caches_iniciales(con.cursor())

    stats = dict(matricula_files=0, matricula_files_omitidos=0, matricula_rows=0,
                 prueba_files=0, prueba_files_omitidos=0, prueba_files_vacios=0,
                 prueba_respuestas=0,
                 encuesta_files=0, encuesta_files_omitidos=0, encuesta_rows=0)

    print("== Matricula (Estudiante/*) ==")
    etl_matricula(con, args.data_root, stats, caches)

    print("\n== Caracterizacion (pruebas 1-7, EAV) ==")
    etl_caracterizacion_pruebas(con, args.data_root, stats, caches)

    print("\n== Encuesta (8_Encuesta) ==")
    etl_encuesta(con, args.data_root, stats, caches)

    con.execute("PRAGMA foreign_keys = ON")

    print("\n== Vistas ==")
    with open(VIEWS_SQL, encoding="utf-8") as f:
        con.executescript(f.read())
    con.commit()
    print(f"  aplicado {VIEWS_SQL}")

    validate(con)

    print("\n=== Resumen ===")
    for k, v in stats.items():
        print(f"  {k}: {v:,}")

    con.close()
    print(f"\nBase de datos: {args.db}")


if __name__ == "__main__":
    main()
