#!/usr/bin/env python3
"""
Uso:
    python scripts/ask.py "de los estudiantes que no tienen internet en casa, cual es la retencion comparada con los que si?"
    python scripts/ask.py --model mistral-small:24b --max-steps 12 "..."
    python scripts/ask.py --selftest
"""
import argparse
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.request

OLLAMA_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "gpt-oss:20b"
# La base y CONVENCIONES.md con las convenciones del esquema viven en data/, junto a
# scripts/; si la base no está ahí, se busca en ../../data (árbol de trabajo original).
_RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_ROOT = os.path.normpath(next(
    (d for d in (os.path.join(_RAIZ, "data"), os.path.join(_RAIZ, "..", "..", "data"))
     if os.path.exists(os.path.join(d, "unad.db"))),
    os.path.join(_RAIZ, "data")))
DEFAULT_DB = os.path.join(DATA_ROOT, "unad.db")
REPO_ROOT = DATA_ROOT
ROW_LIMIT = 50          # filas por resultado de run_sql (se re-inyecta al contexto en cada paso)
RESULT_CHAR_LIMIT = 6000  # tope duro por resultado, por si las filas son anchas (encuesta_respuesta: 143 cols)
MAX_STEPS = 50
SQL_TIMEOUT_S = 120   # tope por consulta: un JOIN sin condicion sobre millones de filas no deja colgado al agente

_SAFE_START = re.compile(r"^\s*(WITH|SELECT)\b", re.I)
_TEMP_VIEW_START = re.compile(r"^\s*CREATE\s+TEMP(?:ORARY)?\s+VIEW\b", re.I)
_TEMP_VIEW_FULL = re.compile(r"^\s*CREATE\s+TEMP(?:ORARY)?\s+VIEW\s+(?:IF\s+NOT\s+EXISTS\s+)?\w+\s+AS\s+(WITH|SELECT)\b", re.I)
_CREATE_NONTEMP = re.compile(r"^\s*CREATE\b(?!\s+TEMP)", re.I)
_FORBIDDEN = re.compile(r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|ATTACH|PRAGMA|REPLACE|VACUUM)\b", re.I)


def is_select_only(sql: str) -> bool:
    """True si sql es lectura pura: una unica sentencia SELECT, WITH...SELECT,
    o CREATE TEMP VIEW ... AS SELECT (vista temporal de sesion, vive en
    memoria de la conexion, nunca toca unad.db -- para armar analisis en
    varios pasos). Cualquier otro CREATE (tabla, indice, vista permanente) o
    palabra clave de escritura queda rechazada."""
    sql = sql.strip().rstrip(";")
    if ";" in sql or not sql:
        return False
    if _TEMP_VIEW_START.match(sql):
        return bool(_TEMP_VIEW_FULL.match(sql)) and not _FORBIDDEN.search(sql)
    if _CREATE_NONTEMP.match(sql):
        return False
    return bool(_SAFE_START.match(sql)) and not _FORBIDDEN.search(sql)


def build_schema_context(con) -> str:
    schema = "\n\n".join(
        r[0] for r in con.execute(
            "SELECT sql FROM sqlite_master WHERE type IN ('table','view') AND sql IS NOT NULL"
        )
    )
    mapeo = "\n".join(
        f"{c} = {t}" for c, t in con.execute(
            "SELECT columna_sql, texto_original FROM encuesta_pregunta ORDER BY orden_columna"
        )
    )
    convenciones = ""
    ruta = os.path.join(REPO_ROOT, "CONVENCIONES.md")
    if os.path.exists(ruta):
        with open(ruta, encoding="utf-8") as f:
            convenciones = f.read()
    return (
        f"-- Esquema completo (tablas y vistas):\n{schema}\n\n"
        f"-- encuesta_respuesta: columna_sql -> pregunta original de la encuesta:\n{mapeo}\n\n"
        f"-- Convenciones y trampas del esquema (convenciones del proyecto):\n{convenciones}\n"
    )


RUN_SQL_TOOL = {
    "type": "function",
    "function": {
        "name": "run_sql",
        "description": (
            "Ejecuta UNA sentencia SQL de solo lectura contra unad.db y "
            "devuelve las filas (separadas por tabulador): SELECT, "
            "WITH...SELECT, o CREATE TEMP VIEW nombre AS SELECT ... para "
            "guardar un resultado intermedio y reusarlo (con JOIN) en los "
            "siguientes llamados dentro de este mismo analisis -- util cuando "
            "el analisis tiene varias etapas (p.ej. armar primero una vista "
            "temporal con una cohorte o un flag calculado, y despues cruzarla "
            "con otras tablas). La vista temporal desaparece al terminar la "
            "sesion, nunca se guarda en unad.db. No se acepta nada que no sea "
            "SELECT/WITH/CREATE TEMP VIEW."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "SELECT, WITH...SELECT, o CREATE TEMP VIEW nombre AS SELECT ... a ejecutar.",
                },
            },
            "required": ["query"],
        },
    },
}


