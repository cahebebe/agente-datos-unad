#!/usr/bin/env python3
"""Protocolo de perfilamiento y calidad de datos (diagnóstico situacional).

Ejecuta, en modo solo lectura sobre unad.db, las mediciones del instrumento:
completitud, rangos válidos, cobertura temporal, cruce entre fuentes y riesgo
de reidentificación (k-anonimato sobre cuasi-identificadores).
Uso: python3 diagnostico.py [ruta_unad.db]
"""
import sqlite3
import sys
from pathlib import Path

DB = sys.argv[1] if len(sys.argv) > 1 else str(Path(__file__).resolve().parents[3] / "data" / "unad.db")
con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
q = lambda sql: con.execute(sql).fetchall()


def pct(a, b):
    return f"{100 * a / b:.2f}%" if b else "n/a"


print("## 1. Completitud de matricula (% de valores nulos por columna)")
cols = ["edad", "sexo", "estrato_social", "zona_residencia", "escuela", "programa",
        "zona", "centro", "departamento_residencia", "municipio_residencia"]
total = q("SELECT COUNT(*) FROM matricula")[0][0]
for c in cols:
    n = q(f"SELECT COUNT(*) FROM matricula WHERE {c} IS NULL")[0][0]
    print(f"{c}\t{n}\t{pct(n, total)}")
print(f"TOTAL\t{total}")

print("\n## 2. Rangos válidos")
edad_fuera = q("SELECT COUNT(*) FROM matricula WHERE edad IS NOT NULL AND (edad < 14 OR edad > 90)")[0][0]
print(f"edad fuera de [14,90]\t{edad_fuera}\t{pct(edad_fuera, total)}")
print("edad min/max/prom\t", q("SELECT MIN(edad), MAX(edad), ROUND(AVG(edad),1) FROM matricula")[0])
estr = q("SELECT COUNT(*) FROM matricula WHERE estrato_social NOT BETWEEN 0 AND 6")[0][0]
print(f"estrato fuera de [0,6]\t{estr}")
print("estrato distribución\t", q("SELECT estrato_social, COUNT(*) FROM matricula GROUP BY 1 ORDER BY 1"))

print("\n## 3. Cobertura temporal (matrículas y periodos por año)")
for r in q("""SELECT p.anio, COUNT(DISTINCT p.periodo_id), COUNT(*), COUNT(DISTINCT m.id_estudiante)
              FROM matricula m JOIN periodo p USING(periodo_id) GROUP BY 1 ORDER BY 1"""):
    print("\t".join(map(str, r)))

print("\n## 4. Cruce entre fuentes")
est = q("SELECT COUNT(*) FROM estudiante")[0][0]
con_mat = q("SELECT COUNT(DISTINCT id_estudiante) FROM matricula")[0][0]
con_enc = q("SELECT COUNT(DISTINCT id_estudiante) FROM encuesta_respuesta")[0][0]
ambos = q("""SELECT COUNT(*) FROM (SELECT DISTINCT id_estudiante FROM matricula
             INTERSECT SELECT DISTINCT id_estudiante FROM encuesta_respuesta)""")[0][0]
print(f"estudiantes\t{est}\ncon matrícula\t{con_mat}\ncon encuesta\t{con_enc}")
print(f"matriculados con encuesta\t{ambos}\t{pct(ambos, con_mat)}")
print("violaciones FK\t", len(q("PRAGMA foreign_key_check")))

print("\n## 5. Riesgo de reidentificación (k-anonimato, periodo más reciente)")
# k se calcula sobre un solo periodo; el riesgo acumulado entre periodos sería mayor
per = q("SELECT MAX(periodo_id) FROM matricula")[0][0]
n_per = q(f"SELECT COUNT(*) FROM matricula WHERE periodo_id={per}")[0][0]
print(f"periodo\t{per}\tregistros\t{n_per}")
combos = {
    "municipio": "municipio_residencia",
    "sexo+municipio": "sexo, municipio_residencia",
    "sexo+municipio+programa": "sexo, municipio_residencia, programa",
    "edad+sexo+municipio": "edad, sexo, municipio_residencia",
    "edad+sexo+municipio+programa": "edad, sexo, municipio_residencia, programa",
}
for nombre, g in combos.items():
    k1, k5, clases = q(f"""SELECT SUM(n=1), SUM(CASE WHEN n<5 THEN n END), COUNT(*) FROM
                          (SELECT COUNT(*) n FROM matricula WHERE periodo_id={per} GROUP BY {g})""")[0]
    print(f"{nombre}\tclases={clases}\tk=1: {k1} ({pct(k1, n_per)})\tk<5: {k5} ({pct(k5 or 0, n_per)})")

print("\n## 6. Encuesta: columnas con mayor proporción de vacíos")
enc_cols = [r[1] for r in q("PRAGMA table_info(encuesta_respuesta)") if r[1] not in ("encuesta_id", "id_estudiante", "periodo_id")]
enc_total = q("SELECT COUNT(*) FROM encuesta_respuesta")[0][0]
sums = ", ".join(f"SUM({c} IS NULL OR {c} = '')" for c in enc_cols)
vac = sorted(zip(enc_cols, q(f"SELECT {sums} FROM encuesta_respuesta")[0]), key=lambda x: -x[1])
completas = sum(1 for _, v in vac if v == 0)
print(f"encuestas\t{enc_total}\tcolumnas\t{len(enc_cols)}\tcolumnas 100% completas\t{completas}")
for c, v in vac[:8]:
    print(f"{c}\t{pct(v, enc_total)}")
