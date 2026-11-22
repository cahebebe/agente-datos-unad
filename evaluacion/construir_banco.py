#!/usr/bin/env python3
"""Construye el banco de evaluación a partir de cifras oficiales de la UNAD.

Cada ítem parte de una cifra publicada en un documento oficial de rendición de cuentas
(sig.unad.edu.co/rendicion-de-cuentas), que se plantea como hipótesis: los datos abiertos
consolidados en unad.db reproducen esa cifra. La pregunta del ítem es la que recibe el agente,
la consulta SQL de referencia calcula la respuesta sobre unad.db (contra ella se califica al
agente) y el contraste compara esa respuesta con la cifra oficial.

Criterio del contraste: cada valor se sostiene si lo calculado está entre el 95 % y el 105 % de
la cifra oficial; la hipótesis se sostiene si todos sus valores se sostienen, se sostiene
parcialmente si al menos la mitad lo hace y no se sostiene en otro caso.

Uso: python evaluacion/construir_banco.py   (escribe banco_preguntas.json y claves.json)
"""
import json
import sqlite3
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "scripts"))
import ask  # noqa: E402

FUENTES = {
    "UNAD (2021)": "Universidad Nacional Abierta y a Distancia. (2021). Balance social de gestión 2020.",
    "UNAD (2023)": "Universidad Nacional Abierta y a Distancia. (2023). Balance social de gestión 2022.",
    "UNAD (2024)": "Universidad Nacional Abierta y a Distancia. (2024). Balance social de gestión 2023.",
    "UNAD (2025)": "Universidad Nacional Abierta y a Distancia. (2025). Balance social de gestión 2024.",
    "UNAD (2026a)": "Universidad Nacional Abierta y a Distancia. (2026a). Balance de gestión 2025: Proyecto 5.",
    "UNAD (2026b)": "Universidad Nacional Abierta y a Distancia. (2026b). Balance de gestión 2025: Proyecto 6.",
}

ZONAS = ["ZAO", "ZCAR", "ZCBC", "ZCBOY", "ZCORI", "ZCSUR", "ZOCC", "ZSUR"]
NIVELES = ["Tecnologica", "Profesional", "Especializacion", "Maestria"]


def estudiantes_anio(anio):
    return f"SELECT '{anio}', COUNT(DISTINCT id_estudiante) FROM v_matricula WHERE periodo_anio = {anio};"


def nuevos_por_zona(anio):
    return ("SELECT m.zona_codigo, COUNT(DISTINCT t.id_estudiante) FROM v_target_desercion_temprana t "
            "JOIN v_matricula m ON m.id_estudiante = t.id_estudiante AND m.periodo_id = t.primer_periodo "
            f"WHERE t.anio_ingreso = {anio} GROUP BY m.zona_codigo ORDER BY m.zona_codigo;")


def retencion_por_nivel(anio, semestre):
    return ("SELECT m.nivel, ROUND(100.0 * AVG(t.retencion), 2) FROM v_target_desercion_temprana t "
            "JOIN v_matricula m ON m.id_estudiante = t.id_estudiante AND m.periodo_id = t.primer_periodo "
            f"WHERE t.anio_ingreso = {anio} AND t.semestre_ingreso = {semestre} GROUP BY m.nivel ORDER BY m.nivel;")


SIN_INTERNET = "e.el_lugar_donde_reside_cuenta_con_servicio_de_int = 2"  # dim_servicio_internet 2: 1 o 2 días por semana

