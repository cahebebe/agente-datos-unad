#!/usr/bin/env python3
"""Corre el banco de preguntas contra uno o varios modelos con el agente de scripts/ask.py.

Uso:
    python evaluacion/evaluar.py --version 2           # los dos modelos, las 30 preguntas
    python evaluacion/evaluar.py --modelos gpt-oss:20b --ids 2 11 24

Por cada (modelo, pregunta) guarda la traza en resultados/v<version>/trazas/ y una línea en
resultados/v<version>/corridas.jsonl con las consultas, los errores SQL, los pasos, el tiempo
y la conclusión. Lo ya corrido se salta, así que se puede interrumpir y retomar.
La exactitud no se calcula acá: se califica después contra respuesta_esperada.
"""
import argparse
import contextlib
import io
import json
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "scripts"))
import ask  # noqa: E402

BANCO = AQUI / "banco_preguntas.json"
SALIDA = AQUI / "resultados"
MODELOS = ["gpt-oss:20b", "mistral-small:24b"]
MAX_PASOS = 20
# mismas condiciones para los dos modelos: decodificación determinista y semilla fija
OPCIONES = {"temperature": 0, "seed": 42, "num_predict": 4096}   # tope de tokens por respuesta: corta bucles de repetición


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--modelos", nargs="+", default=MODELOS)
    ap.add_argument("--ids", nargs="+", type=int)
    ap.add_argument("--version", type=int, choices=[1, 2], default=2, help="instrucciones del agente: 1 inicial, 2 ajustada tras el piloto")
    args = ap.parse_args()
    salida = SALIDA / f"v{args.version}"

    preguntas = json.loads(BANCO.read_text(encoding="utf-8"))["preguntas"]
    if args.ids:
        preguntas = [q for q in preguntas if q["id"] in args.ids]
    (salida / "trazas").mkdir(parents=True, exist_ok=True)
    corridas = salida / "corridas.jsonl"
    hechas = set()
    if corridas.exists():
        hechas = {(r["modelo"], r["id"]) for r in map(json.loads, corridas.read_text(encoding="utf-8").splitlines())}

    con = sqlite3.connect(f"file:{ask.DEFAULT_DB}?mode=ro", uri=True)
    system = ask.build_system(con, args.version)

    for modelo in args.modelos:
        # calentamiento: la carga del modelo en la GPU no se cuenta en el tiempo de la primera pregunta
        ask.ollama_chat(modelo, [{"role": "user", "content": "hola"}], OPCIONES)
        for q in preguntas:
            if (modelo, q["id"]) in hechas:
                continue
            # conexión nueva por pregunta: las vistas temporales de una no contaminan la siguiente
            con = sqlite3.connect(f"file:{ask.DEFAULT_DB}?mode=ro", uri=True)
            traza, inicio, t0 = io.StringIO(), datetime.now().astimezone().isoformat(timespec="seconds"), time.perf_counter()
            try:
                with contextlib.redirect_stdout(traza):
                    reg = ask.run_agent(modelo, system, q["pregunta"], con, MAX_PASOS, OPCIONES)
                falla = None
            except Exception as e:  # timeout de Ollama u otro: queda registrado como fallo de la corrida
                reg, falla = {"consultas": [], "conclusion": None, "pasos": 0}, f"{type(e).__name__}: {e}"
            segundos = round(time.perf_counter() - t0, 1)
            fila = {"version": args.version, "modelo": modelo, "id": q["id"], "nivel": q["nivel"], "inicio": inicio, "segundos": segundos,
                    "consultas_sql": len(reg["consultas"]), "errores_sql": sum(c["error"] for c in reg["consultas"]),
                    "pasos": reg["pasos"], "limite_alcanzado": reg["conclusion"] is None and falla is None,
                    "falla": falla, "conclusion": reg["conclusion"], "consultas": reg["consultas"]}
            nombre = f"Q{q['id']:02d}_{modelo.replace(':', '-')}.txt"
            (salida / "trazas" / nombre).write_text(
                f"PREGUNTA (Q{q['id']}): {q['pregunta']}\nMODELO: {modelo}\nINICIO: {inicio}\n"
                f"{traza.getvalue()}{'FALLA: ' + falla + chr(10) if falla else ''}TIEMPO_TOTAL_S: {segundos}\n", encoding="utf-8")
            with corridas.open("a", encoding="utf-8") as f:
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
            print(f"{modelo} Q{q['id']:02d} {segundos:7.1f}s sql={fila['consultas_sql']} err={fila['errores_sql']} "
                  f"{'FALLA ' + falla if falla else 'LIMITE' if fila['limite_alcanzado'] else 'ok'}", flush=True)


if __name__ == "__main__":
    main()