def make_run_sql(con, timeout_s: float = SQL_TIMEOUT_S):
    def run_sql(query: str) -> str:
        if not is_select_only(query):
            return "ERROR: solo se permite SELECT, WITH...SELECT, o CREATE TEMP VIEW ... AS SELECT."
        limite = time.monotonic() + timeout_s
        # SQLite llama al handler cada 10.000 instrucciones; devolver True interrumpe la consulta
        con.set_progress_handler(lambda: time.monotonic() > limite, 10_000)
        try:
            cur = con.execute(query)
            rows = cur.fetchmany(ROW_LIMIT) if cur.description else []
        except sqlite3.OperationalError as e:
            if "interrupted" in str(e):
                return f"ERROR SQL: la consulta supero {timeout_s:g} s y se cancelo; acotala con filtros o JOIN por clave."
            return f"ERROR SQL: {e}"
        except sqlite3.Error as e:
            return f"ERROR SQL: {e}"
        finally:
            con.set_progress_handler(None, 0)
        if cur.description is None:
            return "(consulta ejecutada, sin columnas de resultado)"
        cols = [d[0] for d in cur.description]
        out = ["\t".join(cols)]
        out += ["\t".join("" if v is None else str(v) for v in r) for r in rows]
        if len(rows) == ROW_LIMIT:
            out.append(f"... (truncado a {ROW_LIMIT} filas, agrega WHERE/GROUP BY/LIMIT para acotar)")
        text = "\n".join(out) if rows else "(sin filas)"
        return text[:RESULT_CHAR_LIMIT]

    return run_sql


def selftest():
    assert is_select_only("SELECT 1")
    assert is_select_only("  with x as (select 1) select * from x ")
    assert is_select_only("CREATE TEMP VIEW v1 AS SELECT 1 AS n")
    assert is_select_only("create temporary view if not exists v1 as with x as (select 1) select * from x")
    assert not is_select_only("SELECT 1; DROP TABLE estudiante")
    assert not is_select_only("DELETE FROM matricula")
    assert not is_select_only("PRAGMA table_info(matricula)")
    assert not is_select_only("CREATE TABLE t (a INTEGER)")
    assert not is_select_only("CREATE VIEW v1 AS SELECT 1")  # vista permanente, no TEMP
    assert not is_select_only("CREATE TEMP TABLE t (a INTEGER)")  # tabla, no vista

    con = sqlite3.connect(":memory:")
    con.execute("CREATE TABLE t (a INTEGER)")
    con.executemany("INSERT INTO t VALUES (?)", [(1,), (2,)])
    run_sql = make_run_sql(con)
    assert run_sql("SELECT * FROM t") == "a\n1\n2"
    assert run_sql("DELETE FROM t").startswith("ERROR")
    run_sql("CREATE TEMP VIEW v_doble AS SELECT a * 2 AS a2 FROM t")
    assert run_sql("SELECT * FROM v_doble ORDER BY a2") == "a2\n2\n4"
    lento = make_run_sql(con, timeout_s=0.2)
    assert "se cancelo" in lento("WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n+1 FROM r) SELECT max(n) FROM r")
    assert run_sql("SELECT count(*) FROM t") == "count(*)\n2"   # el handler no queda pegado
    print("selftest ok")


_SIN_THINK = set()   # modelos que rechazan "think" (p.ej. mistral-small:24b)


def ollama_chat(model: str, messages: list, options: dict | None = None) -> dict:
    body = {
        "model": model,
        "stream": False,
        "messages": messages,
        "tools": [RUN_SQL_TOOL],
        # Ollama trunca a 2048 tokens por defecto -- el esquema+convenciones solo
        # ya pasan eso. Sin esto el modelo pierde la pregunta/tool calls previos.
        "options": {"num_ctx": 32768, **(options or {})},
    }
    if model not in _SIN_THINK:
        body["think"] = True
    req = urllib.request.Request(OLLAMA_URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=600) as resp:
            return json.load(resp)["message"]
    except urllib.error.HTTPError as e:
        if "think" in body and "does not support thinking" in e.read().decode(errors="replace"):
            _SIN_THINK.add(model)
            return ollama_chat(model, messages, options)
        raise


