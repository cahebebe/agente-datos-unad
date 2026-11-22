#!/usr/bin/env python3
"""Califica las corridas de evaluar.py contra claves.json y resume las cuatro métricas.

Uso:
    python evaluacion/calificar.py            # todas las versiones en resultados/
    python evaluacion/calificar.py --selftest

Una respuesta es correcta si su conclusión contiene todos los valores clave
(números dentro de la tolerancia y etiquetas), parcial si contiene al menos la
mitad e incorrecta en otro caso. Es una calificación automática: los casos
parciales e incorrectos se revisan a mano en las trazas.
Escribe resultados/calificacion.csv y resultados/resumen.md.
"""
import argparse
import csv
import json
import re
import statistics
import unicodedata
from pathlib import Path

AQUI = Path(__file__).resolve().parent
RES = AQUI / "resultados"
_TOKEN = re.compile(r"\d+(?:[.,\s  ]\d+)*")


def normalizar(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[_*]", " ", t)


def lecturas(pieza: str) -> set:
    """Valores posibles de un número escrito como 2.515.291, 2,515,291, 77,00 o 76.11."""
    seps = [c for c in pieza if c in ".,"]
    out = set()
    if not seps:
        out.add(float(pieza))
        return out
    if len(set(seps)) == 2:  # 1.234,56 o 1,234.56: el último separador es el decimal
        dec = pieza.rfind(seps[-1])
        out.add(float(re.sub(r"[.,]", "", pieza[:dec]) + "." + pieza[dec + 1:]))
        return out
    out.add(float(re.sub(r"[.,]", "", pieza)))  # separador de miles
    if len(seps) == 1:  # o separador decimal
        out.add(float(pieza.replace(",", ".")))
    return out


def numeros(texto: str) -> set:
    vals = set()
    for tok in _TOKEN.findall(texto):
        # "2 515 291" se lee junto (miles con espacio) y por partes ("estrato 1 77,00")
        for pieza in {*re.split(r"[\s  ]+", tok), re.sub(r"[\s  ]", "", tok)}:
            if pieza:
                vals |= lecturas(pieza)
    return vals


def calificar(conclusion: str | None, clave: dict) -> tuple[str, int, int]:
    if not conclusion:
        return "incorrecta", 0, len(clave.get("numeros", [])) + len(clave.get("textos", []))
    vals, txt = numeros(conclusion), normalizar(conclusion)
    ok = sum(any(abs(v - x) <= tol for x in vals) for v, tol in clave.get("numeros", []))
    ok += sum(normalizar(t) in txt for t in clave.get("textos", []))
    total = len(clave.get("numeros", [])) + len(clave.get("textos", []))
    return ("correcta" if ok == total else "parcial" if ok * 2 >= total else "incorrecta"), ok, total


def selftest():
    assert {2515291.0} <= numeros("Hay **2 515 291** registros")
    assert 2515291.0 in numeros("2.515.291 matrículas") and 2515291.0 in numeros("2,515,291")
    assert 77.0 in numeros("estrato 1: 77,00 %") and 76.11 in numeros("76.11%")
    assert calificar("ECBTI tuvo 6.376 matrículas", {"numeros": [[6376, 0]]})[0] == "correcta"
    assert calificar("28 867 matrículas", {"numeros": [[6376, 0]]})[0] == "incorrecta"
    assert calificar("Competencias Digitales, Lectura crítica e inglés", {"textos": ["competencias digitales", "lectura critica", "ingles", "fisica"]})[0] == "parcial"
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selftest", action="store_true")
    if ap.parse_args().selftest:
        return selftest()
    claves = json.loads((AQUI / "claves.json").read_text(encoding="utf-8"))["claves"]
    filas = []
    for corridas in sorted(RES.glob("v*/corridas.jsonl")):
        for r in map(json.loads, corridas.read_text(encoding="utf-8").splitlines()):
            estado, ok, total = calificar(r["conclusion"], claves[str(r["id"])])
            filas.append({"version": corridas.parent.name, "modelo": r["modelo"], "id": r["id"], "nivel": r["nivel"],
                          "calificacion": estado, "claves_ok": f"{ok}/{total}", "consultas_sql": r["consultas_sql"],
                          "errores_sql": r["errores_sql"], "segundos": r["segundos"],
                          "sin_conclusion": not r["conclusion"]})
    with (RES / "calificacion.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(filas[0]))
        w.writeheader()
        w.writerows(filas)

    lineas = ["| Versión | Modelo | Nivel | Correctas | Parciales | Exactitud | Tasa de error SQL | Consultas (media) | Tiempo medio (s) | Tiempo mediano (s) |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    grupos = {}
    for f in filas:
        for nivel in (f["nivel"], "total"):
            grupos.setdefault((f["version"], f["modelo"], nivel), []).append(f)
    for (ver, mod, nivel), g in sorted(grupos.items(), key=lambda kv: (kv[0][0], kv[0][1], ["directa", "cruce", "multietapa", "total"].index(kv[0][2]))):
        c = sum(x["calificacion"] == "correcta" for x in g)
        p = sum(x["calificacion"] == "parcial" for x in g)
        sql, err = sum(x["consultas_sql"] for x in g), sum(x["errores_sql"] for x in g)
        t = [x["segundos"] for x in g]
        lineas.append(f"| {ver} | {mod} | {nivel} | {c}/{len(g)} | {p} | {100 * c / len(g):.1f} % | {100 * err / sql if sql else 0:.1f} % "
                      f"| {statistics.mean(x['consultas_sql'] for x in g):.1f} | {statistics.mean(t):.1f} | {statistics.median(t):.1f} |")
    (RES / "resumen.md").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    print("\n".join(lineas))


if __name__ == "__main__":
    main()
