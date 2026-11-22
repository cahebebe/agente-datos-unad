-- Vistas de conveniencia + normalizacion de dominios (no destructiva).
-- Se re-crean en cada corrida de build_db.py (DROP + CREATE), asi que nunca
-- quedan desactualizadas frente a datos cargados incrementalmente.
--
-- Normalizacion de dominios: Sexo y Estrato vienen con distinta codificacion
-- segun la fuente. No se sobreescribe el
-- valor crudo en las tablas base -- se agrega una columna *_norm calculada
-- aqui, para no perder informacion de la fuente original.
--   sexo_norm:    'M' | 'F' | 'I' | NULL
--   estrato_norm: 0..6 (entero) | NULL

-- matricula: sexo, zona_residencia, escuela, programa, zona, centro,
-- departamento_residencia y municipio_residencia son INTEGER FK (no texto
-- crudo) -- la vista resuelve cada una a su dim_* correspondiente.
-- estrato_social ya es INTEGER 0..6 y se expone igual como estrato_norm.
DROP VIEW IF EXISTS v_matricula;
CREATE VIEW v_matricula AS
SELECT
    m.matricula_id,
    m.id_estudiante,
    m.periodo_id,
    p.etiqueta              AS periodo_etiqueta,
    p.anio                  AS periodo_anio,
    p.semestre               AS periodo_semestre,   -- 1=I, 2=II
    tp.nombre                 AS periodo_tipo,
    n.nombre                 AS nivel,
    m.edad,
    m.sexo,
    sx.codigo                 AS sexo_norm,
    sx.nombre                 AS sexo_nombre,
    m.estrato_social,
    m.estrato_social           AS estrato_norm,   -- ya es INTEGER 0..6
    m.zona_residencia,
    zr.valor                  AS zona_residencia_nombre,
    m.escuela,
    esc.codigo                 AS escuela_codigo,
    m.programa,
    car.valor                  AS programa_carrera,
    prg.datos_adicionales      AS programa_detalle,
    m.zona,
    zm.codigo                 AS zona_codigo,
    m.centro,
    cen.valor                  AS centro_nombre,
    m.departamento_residencia,
    dep.valor                  AS departamento_residencia_nombre,
    m.municipio_residencia,
    mun.valor                  AS municipio_residencia_nombre
FROM matricula m
JOIN periodo p              ON p.periodo_id      = m.periodo_id
JOIN dim_tipo_periodo tp    ON tp.tipo_id        = p.tipo_id
JOIN nivel_formacion n      ON n.nivel_id        = m.nivel_id
LEFT JOIN dim_sexo sx                  ON sx.sexo_id  = m.sexo
LEFT JOIN dim_zona_residencia zr       ON zr.id       = m.zona_residencia
LEFT JOIN dim_escuela_matricula esc    ON esc.id      = m.escuela
LEFT JOIN dim_programa prg             ON prg.id      = m.programa
LEFT JOIN dim_carrera car              ON car.id      = prg.carrera_id
LEFT JOIN dim_zona_matricula zm        ON zm.id       = m.zona
LEFT JOIN dim_centro cen               ON cen.id      = m.centro
LEFT JOIN dim_departamento_residencia dep ON dep.id   = m.departamento_residencia
LEFT JOIN dim_municipio_residencia mun ON mun.id      = m.municipio_residencia;

-- Cabecera de cada intento de caracterizacion (una fila por estudiante x
-- periodo x prueba), con el periodo/prueba resueltos y sexo_norm. El puntaje
-- del intento vive en puntaje_final (columna propia, no es una pregunta del
-- EAV -- ver v_caracterizacion_respuesta para las respuestas en si).
DROP VIEW IF EXISTS v_caracterizacion;
CREATE VIEW v_caracterizacion AS
SELECT
    c.caracterizacion_id,
    c.id_estudiante,
    c.periodo_id,
    p.etiqueta AS periodo_etiqueta,
    p.anio     AS periodo_anio,
    pt.codigo  AS prueba_codigo,
    pt.nombre  AS prueba_nombre,
    c.sexo,
    s.codigo   AS sexo_norm,
    s.nombre   AS sexo_nombre,
    c.puntaje_final
FROM caracterizacion c
JOIN periodo p         ON p.periodo_id      = c.periodo_id
JOIN prueba_tipo pt    ON pt.prueba_tipo_id = c.prueba_tipo_id
LEFT JOIN dim_sexo s   ON s.sexo_id         = c.sexo;