# (id, nivel, pregunta, hipótesis, fuente, página, cifras oficiales {etiqueta: valor}, sql, tolerancia de la clave)
# Las consultas devuelven filas (etiqueta, valor) o (etiqueta, valor_clave, valor_contraste) cuando la clave es un conteo
# y la cifra oficial un porcentaje.
ITEMS = [
    (1, "directa", "¿Cuántos estudiantes distintos estuvieron matriculados en la UNAD durante 2019?",
     "Los datos abiertos registran para 2019 los 107.215 estudiantes matriculados que reporta la UNAD.",
     "UNAD (2023)", "13", {"2019": 107215}, estudiantes_anio(2019), 0),
    (2, "directa", "¿Cuántos estudiantes distintos estuvieron matriculados en la UNAD durante 2020?",
     "Los datos abiertos registran para 2020 los 116.874 estudiantes matriculados que reporta la UNAD.",
     "UNAD (2023)", "13", {"2020": 116874}, estudiantes_anio(2020), 0),
    (3, "directa", "¿Cuántos estudiantes distintos estuvieron matriculados en la UNAD durante 2021?",
     "Los datos abiertos registran para 2021 los 134.818 estudiantes matriculados que reporta la UNAD.",
     "UNAD (2023)", "13", {"2021": 134818}, estudiantes_anio(2021), 0),
    (4, "directa", "¿Cuántos estudiantes distintos estuvieron matriculados en la UNAD durante 2023?",
     "Los datos abiertos registran para 2023 los 185.254 estudiantes del Sistema de Educación Superior que reporta la UNAD.",
     "UNAD (2024)", "60", {"2023": 185254}, estudiantes_anio(2023), 0),
    (5, "directa", "¿Cuántas escuelas académicas distintas aparecen en los registros de matrícula?",
     "Los datos abiertos contienen las siete escuelas académicas que lista la UNAD en su reporte de matrícula.",
     "UNAD (2024)", "59", {"escuelas": 7},
     "SELECT 'escuelas', COUNT(DISTINCT escuela_codigo) FROM v_matricula WHERE escuela_codigo IS NOT NULL;", 0),
    (6, "directa", "¿Cuántas zonas distintas aparecen en los registros de matrícula?",
     "Los datos abiertos contienen las ocho zonas que reporta la UNAD en la matrícula de estudiantes nuevos.",
     "UNAD (2026b)", "42", {"zonas": 8},
     "SELECT 'zonas', COUNT(DISTINCT zona_codigo) FROM v_matricula WHERE zona_codigo IS NOT NULL;", 0),
    (7, "directa", "¿Cuántos estudiantes nuevos ingresaron a la UNAD en el primer semestre de 2025?",
     "Los datos abiertos registran como nuevos en el primer semestre de 2025 a los 36.704 estudiantes de primera matrícula "
     "convocados a la inducción.",
     "UNAD (2026b)", "11", {"2025-1": 36704},
     "SELECT '2025-1', COUNT(*) FROM v_target_desercion_temprana WHERE anio_ingreso = 2025 AND semestre_ingreso = 1;", 0),
    (8, "directa", "¿Cuántos estudiantes distintos de estrato 1 o 2, según el estrato registrado en la matrícula, estuvieron matriculados en 2022?",
     "Los datos abiertos registran para 2022 los 128.963 estudiantes de estratos 1 y 2 que reporta la UNAD.",
     "UNAD (2023)", "129", {"estrato 1 y 2": 128963},
     "SELECT 'estrato 1 y 2', COUNT(DISTINCT id_estudiante) FROM v_matricula WHERE periodo_anio = 2022 AND estrato_norm IN (1, 2);", 0),
    (9, "directa", "¿Qué porcentaje de las encuestas de caracterización respondidas en 2025 corresponde a mujeres?",
     "En la caracterización de 2025 de los datos abiertos las mujeres son el 59,5 % que reporta la UNAD.",
     "UNAD (2026b)", "17", {"mujeres (%)": 59.5},
     "SELECT 'mujeres (%)', ROUND(100.0 * SUM(sexo_nombre = 'Femenino') / COUNT(*), 2) FROM v_encuesta WHERE periodo_anio = 2025;", 0.06),
    (10, "directa", "¿Cuántas matrículas se registraron en el periodo académico 16-01 de 2024?",
     "Los datos abiertos registran en el periodo 16-01 de 2024 las 139.902 matrículas que reporta la UNAD.",
     "UNAD (2025)", "162", {"16-01": 139902},
     "SELECT '16-01', COUNT(*) FROM v_matricula WHERE periodo_anio = 2024 AND periodo_etiqueta = '16-01';", 0),

    (11, "cruce", "¿Cuántos estudiantes nuevos ingresaron a la UNAD en 2025 en cada zona de la UNAD (zona de matrícula)?",
     "Los datos abiertos reproducen los estudiantes nuevos de 2025 por zona que reporta la UNAD (98.846 en total).",
     "UNAD (2026b)", "42", dict(zip(ZONAS, [6438, 17169, 23763, 7411, 9686, 9912, 11923, 12546])), nuevos_por_zona(2025), 0),
    (12, "cruce", "¿Cuántos estudiantes nuevos ingresaron a la UNAD en 2020 en cada zona de la UNAD (zona de matrícula)?",
     "Los datos abiertos reproducen los estudiantes nuevos de 2020 por zona que reporta la UNAD (32.965 en total).",
     "UNAD (2021)", "130", dict(zip(ZONAS, [2448, 4662, 8643, 2366, 2749, 4617, 3872, 3608])), nuevos_por_zona(2020), 0),
    (13, "cruce", "En las encuestas de caracterización de 2024, ¿cuántos estudiantes de cada zona de la UNAD manifestaron no contar con "
     "servicio de internet (servicio disponible solo 1 o 2 días por semana)?",
     "Los datos abiertos reproducen los 4.144 estudiantes sin conectividad en 2024 por zona que reporta la UNAD.",
     "UNAD (2025)", "173",
     dict(zip(ZONAS, [447, 727, 618, 459, 316, 355, 691, 531])),
     "SELECT CASE z.valor WHEN 'Zona Amazonía Orinoquía' THEN 'ZAO' WHEN 'Zona Amazonia Orinoquia' THEN 'ZAO' WHEN 'Zona Caribe' THEN 'ZCAR' "
     "WHEN 'Zona Centro Bogotá Cundinamarca' THEN 'ZCBC' WHEN 'Zona Centro Boyacá' THEN 'ZCBOY' WHEN 'Zona CentroOriente' THEN 'ZCORI' "
     "WHEN 'Zona Centro Sur' THEN 'ZCSUR' WHEN 'Zona Occidente' THEN 'ZOCC' WHEN 'Zona Sur' THEN 'ZSUR' END AS zona, COUNT(*) "
     f"FROM v_encuesta e JOIN dim_zona z ON z.id = e.zona WHERE e.periodo_anio = 2024 AND {SIN_INTERNET} GROUP BY zona ORDER BY zona;", 1),
    (14, "cruce", "En las encuestas de caracterización de 2024, ¿cuántos estudiantes manifestaron no contar con servicio de internet "
     "(servicio disponible solo 1 o 2 días por semana) en cada periodo académico?",
     "Los datos abiertos reproducen los estudiantes sin conectividad de cada periodo académico de 2024 que reporta la UNAD.",
     "UNAD (2025)", "173", {"16-01": 1843, "16-02": 622, "08-03": 129, "16-04": 1438, "16-05": 112},
     f"SELECT e.periodo_etiqueta, COUNT(*) FROM v_encuesta e WHERE e.periodo_anio = 2024 AND {SIN_INTERNET} "
     "GROUP BY e.periodo_etiqueta ORDER BY e.periodo_etiqueta;", 1),
    (15, "cruce", "¿Cuántos estudiantes distintos matriculados en 2022 son mujeres, cuántos hombres y cuántos intersexuales?",
     "Los datos abiertos reproducen la distribución por sexo de los estudiantes de 2022 que reporta la UNAD "
     "(93.065 mujeres, 65.278 hombres y 61 intersexuales).",
     "UNAD (2023)", "129", {"Femenino": 93065, "Masculino": 65278, "Intersexual": 61},
     "SELECT sexo_nombre, COUNT(DISTINCT id_estudiante) FROM v_matricula WHERE periodo_anio = 2022 AND sexo_nombre IS NOT NULL "
     "GROUP BY sexo_nombre ORDER BY sexo_nombre;", 0),
    (16, "cruce", "¿Cuántos estudiantes distintos matriculados en 2025 son mujeres, cuántos hombres y cuántos intersexuales, "
     "y qué porcentaje representa cada grupo?",
     "En la matrícula de 2025 de los datos abiertos las mujeres son el 61,22 %, los hombres el 38,69 % y las personas "
     "intersexuales el 0,09 %, como reporta la UNAD.",
     "UNAD (2026b)", "20", {"Femenino": 61.22, "Masculino": 38.69, "Intersexual": 0.09},
     "SELECT sexo_nombre, COUNT(DISTINCT id_estudiante), ROUND(100.0 * COUNT(DISTINCT id_estudiante) / "
     "(SELECT COUNT(DISTINCT id_estudiante) FROM v_matricula WHERE periodo_anio = 2025), 2) "
     "FROM v_matricula WHERE periodo_anio = 2025 AND sexo_nombre IS NOT NULL GROUP BY sexo_nombre ORDER BY sexo_nombre;", 0),
    (17, "cruce", "¿Qué porcentaje de los estudiantes que respondieron la encuesta de caracterización en 2025 reside en zona urbana y qué "
     "porcentaje en zona rural?",
     "En la caracterización de 2025 de los datos abiertos el 75,62 % reside en zona urbana y el 24,38 % en zona rural, "
     "como reporta la UNAD.",
     "UNAD (2026b)", "17", {"Urbana": 75.62, "Rural": 24.38},
     "SELECT r.valor, ROUND(100.0 * COUNT(*) / SUM(COUNT(*)) OVER (), 2) FROM v_encuesta e "
     "JOIN dim_zona_residencia r ON r.id = e.zona_de_residencia WHERE e.periodo_anio = 2025 GROUP BY r.valor ORDER BY r.valor;", 0.06),
    (18, "cruce", "¿Cuántos de los estudiantes que respondieron la encuesta de caracterización en 2025 se reconocen como afrocolombianos "
     "y cuántos como indígenas?",
     "La caracterización de 2025 de los datos abiertos registra los 3.900 estudiantes afrodescendientes y los 1.696 "
     "indígenas que reporta la UNAD.",
     "UNAD (2026b)", "17", {"afrocolombianos": 3900, "indígenas": 1696},
     "SELECT 'afrocolombianos', SUM(e.afrocolombiano = 1) FROM v_encuesta e WHERE e.periodo_anio = 2025 "
     "UNION ALL SELECT 'indígenas', SUM(i.valor <> 'NINGUNO') FROM v_encuesta e JOIN dim_indigena i ON i.id = e.indigena "
     "WHERE e.periodo_anio = 2025;", 1),
    (19, "cruce", "¿Cuántos programas académicos distintos (contados por nombre del programa) tuvieron estudiantes matriculados "
     "en 2025 en cada nivel de formación?",
     "Los datos abiertos registran en 2025 los programas en funcionamiento por nivel que reporta la UNAD "
     "(20 tecnológicos, 41 profesionales, 22 especializaciones y 29 maestrías).",
     "UNAD (2026a)", "5", dict(zip(NIVELES, [20, 41, 22, 29])),
     "SELECT nivel, COUNT(DISTINCT programa_carrera) FROM v_matricula WHERE periodo_anio = 2025 GROUP BY nivel ORDER BY nivel;", 0),
    (20, "cruce", "Entre los estudiantes que respondieron la encuesta de caracterización en 2025, ¿cuántos hay en cada rango de edad: "
     "menores de 19 años, de 19 a 24, de 25 a 30, de 31 a 35 y mayores de 35?",
     "En la caracterización de 2025 de los datos abiertos el rango de edad más frecuente es el de 19 a 24 años, seguido del "
     "de 25 a 30, como reporta la UNAD.",
     "UNAD (2026b)", "17", {"orden": ["19 a 24", "25 a 30"]},
     "SELECT CASE WHEN edad < 19 THEN 'menor de 19' WHEN edad <= 24 THEN '19 a 24' WHEN edad <= 30 THEN '25 a 30' "
     "WHEN edad <= 35 THEN '31 a 35' ELSE 'mayor de 35' END AS rango, COUNT(*) AS n FROM v_encuesta "
     "WHERE periodo_anio = 2025 GROUP BY rango ORDER BY n DESC;", 1),

    (21, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del primer semestre de 2020 se matriculó en el semestre siguiente?",
     "La retención al semestre siguiente de la cohorte 2020-1 calculada con los datos abiertos es el 70,7 % que reporta la UNAD.",
     "UNAD (2021)", "97", {"2020-1": 70.7},
     "SELECT '2020-1', ROUND(100.0 * AVG(retencion), 2) FROM v_target_desercion_temprana WHERE anio_ingreso = 2020 AND semestre_ingreso = 1;", 0.06),
    (22, "multietapa", "¿Qué porcentaje de los estudiantes nuevos se matriculó en el semestre siguiente, para las cohortes que "
     "ingresaron en el segundo semestre de 2020, en el primero y el segundo de 2021 y en el primero de 2022?",
     "La retención al semestre siguiente de las cohortes 2020-2, 2021-1, 2021-2 y 2022-1 calculada con los datos abiertos es "
     "la que reporta la UNAD (66,2 %, 75,8 %, 69,8 % y 64,5 %).",
     "UNAD (2023)", "106", {"2020-2": 66.2, "2021-1": 75.8, "2021-2": 69.8, "2022-1": 64.5},
     "SELECT anio_ingreso || '-' || semestre_ingreso, ROUND(100.0 * AVG(retencion), 2) FROM v_target_desercion_temprana "
     "WHERE (anio_ingreso, semestre_ingreso) IN (VALUES (2020, 2), (2021, 1), (2021, 2), (2022, 1)) GROUP BY 1 ORDER BY 1;", 0.06),
    (23, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del primer semestre de 2020 se matriculó en el semestre "
     "siguiente, en cada nivel de formación?",
     "La retención de la cohorte 2020-1 por nivel calculada con los datos abiertos es la que reporta la UNAD.",
     "UNAD (2023)", "106", dict(zip(NIVELES, [64.0, 69.8, 74.5, 76.0])), retencion_por_nivel(2020, 1), 0.06),
    (24, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del segundo semestre de 2020 se matriculó en el semestre "
     "siguiente, en cada nivel de formación?",
     "La retención de la cohorte 2020-2 por nivel calculada con los datos abiertos es la que reporta la UNAD.",
     "UNAD (2023)", "106", dict(zip(NIVELES, [62.2, 66.2, 75.6, 72.9])), retencion_por_nivel(2020, 2), 0.06),
    (25, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del primer semestre de 2021 se matriculó en el semestre "
     "siguiente, en cada nivel de formación?",
     "La retención de la cohorte 2021-1 por nivel calculada con los datos abiertos es la que reporta la UNAD.",
     "UNAD (2023)", "106", dict(zip(NIVELES, [63.6, 78.0, 70.7, 74.9])), retencion_por_nivel(2021, 1), 0.06),
    (26, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del segundo semestre de 2021 se matriculó en el semestre "
     "siguiente, en cada nivel de formación?",
     "La retención de la cohorte 2021-2 por nivel calculada con los datos abiertos es la que reporta la UNAD.",
     "UNAD (2023)", "106", dict(zip(NIVELES, [61.2, 71.1, 69.5, 72.2])), retencion_por_nivel(2021, 2), 0.06),
    (27, "multietapa", "¿Qué porcentaje de los estudiantes nuevos del primer semestre de 2022 se matriculó en el semestre "
     "siguiente, en cada nivel de formación?",
     "La retención de la cohorte 2022-1 por nivel calculada con los datos abiertos es la que reporta la UNAD.",
     "UNAD (2023)", "106", dict(zip(NIVELES, [53.4, 66.0, 71.9, 71.4])), retencion_por_nivel(2022, 1), 0.06),
    (28, "multietapa", "¿Qué porcentaje de los estudiantes que ingresaron por primera vez en 2024 se matriculó en el semestre "
     "siguiente a su ingreso?",
     "La retención al semestre siguiente de los estudiantes que ingresaron en 2024 calculada con los datos abiertos es el 71 % "
     "que reporta la UNAD.",
     "UNAD (2025)", "136", {"2024": 71.0},
     "SELECT '2024', ROUND(100.0 * AVG(retencion), 2) FROM v_target_desercion_temprana WHERE anio_ingreso = 2024;", 0.06),
    (29, "multietapa", "¿Qué porcentaje de los estudiantes que ingresaron por primera vez en 2025 se matriculó en el semestre "
     "siguiente a su ingreso?",
     "La retención al semestre siguiente de los estudiantes que ingresaron en 2025 calculada con los datos abiertos es el 76,8 % "
     "que reporta la UNAD.",
     "UNAD (2026b)", "6-7", {"2025": 76.8},
     "SELECT '2025', ROUND(100.0 * AVG(retencion), 2) FROM v_target_desercion_temprana WHERE anio_ingreso = 2025;", 0.06),
    (30, "multietapa", "¿Cuántos de los estudiantes nuevos de 2025 respondieron la encuesta de caracterización ese mismo año?",
     "En los datos abiertos los estudiantes nuevos de 2025 que presentaron la caracterización son los 85.137 que reporta la UNAD.",
     "UNAD (2026b)", "16", {"nuevos caracterizados": 85137},
     "SELECT 'nuevos caracterizados', COUNT(*) FROM v_target_desercion_temprana t WHERE t.anio_ingreso = 2025 "
     "AND t.id_estudiante IN (SELECT id_estudiante FROM v_encuesta WHERE periodo_anio = 2025);", 0),
]