def run_agent(model: str, system: str, question: str, con, max_steps: int, options: dict | None = None) -> dict:
    """Imprime la traza y devuelve un registro: consultas, conclusion, pasos (para evaluacion/evaluar.py)."""
    run_sql = make_run_sql(con)
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": question},
    ]
    registro = {"consultas": [], "conclusion": None, "pasos": 0}
    for step in range(1, max_steps + 1):
        msg = ollama_chat(model, messages, options)
        messages.append(msg)
        registro["pasos"] = step

        tool_calls = msg.get("tool_calls")
        if not tool_calls:
            if msg.get("thinking"):
                print(f"-- razonamiento:\n{msg['thinking']}\n")
            print(f"-- conclusion (paso {step}):\n{msg.get('content', '')}")
            registro["conclusion"] = msg.get("content", "")
            return registro

        for call in tool_calls:
            query = call["function"]["arguments"].get("query", "")
            print(f"-- SQL [paso {step}]:\n{query}\n")
            result = run_sql(query)
            print(f"{result}\n")
            registro["consultas"].append({"sql": query, "error": result.startswith("ERROR"), "resultado": result[:1000]})
            messages.append({"role": "tool", "tool_name": "run_sql", "content": result})

    print(f"-- se alcanzo el limite de {max_steps} pasos sin una conclusion final.")
    return registro


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pregunta", nargs="?")
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--max-steps", type=int, default=MAX_STEPS)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return
    if not args.pregunta:
        ap.error("falta la pregunta")

    # mode=ro: SQLite rechaza a nivel de archivo cualquier escritura sobre
    # unad.db (INSERT/UPDATE/CREATE TABLE...) pase lo que pase con el regex de
    # is_select_only -- defensa en profundidad. OJO: a diferencia de un
    # PRAGMA query_only, mode=ro SI permite CREATE TEMP VIEW (vive en la
    # conexion, no en el archivo) -- eso es lo que habilita vistas temporales
    # sin abrir la puerta a escribir la base real.
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    run_agent(args.model, build_system(con), args.pregunta, con, args.max_steps)


# v2: ajustes deducidos SOLO de los dos errores de la prueba piloto (Fase 3, Q11 y Q24),
# no del resto del banco, para no sobreajustar las instrucciones a la evaluación.
AJUSTES_PILOTO = (
    "\n\nAntes de dar la conclusion final: (1) relee la pregunta y comprueba que tu "
    "ultima consulta aplica TODOS los filtros que menciona (escuela, zona, periodo o "
    "anio, nivel, programa, etc.); si falta alguno, corrigela y vuelve a ejecutarla. "
    "(2) Para preguntas de retencion usa una sola fuente: v_target_desercion_temprana "
    "si solo necesitas atributos de la matricula, o vf_desercion_features si el "
    "atributo viene de la encuesta de caracterizacion (estrato, hijos, internet, "
    "discapacidad, grupo poblacional, modalidad del bachillerato...); no mezcles "
    "vistas ni recalcules la cohorte a mano. (3) En la conclusion indica que vista o "
    "definicion usaste y cualquier supuesto, y si aparece un valor sin significado "
    "documentado (por ejemplo un codigo 0 en una escala que empieza en 1), reportalo "
    "aparte y advierte que su significado no esta definido."
)


def build_system(con, version: int = 2) -> str:
    return (
        "Sos un analista de datos que responde preguntas sobre la base "
        "unad.db (estudiantes UNAD) usando la herramienta run_sql. Podes "
        "llamarla varias veces: explora, une tablas con JOIN via las FK del "
        "esquema (o mejor, usa las vistas v_*/vf_* que ya resuelven esos "
        "JOIN), verifica numeros parciales, y recien cuando tengas evidencia "
        "suficiente da una conclusion final en espanol, breve y con los "
        "numeros que la respaldan -- no repitas tablas crudas en la "
        "conclusion, interpretalas. Para un analisis de varias etapas podes "
        "armar una CREATE TEMP VIEW con un resultado intermedio (una cohorte, "
        "un flag calculado) y despues hacerle JOIN en los pasos siguientes, "
        "en vez de repetir la misma subconsulta cada vez. Si una pregunta no "
        "se puede responder con los datos disponibles, decilo explicitamente "
        "en vez de inventar. Regla de control de divulgacion (k-anonimato): "
        "si la respuesta desagrega por una combinacion de cuasi-identificadores "
        "(edad, sexo, municipio, programa, zona, u otra combinacion equivalente) "
        "nunca reportes un grupo con menos de 5 estudiantes -- agrega esos grupos "
        "pequenos en una categoria conjunta (p.ej. 'grupos con menos de 5') o sube "
        "un nivel de agregacion, en vez de mostrar el conteo exacto de un grupo "
        "singularizado." + (AJUSTES_PILOTO if version >= 2 else "") + "\n\n" + build_schema_context(con)
    )


if __name__ == "__main__":
    main()