-- Formato largo (EAV) resuelto a texto legible: cada fila es una respuesta
-- de un estudiante a una pregunta de una prueba de caracterizacion, con el
-- texto de la pregunta ya resuelto (evita tener que hacer el JOIN a mano).
DROP VIEW IF EXISTS v_caracterizacion_respuesta;
CREATE VIEW v_caracterizacion_respuesta AS
SELECT
    c.caracterizacion_id,
    c.id_estudiante,
    c.periodo_id,
    p.etiqueta AS periodo_etiqueta,
    p.anio     AS periodo_anio,
    pt.codigo  AS prueba_codigo,
    pt.nombre  AS prueba_nombre,
    c.sexo,
    s.codigo   AS sexo_norm,
    s.nombre   AS sexo_nombre,
    r.orden_columna,
    q.texto    AS pregunta,
    r.respuesta
FROM caracterizacion_respuesta r
JOIN caracterizacion c  ON c.caracterizacion_id = r.caracterizacion_id
JOIN pregunta q          ON q.pregunta_id        = r.pregunta_id
JOIN periodo p           ON p.periodo_id         = c.periodo_id
JOIN prueba_tipo pt      ON pt.prueba_tipo_id    = c.prueba_tipo_id
LEFT JOIN dim_sexo s     ON s.sexo_id            = c.sexo;

-- encuesta_respuesta + periodo resuelto + sexo resuelto. Los campos de dominio
-- (departamento, programa, ajustes_razonables, etc., ~74 columnas) quedan
-- como FK a sus dim_* -- ya no hay texto crudo que normalizar en vista, ver
-- encuesta_pregunta.tabla_dominio para el mapeo columna -> dim_* y hacer el
-- JOIN puntual que haga falta.
DROP VIEW IF EXISTS v_encuesta;
CREATE VIEW v_encuesta AS
SELECT
    e.*,
    p.etiqueta   AS periodo_etiqueta,
    p.anio       AS periodo_anio,
    s.codigo     AS sexo_norm,
    s.nombre     AS sexo_nombre
FROM encuesta_respuesta e
JOIN periodo p        ON p.periodo_id = e.periodo_id
LEFT JOIN dim_sexo s   ON s.sexo_id   = e.sexo;

-- Resumen por (estudiante, periodo): que se sabe de el en ese periodo a
-- traves de las 3 fuentes (matricula, caracterizacion, encuesta). Responde
-- directamente la pregunta "que hizo este estudiante en este periodo".
DROP VIEW IF EXISTS v_estudiante_periodo;
CREATE VIEW v_estudiante_periodo AS
WITH claves AS (
    SELECT id_estudiante, periodo_id FROM matricula
    UNION
    SELECT id_estudiante, periodo_id FROM caracterizacion
    UNION
    SELECT id_estudiante, periodo_id FROM encuesta_respuesta
),
mat AS (
    SELECT m.id_estudiante, m.periodo_id,
           COUNT(*)                          AS n_matriculas,
           GROUP_CONCAT(DISTINCT m.nivel_id)  AS niveles,
           GROUP_CONCAT(DISTINCT car.valor)   AS programas
    FROM matricula m
    LEFT JOIN dim_programa prg ON prg.id = m.programa
    LEFT JOIN dim_carrera car  ON car.id = prg.carrera_id
    GROUP BY m.id_estudiante, m.periodo_id
),
car AS (
    SELECT id_estudiante, periodo_id,
           COUNT(DISTINCT prueba_tipo_id)                AS n_pruebas,
           GROUP_CONCAT(DISTINCT prueba_tipo_id)          AS pruebas_tipo_ids
    FROM caracterizacion
    GROUP BY id_estudiante, periodo_id
)
SELECT
    k.id_estudiante,
    k.periodo_id,
    p.etiqueta                            AS periodo_etiqueta,
    p.anio                                AS periodo_anio,
    (mat.n_matriculas IS NOT NULL)        AS matriculado,
    mat.niveles,
    mat.programas,
    COALESCE(car.n_pruebas, 0)            AS n_pruebas_caracterizacion,
    car.pruebas_tipo_ids,
    EXISTS (
        SELECT 1 FROM encuesta_respuesta e
        WHERE e.id_estudiante = k.id_estudiante AND e.periodo_id = k.periodo_id
    )                                      AS encuesta_respondida