def contrastar(oficial, abiertos):
    """Proporción datos abiertos / oficial por valor y resultado de la hipótesis."""
    if "orden" in oficial:  # cifra cualitativa: los rangos más frecuentes, en orden
        top = list(abiertos)[:len(oficial["orden"])]
        ok = top == oficial["orden"]
        return {}, "se sostiene" if ok else "no se sostiene"
    razon = {k: round(100 * abiertos[k] / v, 2) if abiertos.get(k) is not None else None for k, v in oficial.items()}
    n_ok = sum(r is not None and 95 <= r <= 105 for r in razon.values())
    resultado = "se sostiene" if n_ok == len(razon) else "se sostiene parcialmente" if 2 * n_ok >= len(razon) else "no se sostiene"
    return razon, resultado


def fmt(v):
    return f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".") if isinstance(v, float) else f"{v:,}".replace(",", ".")


def main():
    con = sqlite3.connect(f"file:{ask.DEFAULT_DB}?mode=ro", uri=True)
    preguntas, claves = [], {}
    for id_, nivel, pregunta, hipotesis, fuente, pagina, oficial, sql, tol in ITEMS:
        filas = con.execute(sql).fetchall()
        clave_vals = {str(f[0]): f[1] for f in filas}
        abiertos = {str(f[0]): f[2] if len(f) > 2 else f[1] for f in filas}
        razon, resultado = contrastar(oficial, abiertos)
        claves[str(id_)] = {"numeros": [[v, tol] for v in clave_vals.values()]}
        preguntas.append({
            "id": id_, "nivel": nivel, "pregunta": pregunta, "hipotesis": hipotesis,
            "fuente": {"cita": fuente, "pagina": pagina, "referencia": FUENTES[fuente]},
            "valor_oficial": oficial, "sql_referencia": sql,
            "respuesta_esperada": "; ".join(f"{k}: {fmt(v)}" for k, v in clave_vals.items()),
            "valor_datos_abiertos": abiertos, "contraste": {"datos_abiertos_sobre_oficial_pct": razon, "resultado": resultado},
        })
        print(f"Q{id_:02d} {nivel:10s} {resultado:25s} {razon or abiertos}")
    meta = {
        "descripcion": "Banco de 30 hipótesis tomadas de documentos oficiales de rendición de cuentas de la UNAD "
                       "(sig.unad.edu.co/rendicion-de-cuentas). Cada ítem tiene la pregunta que recibe el agente, la cifra "
                       "oficial que se plantea como hipótesis, la consulta SQL de referencia sobre unad.db (contra la que se "
                       "califica al agente) y el contraste entre lo calculado y lo oficial.",
        "niveles": {"directa": "una sola tabla o vista, un filtro o agregado",
                    "cruce": "desagregación por una dimensión o combinación de dos fuentes",
                    "multietapa": "cohortes de retención o análisis en varios pasos"},
        "criterio_contraste": "Un valor se sostiene si lo calculado está entre el 95 % y el 105 % de la cifra oficial; la "
                              "hipótesis se sostiene si todos sus valores se sostienen, parcialmente si al menos la mitad y no "
                              "se sostiene en otro caso.",
        "fuentes": FUENTES,
    }
    (AQUI / "banco_preguntas.json").write_text(json.dumps({"meta": meta, "preguntas": preguntas}, ensure_ascii=False, indent=1) + "\n",
                                               encoding="utf-8")
    (AQUI / "claves.json").write_text(json.dumps({
        "descripcion": "Valores que la conclusión del agente debe contener para considerar correcta la respuesta: los que devuelve "
                       "la consulta SQL de referencia de banco_preguntas.json sobre unad.db. numeros: [valor, tolerancia absoluta]; "
                       "la tolerancia de una unidad en conteos de la encuesta cubre un registro duplicado.",
        "claves": claves}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