FROM claves k
JOIN periodo p ON p.periodo_id = k.periodo_id
LEFT JOIN mat ON mat.id_estudiante = k.id_estudiante AND mat.periodo_id = k.periodo_id
LEFT JOIN car ON car.id_estudiante = k.id_estudiante AND car.periodo_id = k.periodo_id;

-- Target de deserción temprana para el proyecto de ML (definición oficial
-- UNAD): un estudiante NUEVO
-- (primera matrícula histórica, cualquier escuela/nivel) retiene si vuelve
-- a matricular en el semestre-cohorte INMEDIATAMENTE siguiente
-- (periodo.semestre ya codifica el bucket 1=I/2=II, no hace falta tabla de
-- cohortes nueva). Excluye cohortes cuyo checkpoint siguiente cae fuera de
-- los periodos cargados (censura por la derecha, su desenlace real aun no
-- se puede observar). Validado contra 2 fuentes oficiales: retencion global
-- historica = 72.9%, vs 73.28% oficial UNAD 2019 ECBTI.
--
-- Excluye ademas anio_ingreso=2019 -- censura por la IZQUIERDA: 611 es el
-- primer periodo de toda la fuente, asi que un estudiante que ya estudiaba
-- antes de 2019 aparece por primera vez en nuestros datos recien en 2019 y
-- el ETL no tiene forma de distinguirlo de un ingreso nuevo real. Detectado
-- por edad: "nuevos" 2019 promedian 28.2 anios (18.7% mayores de 35) vs
-- 24-27 anios (8-17% mayores de 35) en 2020-2026, sin razon demografica
-- real para que solo el primer anio de la ventana sea mas viejo -- es el
-- artefacto del corte de la fuente, no una cohorte distinta.
DROP VIEW IF EXISTS v_target_desercion_temprana;
CREATE VIEW v_target_desercion_temprana AS
WITH primera AS (
    SELECT id_estudiante, MIN(periodo_id) AS primer_periodo
    FROM matricula
    GROUP BY id_estudiante
),
nuevo AS (
    SELECT pr.id_estudiante, pr.primer_periodo, p.anio, p.semestre,
           CASE WHEN p.semestre = 1 THEN p.anio     ELSE p.anio + 1 END AS anio_siguiente,
           CASE WHEN p.semestre = 1 THEN 2           ELSE 1           END AS semestre_siguiente
    FROM primera pr
    JOIN periodo p ON p.periodo_id = pr.primer_periodo
)
SELECT
    n.id_estudiante,
    n.primer_periodo,
    n.anio               AS anio_ingreso,
    n.semestre           AS semestre_ingreso,
    n.anio_siguiente,
    n.semestre_siguiente,
    EXISTS (
        SELECT 1 FROM matricula m2
        JOIN periodo p2 ON p2.periodo_id = m2.periodo_id
        WHERE m2.id_estudiante = n.id_estudiante
          AND p2.anio = n.anio_siguiente AND p2.semestre = n.semestre_siguiente
    ) AS retencion
FROM nuevo n
WHERE n.anio > 2019
  AND EXISTS (
    SELECT 1 FROM periodo p3
    WHERE p3.anio = n.anio_siguiente AND p3.semestre = n.semestre_siguiente
);

-- Version de grano (id_estudiante, semestre-cohorte) de lo mismo: no solo
-- el primer checkpoint (eso es v_target_desercion_temprana), sino CADA
-- semestre en que un estudiante estuvo matriculado, con el mismo flag de
-- "matriculo en el semestre inmediatamente siguiente". Permite modelar
-- riesgo de desercion en cualquier punto de la carrera (deserción tardía
-- incluida), no solo al ingreso. Nota: consulta pesada (~6-7s sobre 2.16M
-- filas resultantes por el EXISTS correlacionado dos veces) -- si se vuelve
-- consulta frecuente, materializar en tabla.
--
-- es_nuevo = primer semestre OBSERVADO en la fuente (numero_semestre_activo=1)
-- -- estructural, no implica que sea un ingreso nuevo real. es_nuevo_confiable
-- agrega el filtro de censura por izquierda (anio_ingreso=2019 excluido, ver
-- nota completa en v_target_desercion_temprana) -- usar SIEMPRE esta segunda
-- columna para cualquier analisis de "estudiante nuevo", es_nuevo se deja
-- solo por trazabilidad de la version cruda.
-- numero_semestre_activo=1 AND es_nuevo_confiable reproduce exactamente
-- v_target_desercion_temprana (verificado tras el filtro 2019: mismos
-- casos y misma tasa de retencion en ambas vistas).
DROP VIEW IF EXISTS v_target_desercion_secuencial;
CREATE VIEW v_target_desercion_secuencial AS
WITH bucket AS (
    SELECT DISTINCT m.id_estudiante, p.anio, p.semestre
    FROM matricula m JOIN periodo p ON p.periodo_id = m.periodo_id
),
ordenado AS (
    SELECT id_estudiante, anio, semestre,
           ROW_NUMBER() OVER (PARTITION BY id_estudiante ORDER BY anio, semestre) AS numero_semestre_activo
    FROM bucket
),
siguiente AS (
    SELECT o.*,
        CASE WHEN semestre = 1 THEN anio     ELSE anio + 1 END AS anio_siguiente,
        CASE WHEN semestre = 1 THEN 2         ELSE 1         END AS semestre_siguiente
    FROM ordenado o
)
SELECT
    s.id_estudiante,
    s.anio,
    s.semestre,
    s.numero_semestre_activo,
    (s.numero_semestre_activo = 1) AS es_nuevo,
    (s.numero_semestre_activo = 1 AND s.anio > 2019) AS es_nuevo_confiable,
    s.anio_siguiente,
    s.semestre_siguiente,
    EXISTS (
        SELECT 1 FROM bucket b2
        WHERE b2.id_estudiante = s.id_estudiante
          AND b2.anio = s.anio_siguiente AND b2.semestre = s.semestre_siguiente
    ) AS retencion
FROM siguiente s
WHERE EXISTS (
    SELECT 1 FROM periodo p3
    WHERE p3.anio = s.anio_siguiente AND p3.semestre = s.semestre_siguiente
);

-- Vista de FEATURES para el modelo de desercion (prefijo vf_, no v_, para
-- distinguirla de las vistas de conveniencia sobre tablas base: esta es
-- especifica del proyecto de ML, no una resolucion generica de FKs).
-- Une v_target_desercion_temprana (target, un id_estudiante por fila, solo
-- "nuevos") con su encuesta_respuesta del periodo de ingreso (INNER JOIN:
-- sin encuesta no hay features, esas filas no sirven para entrenar) y su
-- matricula del mismo periodo (nivel/ubicacion administrativa).
-- 91 columnas candidatas seleccionadas a mano (se descartaron: keys/metadata,
-- geografico duplicado con matricula, texto libre alta cardinalidad,
-- programa_deseado por sparsity, y las 8 columnas de "Competencias" por
-- riesgo de leakage temporal -- son resultado de examen, no perfil de
-- entrada). Los ~28 checkboxes de deporte/arte/habito puntual se colapsan
-- aqui a 4 flags resumen (practica_deporte, practica_arte,
-- interes_grupo_representativo, n_habitos_ambientales) en vez de exponerse
-- uno a uno -- revertir si un analisis futuro necesita el detalle.
-- matricula: 1,023 estudiantes tienen >1 fila para el mismo
-- (id_estudiante, periodo_id) en la fuente (transferencia/doble nivel) --
-- se toma MIN(matricula_id), mismo criterio que "conservar la primera
-- aparicion" ya usado en el ETL (INSERT OR IGNORE de matricula).
DROP VIEW IF EXISTS vf_desercion_features;
CREATE VIEW vf_desercion_features AS
WITH matricula_ingreso AS (
    SELECT m.*
    FROM matricula m
    JOIN (
        SELECT id_estudiante, periodo_id, MIN(matricula_id) AS matricula_id
        FROM matricula
        GROUP BY id_estudiante, periodo_id
    ) u ON u.matricula_id = m.matricula_id
)
SELECT
    t.id_estudiante,
    t.primer_periodo,
    t.anio_ingreso,
    t.semestre_ingreso,
    t.retencion,

    -- matricula al ingreso: nivel y ubicacion administrativa
    mi.nivel_id,
    mi.escuela                                         AS escuela_id,
    mi.programa                                        AS programa_id,
    mi.zona                                             AS zona_matricula_id,
    mi.centro                                           AS centro_id,
    mi.departamento_residencia                          AS departamento_residencia_id,
    mi.municipio_residencia                             AS municipio_residencia_id,

    -- personal / demografico
    e.edad, e.sexo, e.estrato, e.estado_civil, e.matricula_en_convenio,
    e.raizal, e.palenquero, e.afrocolombiano, e.otra_comunidad_negra, e.rom,

    -- grupos vulnerables / discapacidad
    e.indigena, e.victima_desplazado, e.victima_acr, e.funcionario_inpec,
    e.recluso_inpec, e.sensorial, e.fisica, e.cognitiva, e.ajustes_razonables,
    e.sensorial_v2, e.intelectual, e.fisica_v2, e.mental_psicosocial,
    e.sistemica, e.multiple, e.talento_excepcional,

    -- familiar / vivienda
    e.cual_es_su_tipo_de_vivienda_actual                AS tipo_vivienda,
    e.con_quien_vive_actualmente                        AS con_quien_vive,
    e.cuantas_personas_conforman_su_grupo_familiar_inc  AS tamano_grupo_familiar,
    e.cuantos_hijos_tiene                               AS cuantos_hijos,
    e.cuantas_personas_tiene_a_su_cargo                 AS personas_a_cargo,
    e.usted_depende_economicamente_de_alguien           AS depende_economicamente,
    e.cual_es_el_maximo_nivel_de_escolaridad_de_su_pad  AS escolaridad_padre,
    e.cual_es_el_maximo_nivel_de_escolaridad_de_su_mad  AS escolaridad_madre,
    e.cuantos_hermanos_tiene                            AS cuantos_hermanos,
    e.cual_es_la_posicion_entre_sus_hermanos            AS posicion_hermanos,
    e.usted_tiene_familiares_estudiando_actualmente_o   AS familiares_estudiando,

    -- academico previo
    e.tipo_de_colegio_donde_termino_su_bachillerato     AS tipo_colegio,
    e.la_modalidad_en_la_que_obtuvo_su_grado_de_bachil  AS modalidad_bachillerato,
    e.usted_ha_realizado_otros_estudios_antes_de_llega  AS estudios_previos,
    e.cual_fue_el_ultimo_nivel_de_estudios_cursado      AS ultimo_nivel_estudios,
    e.cuanto_tiempo_lleva_sin_estudiar                  AS tiempo_sin_estudiar,
    e.obtuvo_certificacion_o_diploma_de_estos_estudios  AS certificacion_estudios_previos,
    e.usted_ha_tomado_cursos_virtuales                  AS cursos_virtuales_previos,

    -- motivacion / eleccion de programa
    e.cual_es_la_principal_razon_para_elegir_el_progra  AS razon_elegir_programa,
    e.el_programa_en_el_que_se_matriculo_representa_su  AS programa_representa_primera_opcion,
    e.cual_es_la_principal_razon_para_estudiar_en_la_u  AS razon_estudiar_unad,

    -- tecnologia / competencia digital
    e.computador_de_escritorio, e.computador_portatil, e.tableta, e.telefono_inteligente,
    e.el_lugar_donde_reside_cuenta_con_servicio_de_ene  AS servicio_energia,
    e.el_lugar_donde_reside_cuenta_con_servicio_de_int  AS servicio_internet,
    e.ha_usado_plataformas_virtuales_con_anterioridad   AS uso_plataformas_virtuales,
    e.maneja_paquetes_ofimaticos_como_office_word_exce  AS maneja_ofimatica,
    e.ha_participado_en_foros_virtuales                 AS participo_foros_virtuales,
    e.sabe_convertir_archivos_digitales_de_un_formato   AS sabe_convertir_archivos,
    e.su_uso_del_correo_electronico_es                  AS uso_correo,

    -- estilo de aprendizaje
    e.texto                  AS aprende_con_texto,
    e.video                  AS aprende_con_video,
    e.organizadores_graficos AS aprende_con_organizadores,
    e.animaciones            AS aprende_con_animaciones,

    -- laboral
    e.cual_es_el_medio_que_mas_utiliza_para_comunicars  AS medio_comunicacion,
    e.cual_es_su_situacion_laboral_actual               AS situacion_laboral,
    e.a_que_sector_economico_pertenece                  AS sector_economico,
    e.cual_es_el_caracter_juridico_de_la_empresa        AS caracter_juridico_empresa,
    e.cual_es_el_cargo_que_ocupa                        AS cargo,
    e.cual_es_su_antiguedad_en_el_cargo_actual          AS antiguedad_cargo,
    e.que_tipo_de_contrato_tiene_actualmente            AS tipo_contrato,
    e.cuanto_suman_sus_ingresos_mensuales               AS rango_ingresos,
    e.con_que_tiempo_cuenta_para_desarrollar_las_activ  AS tiempo_disponible_estudio,
    e.que_tipo_de_empresa_es                            AS tipo_empresa,
    e.hace_cuanto_tiempo_constituyo_su_empresa          AS antiguedad_empresa,
    e.debe_buscar_trabajo_para_continuar_sus_estudios   AS debe_buscar_trabajo,
    e.de_donde_provienen_los_recursos_economicos_con_l  AS origen_recursos,

    -- bienestar (colapsado, ver nota arriba)
    (COALESCE(e.esta_interesado_en_hacer_parte_de_un_grupo_repre,0) = 1
     OR COALESCE(e.esta_interesado_en_hacer_parte_de_un_grupo_repre_2,0) = 1)  AS interes_grupo_representativo,
    (COALESCE(e.baloncesto,0)=1 OR COALESCE(e.voleibol,0)=1 OR COALESCE(e.futbol_sala,0)=1
     OR COALESCE(e.artes_marciales,0)=1 OR COALESCE(e.tenis_de_mesa,0)=1
     OR COALESCE(e.ajedrez,0)=1 OR COALESCE(e.juegos_autoctonos,0)=1)          AS practica_deporte,
    (COALESCE(e.teatro,0)=1 OR COALESCE(e.danza,0)=1 OR COALESCE(e.musica,0)=1
     OR COALESCE(e.circo,0)=1 OR COALESCE(e.artes_plasticas,0)=1
     OR COALESCE(e.cuenteria,0)=1)                                            AS practica_arte,
    (COALESCE(e.ahorras_de_agua_en_la_ducha_y_o_al_cepillarse,0)
     + COALESCE(e.usas_bombillas_ahorradoras,0)
     + COALESCE(e.desconectas_el_cargador_del_celular_cuando_no_es,0)
     + COALESCE(e.apagas_las_luces_que_no_se_requieran,0))                    AS n_habitos_ambientales,

    -- emprendimiento / autocuidado
    e.cuenta_ud_con_una_empresa_que_de_respuesta_a_una  AS tiene_empresa_propia,
    e.que_necesidad_cubre                               AS necesidad_emprendimiento,
    e.en_que_temas_de_emprendimiento_le_gustaria_recib  AS interes_tema_emprendimiento,
    e.cuales_cree_que_son_las_causas_mas_frecuentes_de  AS causa_estres,
    e.a_traves_de_que_estrategias_le_gustaria_conocer   AS estrategia_autocuidado,
    e.que_temas_le_gustaria_abordar_en_la_unad_para_su  AS tema_crecimiento_personal,

    -- medio ambiente
    e.como_define_la_educacion_ambiental                AS definicion_educacion_ambiental,

    -- psicosocial
    e.le_cuesta_expresar_sus_emociones_con_palabras     AS expresion_emociones,
    e.como_reacciona_ante_un_cambio_imprevisto_aparent  AS reaccion_cambio,
    e.cuando_esta_estresado_o_tienes_varias_preocupaci  AS manejo_estres,
    e.cuando_tiene_poco_tiempo_para_el_desarrollo_de_s  AS manejo_tiempo,
    e.con_respecto_a_su_actitud_frente_la_vida_como_se  AS actitud_vida,
    e.que_hace_cuando_presenta_alguna_dificultad_o_dud  AS manejo_dificultad_academica,
    e.cuando_esta_afrontando_una_dificultad_personal_l  AS manejo_dificultad_personal,
    e.en_terminos_generales_esta_satisfecho_con_quien   AS satisfaccion_personal,
    e.como_actua_frente_a_una_discusion                 AS actitud_discusion,
    e.como_reacciona_ante_las_siguientes_situaciones_s  AS reaccion_situacion_social

FROM v_target_desercion_temprana t
JOIN encuesta_respuesta e
    ON e.id_estudiante = t.id_estudiante AND e.periodo_id = t.primer_periodo
JOIN matricula_ingreso mi
    ON mi.id_estudiante = t.id_estudiante AND mi.periodo_id = t.primer_periodo;
