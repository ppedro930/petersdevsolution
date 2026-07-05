"""
database.py — Conexión y consultas MySQL/MariaDB
GRUPO ESMA — Plataforma de Telemetría
Estructura tipo Procore: Inicio · Reportes 360 · Documentos · Equipos · etc.
"""
import mysql.connector

DB_CONFIG = {
    "host":       "localhost",
    "port":       3306,
    "database":   "esma_telemetria",
    "user":       "root",
    "password":   "",
    "charset":    "utf8mb4",
    "autocommit": True,
}

def get_conn():
    return mysql.connector.connect(**DB_CONFIG)

def query(sql, params=None, one=False):
    c = get_conn()
    cur = c.cursor(dictionary=True, buffered=True)
    try:
        cur.execute(sql, params or ())
        return cur.fetchone() if one else cur.fetchall()
    finally:
        cur.close(); c.close()

def execute(sql, params=None):
    c = get_conn()
    cur = c.cursor(buffered=True)
    try:
        cur.execute(sql, params or ())
        c.commit()
        return cur.lastrowid
    finally:
        cur.close(); c.close()

def execute_ddl(sql):
    """Para CREATE TABLE, ALTER TABLE, etc. Consume resultados pendientes."""
    c = get_conn()
    cur = c.cursor(buffered=True)
    try:
        cur.execute(sql)
        # Consumir cualquier resultado pendiente (DDL puede generarlos)
        try:
            cur.fetchall()
        except Exception:
            pass
        c.commit()
    finally:
        cur.close(); c.close()

# ══════════════════════════════════════════════════════════════════
#  LÓGICA DE AUDITORÍA DE COMBUSTIBLE (semáforo de fraude)
#  Compara litros CARGADOS (reporte manual) vs CONSUMIDOS (telemetría)
# ══════════════════════════════════════════════════════════════════
def calcular_semaforo(litros_cargados, litros_telemetria):
    """Devuelve (faltantes, desviacion_pct, semaforo).
    faltantes = cargados - telemetria  (positivo => sobran/faltan litros sin justificar)
    Umbrales sobre |desviacion| respecto a lo cargado."""
    lc = float(litros_cargados or 0)
    lt = float(litros_telemetria or 0)
    faltantes = round(lc - lt, 2)
    base = lc if lc > 0 else lt
    desv = round((faltantes / base) * 100, 2) if base > 0 else 0.0
    a = abs(desv)
    if a <= 5:    semaforo = "OK"
    elif a <= 12: semaforo = "Revisar"
    elif a <= 20: semaforo = "Alerta"
    else:         semaforo = "Fraude Probable"
    return faltantes, desv, semaforo

# ── USUARIOS ─────────────────────────────────────────────────────
def _init_columnas_obra_asignada():
    """Migración: agrega usuarios.id_obra_asignada y obras.archivada si no existen."""
    try:
        execute_ddl("ALTER TABLE usuarios ADD COLUMN id_obra_asignada INT DEFAULT NULL")
    except Exception:
        pass
    try:
        execute_ddl("ALTER TABLE obras ADD COLUMN archivada TINYINT(1) NOT NULL DEFAULT 0")
    except Exception:
        pass

def get_usuario_by_email(email):
    return query("""SELECT u.*, ob.nombre AS obra_asignada_nombre
                     FROM usuarios u LEFT JOIN obras ob ON ob.id=u.id_obra_asignada
                     WHERE u.email=%s AND u.activo=1""", (email,), one=True)

def get_usuario_by_id(uid):
    return query("""SELECT u.*, ob.nombre AS obra_asignada_nombre
                     FROM usuarios u LEFT JOIN obras ob ON ob.id=u.id_obra_asignada
                     WHERE u.id=%s""", (uid,), one=True)

def get_usuarios():
    return query("""SELECT u.id,u.nombre,u.email,u.rol,u.activo,u.creado_en,
                            u.id_obra_asignada, ob.nombre AS obra_asignada_nombre
                     FROM usuarios u LEFT JOIN obras ob ON ob.id=u.id_obra_asignada
                     ORDER BY u.nombre""")

def crear_usuario(nombre, email, password_hash, rol, id_obra_asignada=None):
    return execute("""INSERT INTO usuarios (nombre,email,password,rol,id_obra_asignada)
                       VALUES (%s,%s,%s,%s,%s)""",
                   (nombre, email, password_hash, rol, id_obra_asignada))

def actualizar_usuario(uid, nombre, email, rol, activo, id_obra_asignada=None):
    execute("""UPDATE usuarios SET nombre=%s,email=%s,rol=%s,activo=%s,id_obra_asignada=%s
               WHERE id=%s""",
            (nombre, email, rol, activo, id_obra_asignada, uid))

def cambiar_password(uid, password_hash):
    execute("UPDATE usuarios SET password=%s WHERE id=%s", (password_hash, uid))

# ── DASHBOARD KPIs ────────────────────────────────────────────────
# ── DASHBOARD KPIs ────────────────────────────────────────────────
def get_kpis():
    return query("""
        SELECT
            (SELECT COUNT(*) FROM maquinas)                              AS total_flota,
            (SELECT COUNT(DISTINCT codigo_eco) FROM estado)              AS con_telemetria,
            (SELECT COUNT(*) FROM horas_diarias WHERE fecha=CURDATE())   AS activos_hoy,
            (SELECT COUNT(*) FROM obras WHERE estado='activa')           AS obras_activas,
            COALESCE((SELECT SUM(litros_consumidos) FROM utilizacion
                      WHERE fecha=CURDATE()),0)                          AS litros_hoy,
            COALESCE((SELECT SUM(horas_trabajadas) FROM horas_diarias
                      WHERE fecha=CURDATE()),0)                          AS horas_hoy,
            (SELECT COUNT(*) FROM reportes_combustible
              WHERE semaforo IN ('Alerta','Fraude Probable') AND justificado=0
                AND fecha >= CURDATE() - INTERVAL 7 DAY)                 AS alertas_combustible,
            (SELECT COUNT(*) FROM incidentes WHERE estado<>'cerrado')    AS incidentes_abiertos
    """, one=True)

# ── TELEMETRÍA ────────────────────────────────────────────────────
def get_estado_equipos():
    """Estado actual de cada equipo = el registro más reciente en `estado`."""
    return query("""
        SELECT e.*, m.clasificacion, m.anio, m.id_obra,
               h.horas_trabajadas, h.horas_motor_conectado, h.horas_ralenti,
               u.litros_consumidos, u.litros_hora, u.ralenti_porcentaje,
               ob.nombre AS obra_nombre
        FROM estado e
        INNER JOIN (
            SELECT codigo_eco, MAX(fecha_ultima_actualizacion) AS ultima
            FROM estado GROUP BY codigo_eco
        ) ult ON ult.codigo_eco = e.codigo_eco
              AND ult.ultima    = e.fecha_ultima_actualizacion
        LEFT JOIN maquinas m  ON m.eco = e.codigo_eco
        LEFT JOIN horas_diarias h ON h.codigo_eco = e.codigo_eco AND h.fecha = CURDATE()
        LEFT JOIN utilizacion u   ON u.codigo_eco = e.codigo_eco AND u.fecha = CURDATE()
        LEFT JOIN obras ob ON ob.id = m.id_obra
        ORDER BY e.codigo_eco
    """)

def get_maquinas_mapa():
    """Última posición GPS de cada equipo para el mapa."""
    return query("""
        SELECT e.codigo_eco, e.serie, e.nombre_equipo, e.marca, e.modelo,
               e.latitud, e.longitud, e.nivel_combustible,
               e.horas_totales_horometro, e.fecha_ultima_actualizacion,
               m.clasificacion, m.eco AS maquina_eco, ob.nombre AS obra_nombre
        FROM estado e
        INNER JOIN (
            SELECT codigo_eco, MAX(fecha_ultima_actualizacion) AS ultima
            FROM estado GROUP BY codigo_eco
        ) ult ON ult.codigo_eco = e.codigo_eco
              AND ult.ultima    = e.fecha_ultima_actualizacion
        LEFT JOIN maquinas m ON m.eco = e.codigo_eco
        LEFT JOIN obras ob   ON ob.id = m.id_obra
        ORDER BY e.codigo_eco
    """)

def get_consumo_semana():
    return query("""
        SELECT fecha, ROUND(SUM(litros_consumidos),2) AS litros_consumidos,
               ROUND(SUM(horas_maquina),2) AS horas_maquina
        FROM utilizacion WHERE fecha >= CURDATE() - INTERVAL 7 DAY
        GROUP BY fecha ORDER BY fecha
    """)

def get_horas_semana():
    return query("""
        SELECT fecha, ROUND(SUM(horas_trabajadas),2) AS horas_trabajadas,
               ROUND(SUM(horas_ralenti),2) AS horas_ralenti
        FROM horas_diarias WHERE fecha >= CURDATE() - INTERVAL 7 DAY
        GROUP BY fecha ORDER BY fecha
    """)

def get_top_consumo(limit=10):
    return query("""
        SELECT u.codigo_eco, m.nombre_equipo, m.marca, m.clasificacion,
               ROUND(SUM(u.litros_consumidos),1) AS total_litros,
               ROUND(AVG(u.litros_hora),2) AS promedio_lts_hora,
               ROUND(SUM(u.horas_maquina),1) AS total_horas
        FROM utilizacion u
        LEFT JOIN maquinas m ON m.eco=u.codigo_eco
        WHERE u.fecha >= CURDATE() - INTERVAL 7 DAY
        GROUP BY u.codigo_eco, m.nombre_equipo, m.marca, m.clasificacion
        ORDER BY total_litros DESC LIMIT %s
    """, (limit,))

def insertar_estado(d):
    """Inserta una nueva lectura de telemetría en estado.
    Cada llamada crea una fila nueva — el historial completo queda en esta tabla."""
    execute("""
        INSERT INTO estado
            (codigo_eco, serie, nombre_equipo, marca, modelo,
             fecha_ultima_actualizacion, latitud, longitud,
             horas_totales_horometro, nivel_combustible, capacidad_litros)
        VALUES (%(eco)s, %(serie)s, %(nombre_equipo)s, %(marca)s, %(modelo)s,
                %(fecha)s, %(lat)s, %(lon)s, %(horometro)s,
                %(nivel_combustible)s, %(capacidad_litros)s)
    """, d)

# Alias para no romper código viejo que llame a upsert_estado
upsert_estado = insertar_estado

def upsert_horas(d):
    execute("""
        INSERT INTO horas_diarias
            (codigo_eco,serie,nombre_equipo,marca,modelo,fecha,
             horas_trabajadas,horas_motor_conectado,horas_ralenti,motor_desconectado)
        VALUES (%(eco)s,%(serie)s,%(nombre_equipo)s,%(marca)s,%(modelo)s,%(fecha)s,
                %(horas_trabajadas)s,%(horas_motor_conectado)s,%(horas_ralenti)s,%(motor_desconectado)s)
        ON DUPLICATE KEY UPDATE
            horas_trabajadas=VALUES(horas_trabajadas),
            horas_motor_conectado=VALUES(horas_motor_conectado),
            horas_ralenti=VALUES(horas_ralenti),
            motor_desconectado=VALUES(motor_desconectado)
    """, d)

def upsert_utilizacion(d):
    d.setdefault("ralenti_porcentaje", None)
    execute("""
        INSERT INTO utilizacion
            (codigo_eco,serie,nombre_equipo,marca,modelo,fecha,
             litros_hora,litros_consumidos,horas_maquina,horas_ralenti,ralenti_porcentaje)
        VALUES (%(eco)s,%(serie)s,%(nombre_equipo)s,%(marca)s,%(modelo)s,%(fecha)s,
                %(litros_hora)s,%(litros_consumidos)s,%(horas_maquina)s,%(horas_ralenti)s,%(ralenti_porcentaje)s)
        ON DUPLICATE KEY UPDATE
            litros_hora=VALUES(litros_hora),
            litros_consumidos=VALUES(litros_consumidos),
            horas_maquina=VALUES(horas_maquina),
            horas_ralenti=VALUES(horas_ralenti),
            ralenti_porcentaje=VALUES(ralenti_porcentaje)
    """, d)

# ── MAQUINAS ──────────────────────────────────────────────────────


def get_clasificaciones():
    rows = query("SELECT DISTINCT clasificacion FROM maquinas WHERE clasificacion<>'' ORDER BY clasificacion")
    return [r["clasificacion"] for r in rows]

def get_maquinas(search=None, clasificacion=None):
    sql = """
        SELECT m.*, e.latitud, e.longitud, e.nivel_combustible,
               e.horas_totales_horometro, e.fecha_ultima_actualizacion,
               ob.nombre AS obra_nombre
        FROM maquinas m
        LEFT JOIN (
            SELECT e1.*
            FROM estado e1
            INNER JOIN (
                SELECT codigo_eco, MAX(fecha_ultima_actualizacion) AS ultima
                FROM estado GROUP BY codigo_eco
            ) ult ON ult.codigo_eco = e1.codigo_eco
                  AND ult.ultima    = e1.fecha_ultima_actualizacion
        ) e ON e.codigo_eco = m.eco
        LEFT JOIN obras ob ON ob.id=m.id_obra
        WHERE 1=1
    """
    params = []
    if search:
        sql += " AND (m.eco LIKE %s OR m.nombre_equipo LIKE %s OR m.marca LIKE %s OR m.serie LIKE %s)"
        params += [f"%{search}%"]*4
    if clasificacion:
        sql += " AND m.clasificacion=%s"; params.append(clasificacion)
    sql += " ORDER BY m.eco"
    return query(sql, params)

def get_maquina(eco):
    return query("""
        SELECT m.*, e.latitud, e.longitud, e.nivel_combustible,
               e.horas_totales_horometro, e.fecha_ultima_actualizacion,
               e.capacidad_litros AS cap_estado, ob.nombre AS obra_nombre
        FROM maquinas m
        LEFT JOIN (
            SELECT e1.*
            FROM estado e1
            INNER JOIN (
                SELECT codigo_eco, MAX(fecha_ultima_actualizacion) AS ultima
                FROM estado GROUP BY codigo_eco
            ) ult ON ult.codigo_eco = e1.codigo_eco
                  AND ult.ultima    = e1.fecha_ultima_actualizacion
        ) e ON e.codigo_eco = m.eco
        LEFT JOIN obras ob ON ob.id=m.id_obra
        WHERE m.eco=%s
    """, (eco,), one=True)

def crear_maquina(d):
    return execute("""
        INSERT INTO maquinas
            (eco,proveedor,nombre_equipo,marca,modelo,serie,
             anio,clasificacion,cantidad,id_obra,ubicacion,link_ubicacion)
        VALUES (%(eco)s,%(proveedor)s,%(nombre_equipo)s,%(marca)s,%(modelo)s,
                %(serie)s,%(anio)s,%(clasificacion)s,%(cantidad)s,
                %(id_obra)s,%(ubicacion)s,%(link_ubicacion)s)
    """, d)

def actualizar_maquina(d):
    execute("""
        UPDATE maquinas SET proveedor=%(proveedor)s, nombre_equipo=%(nombre_equipo)s,
               marca=%(marca)s, modelo=%(modelo)s, serie=%(serie)s,
               anio=%(anio)s, clasificacion=%(clasificacion)s, cantidad=%(cantidad)s,
               id_obra=%(id_obra)s, ubicacion=%(ubicacion)s, link_ubicacion=%(link_ubicacion)s
        WHERE eco=%(eco)s
    """, d)

def get_horas_maquina(eco, dias=30):
    return query("""
        SELECT fecha, horas_trabajadas, horas_motor_conectado, horas_ralenti, motor_desconectado
        FROM horas_diarias WHERE codigo_eco=%s AND fecha >= CURDATE() - INTERVAL %s DAY
        ORDER BY fecha
    """, (eco, dias))

def get_consumo_maquina(eco, dias=30):
    return query("""
        SELECT fecha, litros_consumidos, litros_hora, horas_maquina, horas_ralenti
        FROM utilizacion WHERE codigo_eco=%s AND fecha >= CURDATE() - INTERVAL %s DAY
        ORDER BY fecha
    """, (eco, dias))

def get_reportes_maquina(eco, dias=30):
    return query("""
        SELECT fecha, litros_cargados, litros_telemetria, litros_faltantes,
               desviacion_pct, semaforo
        FROM reportes_combustible
        WHERE codigo_eco=%s AND fecha >= CURDATE() - INTERVAL %s DAY
        ORDER BY fecha
    """, (eco, dias))

# ── OBRAS ─────────────────────────────────────────────────────────
def get_obras(archivada=0):
    """archivada=0 -> obras vigentes (en ejecución); archivada=1 -> archivo histórico;
    archivada=None -> todas."""
    sql = """
        SELECT ob.*, COUNT(m.id) AS total_equipos
        FROM obras ob LEFT JOIN maquinas m ON m.id_obra=ob.id
    """
    p = []
    if archivada is not None:
        sql += " WHERE ob.archivada=%s"
        p.append(1 if archivada else 0)
    sql += " GROUP BY ob.id ORDER BY ob.estado, ob.nombre"
    return query(sql, p)

def get_obra(oid):
    return query("SELECT * FROM obras WHERE id=%s", (oid,), one=True)

def archivar_obra(oid):
    execute("UPDATE obras SET archivada=1 WHERE id=%s", (oid,))

def desarchivar_obra(oid):
    execute("UPDATE obras SET archivada=0 WHERE id=%s", (oid,))

def crear_obra(d):
    return execute("""
        INSERT INTO obras (nombre,cliente,ubicacion,fecha_inicio,fecha_fin,estado)
        VALUES (%(nombre)s,%(cliente)s,%(ubicacion)s,%(fecha_inicio)s,%(fecha_fin)s,%(estado)s)
    """, d)

def actualizar_obra(d):
    execute("""
        UPDATE obras SET nombre=%(nombre)s, cliente=%(cliente)s, ubicacion=%(ubicacion)s,
               fecha_inicio=%(fecha_inicio)s, fecha_fin=%(fecha_fin)s, estado=%(estado)s
        WHERE id=%(id)s
    """, d)

def get_equipos_obra(oid):
    return query("""
        SELECT m.eco, m.nombre_equipo, m.marca, m.modelo,
               e.nivel_combustible, e.horas_totales_horometro, h.horas_trabajadas
        FROM maquinas m
        LEFT JOIN (
            SELECT e1.*
            FROM estado e1
            INNER JOIN (
                SELECT codigo_eco, MAX(fecha_ultima_actualizacion) AS ultima
                FROM estado GROUP BY codigo_eco
            ) ult ON ult.codigo_eco = e1.codigo_eco
                  AND ult.ultima    = e1.fecha_ultima_actualizacion
        ) e ON e.codigo_eco = m.eco
        LEFT JOIN horas_diarias h ON h.codigo_eco=m.eco AND h.fecha=CURDATE()
        WHERE m.id_obra=%s ORDER BY m.eco
    """, (oid,))



def get_maquinas_para_asignar(id_obra_actual):
    """Obtiene las máquinas que están libres o en otra obra distinta a la actual."""
    return query("""
        SELECT eco, nombre_equipo, serie, marca 
        FROM maquinas 
        WHERE id_obra IS NULL OR id_obra != %s 
        ORDER BY eco
    """, (id_obra_actual,))


def actualizar_obra_maquina(eco, id_obra):
    """Actualiza a qué obra pertenece una máquina (id_obra puede ser None para liberarla)."""
    execute("UPDATE maquinas SET id_obra=%s WHERE eco=%s", (id_obra, eco))



# ══════════════════════════════════════════════════════════════════
#  REPORTES 360 · COMBUSTIBLE  (auditoría cargado vs telemetría)
# ══════════════════════════════════════════════════════════════════
def get_reportes_combustible(fi=None, ff=None, semaforo=None, obra=None, eco=None):
    sql = """
        SELECT r.*, ob.nombre AS obra_nombre
        FROM reportes_combustible r
        LEFT JOIN obras ob ON ob.id=r.id_obra
        WHERE 1=1
    """
    p = []
    if fi: sql += " AND r.fecha >= %s"; p.append(fi)
    if ff: sql += " AND r.fecha <= %s"; p.append(ff)
    if semaforo: sql += " AND r.semaforo=%s"; p.append(semaforo)
    if obra: sql += " AND r.id_obra=%s"; p.append(obra)
    if eco: sql += " AND r.codigo_eco=%s"; p.append(eco)
    sql += " ORDER BY r.fecha DESC, FIELD(r.semaforo,'Fraude Probable','Alerta','Revisar','OK'), r.codigo_eco"
    return query(sql, p)

def get_combustible_kpis(fi, ff):
    return query("""
        SELECT
            COUNT(*) AS total_reportes,
            COALESCE(SUM(litros_cargados),0)   AS total_cargados,
            COALESCE(SUM(litros_telemetria),0) AS total_telemetria,
            COALESCE(SUM(litros_faltantes),0)  AS total_faltantes,
            SUM(semaforo='OK')               AS n_ok,
            SUM(semaforo='Revisar')          AS n_revisar,
            SUM(semaforo='Alerta')           AS n_alerta,
            SUM(semaforo='Fraude Probable')  AS n_fraude
        FROM reportes_combustible
        WHERE fecha BETWEEN %s AND %s
    """, (fi, ff), one=True)

def get_combustible_por_obra(fi, ff):
    return query("""
        SELECT ob.nombre AS obra, COUNT(*) AS reportes,
               ROUND(SUM(r.litros_cargados),1)   AS cargados,
               ROUND(SUM(r.litros_telemetria),1) AS telemetria,
               ROUND(SUM(r.litros_faltantes),1)  AS faltantes,
               SUM(r.semaforo IN ('Alerta','Fraude Probable')) AS criticos
        FROM reportes_combustible r
        LEFT JOIN obras ob ON ob.id=r.id_obra
        WHERE r.fecha BETWEEN %s AND %s
        GROUP BY r.id_obra, ob.nombre
        ORDER BY faltantes DESC
    """, (fi, ff))

# ── RESUMEN COMBUSTIBLE POR OBRA (réplica de la hoja "Resumen" del Excel) ──
def get_resumen_combustible_obra(fi, ff):
    """
    Réplica de la hoja 'Resumen' del reporte de Excel:
      Tabla 1 (cargas):  Reporte Telemetría vs Reporte Obra por obra,
                          con Diferencia (telemetría - obra) y # de Equipos.
      Tabla 2 (consumo):  Consumo Telemetría vs Cargas Telemetría por obra,
                          con Diferencia (cargas - consumo).
    """
    cargas = query("""
        SELECT COALESCE(NULLIF(TRIM(ob.nombre),''), 'SIN OBRA') AS obra,
               ROUND(SUM(r.litros_telemetria),0) AS reporte_telemetria,
               ROUND(SUM(r.litros_cargados),0)   AS reporte_obra,
               COUNT(DISTINCT r.codigo_eco)       AS equipos
        FROM reportes_combustible r
        LEFT JOIN obras ob ON ob.id = r.id_obra
        WHERE r.fecha BETWEEN %s AND %s
        GROUP BY r.id_obra, ob.nombre
    """, (fi, ff))

    consumos = query("""
        SELECT COALESCE(NULLIF(TRIM(ob.nombre),''), 'SIN OBRA') AS obra,
               ROUND(SUM(u.litros_consumidos),0) AS consumo_telemetria
        FROM utilizacion u
        LEFT JOIN maquinas m ON m.eco = u.codigo_eco
        LEFT JOIN obras   ob ON ob.id = m.id_obra
        WHERE u.fecha BETWEEN %s AND %s
        GROUP BY m.id_obra, ob.nombre
    """, (fi, ff))

    mapa_consumo = {c["obra"]: float(c["consumo_telemetria"] or 0) for c in consumos}

    filas = []
    for c in cargas:
        obra       = c["obra"]
        tele       = float(c["reporte_telemetria"] or 0)
        obra_total = float(c["reporte_obra"] or 0)
        consumo    = mapa_consumo.pop(obra, 0.0)
        filas.append({
            "obra":                obra,
            "reporte_telemetria":  tele,
            "reporte_obra":        obra_total,
            "diferencia_carga":    round(tele - obra_total, 0),
            "equipos":             int(c["equipos"] or 0),
            "consumo_telemetria":  consumo,
            "cargas_telemetria":   tele,
            "diferencia_consumo":  round(tele - consumo, 0),
        })

    # Obras que solo tienen consumo registrado (sin reportes_combustible en el rango)
    for obra, consumo in mapa_consumo.items():
        filas.append({
            "obra":                obra,
            "reporte_telemetria":  0.0,
            "reporte_obra":        0.0,
            "diferencia_carga":    0.0,
            "equipos":             0,
            "consumo_telemetria":  consumo,
            "cargas_telemetria":   0.0,
            "diferencia_consumo":  round(0.0 - consumo, 0),
        })

    filas.sort(key=lambda f: f["reporte_telemetria"], reverse=True)
    return filas

# ── CARGAS DE TELEMETRÍA DETECTADAS (histórico real, semanal) ─────
def get_cargas_semanal_telemetria(semanas=8):
    """
    Detecta cargas reales de combustible a partir del histórico de telemetría
    (tabla 'estado', que guarda una fila nueva por cada lectura, nunca se
    sobrescribe). Una 'carga' es cuando el nivel de combustible SUBE entre
    dos lecturas consecutivas del mismo equipo.

    Umbral: se ignoran subidas menores a 3 puntos porcentuales para filtrar
    el ruido normal del sensor (vibración, redondeo, etc.). Ajustable si
    detectan que se están perdiendo cargas pequeñas o colando falsos positivos.
    """
    return query("""
        WITH lecturas AS (
            SELECT codigo_eco, fecha_ultima_actualizacion AS fecha_hora,
                   nivel_combustible, capacidad_litros,
                   LAG(nivel_combustible) OVER (
                       PARTITION BY codigo_eco ORDER BY fecha_ultima_actualizacion
                   ) AS nivel_anterior
            FROM estado
            WHERE fecha_ultima_actualizacion >= CURDATE() - INTERVAL %s WEEK
        ),
        cargas AS (
            SELECT fecha_hora,
                   (nivel_combustible - nivel_anterior) / 100 * capacidad_litros AS litros_carga
            FROM lecturas
            WHERE nivel_anterior IS NOT NULL
              AND (nivel_combustible - nivel_anterior) >= 3
        )
        SELECT YEARWEEK(fecha_hora, 3) AS semana_key,
               MIN(DATE(fecha_hora))   AS semana_inicio,
               ROUND(SUM(litros_carga), 0) AS litros_telemetria
        FROM cargas
        GROUP BY semana_key
        ORDER BY semana_key
    """, (semanas,))

def get_reporte_semanal(semanas=8):
    """Suma de litros cargados (reporte manual/obra) agrupados por semana."""
    return query("""
        SELECT YEARWEEK(fecha, 3) AS semana_key,
               MIN(fecha)         AS semana_inicio,
               ROUND(SUM(litros_cargados), 0) AS litros_reporte
        FROM reportes_combustible
        WHERE fecha >= CURDATE() - INTERVAL %s WEEK
        GROUP BY semana_key
        ORDER BY semana_key
    """, (semanas,))

def get_cargas_vs_reporte_semanal(semanas=8):
    """
    Combina, semana por semana:
      - litros_telemetria: cargas detectadas por subida de nivel en 'estado'
      - litros_reporte:    litros_cargados capturados manualmente (obra)
    Si una semana solo tiene datos de un lado, la otra columna sale en 0
    (no se inventan datos).
    """
    tele = get_cargas_semanal_telemetria(semanas)
    rep  = get_reporte_semanal(semanas)

    mapa_tele = {r["semana_key"]: r for r in tele}
    mapa_rep  = {r["semana_key"]: r for r in rep}
    claves = sorted(set(mapa_tele) | set(mapa_rep))

    filas = []
    for k in claves:
        base = mapa_tele.get(k) or mapa_rep.get(k)
        inicio = base["semana_inicio"]
        filas.append({
            "semana_key":         k,
            "semana_inicio":      inicio.strftime("%Y-%m-%d") if inicio else None,
            "semana_label":       ("Sem " + inicio.strftime("%d/%m")) if inicio else str(k),
            "litros_telemetria":  float(mapa_tele.get(k, {}).get("litros_telemetria") or 0),
            "litros_reporte":     float(mapa_rep.get(k, {}).get("litros_reporte") or 0),
        })
    return filas

def get_combustible_tendencia(fi, ff):
    return query("""
        SELECT fecha,
               ROUND(SUM(litros_cargados),1)   AS cargados,
               ROUND(SUM(litros_telemetria),1) AS telemetria,
               ROUND(SUM(litros_faltantes),1)  AS faltantes
        FROM reportes_combustible
        WHERE fecha BETWEEN %s AND %s
        GROUP BY fecha ORDER BY fecha
    """, (fi, ff))

def crear_reporte_combustible(d):
    """d: eco, nombre_equipo, marca, id_obra, fecha, semana, operador,
           litros_cargados, litros_telemetria, horas_maquina, observaciones, registrado_por"""
    faltantes, desv, sem = calcular_semaforo(d.get("litros_cargados"), d.get("litros_telemetria"))
    d = dict(d)
    d["litros_faltantes"] = faltantes
    d["desviacion_pct"]   = desv
    d["semaforo"]         = sem
    return execute("""
        INSERT INTO reportes_combustible
            (codigo_eco,nombre_equipo,marca,id_obra,fecha,semana,operador,
             litros_cargados,litros_telemetria,litros_faltantes,desviacion_pct,
             semaforo,horas_maquina,observaciones,registrado_por)
        VALUES (%(eco)s,%(nombre_equipo)s,%(marca)s,%(id_obra)s,%(fecha)s,%(semana)s,%(operador)s,
                %(litros_cargados)s,%(litros_telemetria)s,%(litros_faltantes)s,%(desviacion_pct)s,
                %(semaforo)s,%(horas_maquina)s,%(observaciones)s,%(registrado_por)s)
        ON DUPLICATE KEY UPDATE
            litros_cargados=VALUES(litros_cargados),
            litros_telemetria=VALUES(litros_telemetria),
            litros_faltantes=VALUES(litros_faltantes),
            desviacion_pct=VALUES(desviacion_pct),
            semaforo=VALUES(semaforo),
            horas_maquina=VALUES(horas_maquina),
            observaciones=VALUES(observaciones),
            operador=VALUES(operador)
    """, d)

def marcar_reporte_justificado(rid, justificado, observaciones=None):
    if observaciones is not None:
        execute("UPDATE reportes_combustible SET justificado=%s, observaciones=%s WHERE id=%s",
                (justificado, observaciones, rid))
    else:
        execute("UPDATE reportes_combustible SET justificado=%s WHERE id=%s", (justificado, rid))

def telemetria_consumo_dia(eco, fecha):
    r = query("SELECT litros_consumidos, horas_maquina FROM utilizacion WHERE codigo_eco=%s AND fecha=%s",
              (eco, fecha), one=True)
    return r or {}

# ══════════════════════════════════════════════════════════════════
#  DOCUMENTOS
# ══════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════
#  CARPETAS DE DOCUMENTOS
# ══════════════════════════════════════════════════════════════════
def get_carpetas(id_obra=None):
    """Devuelve carpetas, opcionalmente filtradas por obra."""
    if id_obra:
        return query("SELECT * FROM doc_carpetas WHERE id_obra=%s ORDER BY padre_id ASC, nombre ASC", (id_obra,))
    return query("SELECT * FROM doc_carpetas ORDER BY padre_id ASC, nombre ASC")

def crear_carpeta(nombre, padre_id=None, id_obra=None):
    return execute(
        "INSERT INTO doc_carpetas (nombre, padre_id, id_obra) VALUES (%s, %s, %s)",
        (nombre, padre_id or None, id_obra or None))

def eliminar_carpeta(cid):
    # Mueve documentos huérfanos a sin-carpeta
    execute("UPDATE documentos SET id_carpeta=NULL WHERE id_carpeta=%s", (cid,))
    # Remueve subcarpetas recursivamente (nivel 2 máximo por ahora)
    subcarpetas = query("SELECT id FROM doc_carpetas WHERE padre_id=%s", (cid,))
    for sc in subcarpetas:
        execute("UPDATE documentos SET id_carpeta=NULL WHERE id_carpeta=%s", (sc["id"],))
        execute("DELETE FROM doc_carpetas WHERE id=%s", (sc["id"],))
    execute("DELETE FROM doc_carpetas WHERE id=%s", (cid,))

def get_documentos(id_maquina=None, id_obra=None, tipo=None, search=None, id_carpeta="__none__"):
    sql = """SELECT d.*, u.nombre AS subido_por_nombre, m.eco AS maquina_eco,
                    ob.nombre AS obra_nombre
             FROM documentos d
             LEFT JOIN usuarios u ON u.id=d.subido_por
             LEFT JOIN maquinas m ON m.id=d.id_maquina
             LEFT JOIN obras ob   ON ob.id=d.id_obra
             WHERE 1=1"""
    p = []
    if id_maquina: sql += " AND d.id_maquina=%s"; p.append(id_maquina)
    if id_obra:    sql += " AND d.id_obra=%s"; p.append(id_obra)
    if tipo:       sql += " AND d.tipo=%s"; p.append(tipo)
    if search:     sql += " AND d.nombre LIKE %s"; p.append(f"%{search}%")
    if id_carpeta not in ("__none__", "__all__"):
        if id_carpeta is None:
            sql += " AND d.id_carpeta IS NULL"
        else:
            sql += " AND d.id_carpeta=%s"; p.append(id_carpeta)
    elif id_carpeta == "__none__":
        sql += " AND d.id_carpeta IS NULL"
    # __all__ → sin filtro de carpeta
    sql += " ORDER BY d.subido_en DESC"
    return query(sql, p)

def crear_documento(tipo, nombre, archivo, id_maquina, id_obra, subido_por, id_carpeta=None):
    return execute(
        "INSERT INTO documentos (tipo,nombre,archivo,id_maquina,id_obra,subido_por,id_carpeta) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (tipo, nombre, archivo, id_maquina or None, id_obra or None, subido_por, id_carpeta or None))

def eliminar_documento(did):
    doc = query("SELECT * FROM documentos WHERE id=%s", (did,), one=True)
    execute("DELETE FROM documentos WHERE id=%s", (did,))
    return doc

# ══════════════════════════════════════════════════════════════════
#  INSPECCIONES
# ══════════════════════════════════════════════════════════════════
def get_inspecciones(fi=None, ff=None, resultado=None):
    sql = """SELECT i.*, ob.nombre AS obra_nombre
             FROM inspecciones i LEFT JOIN obras ob ON ob.id=i.id_obra WHERE 1=1"""
    p = []
    if fi: sql += " AND i.fecha >= %s"; p.append(fi)
    if ff: sql += " AND i.fecha <= %s"; p.append(ff)
    if resultado: sql += " AND i.resultado=%s"; p.append(resultado)
    sql += " ORDER BY i.fecha DESC, i.id DESC"
    return query(sql, p)

def crear_inspeccion(d):
    folio = "INS-" + str(int(__import__("time").time()))[-6:]
    d = dict(d); d["folio"] = folio
    execute("""
        INSERT INTO inspecciones
            (folio,codigo_eco,id_obra,fecha,inspector,tipo,resultado,severidad,hallazgos,registrado_por)
        VALUES (%(folio)s,%(codigo_eco)s,%(id_obra)s,%(fecha)s,%(inspector)s,%(tipo)s,
                %(resultado)s,%(severidad)s,%(hallazgos)s,%(registrado_por)s)
    """, d)
    return folio

# ══════════════════════════════════════════════════════════════════
#  INCIDENTES
# ══════════════════════════════════════════════════════════════════
def get_incidentes(estado=None, severidad=None):
    sql = """SELECT i.*, ob.nombre AS obra_nombre
             FROM incidentes i LEFT JOIN obras ob ON ob.id=i.id_obra WHERE 1=1"""
    p = []
    if estado: sql += " AND i.estado=%s"; p.append(estado)
    if severidad: sql += " AND i.severidad=%s"; p.append(severidad)
    sql += " ORDER BY FIELD(i.estado,'abierto','en_proceso','cerrado'), FIELD(i.severidad,'critico','alto','medio','bajo'), i.fecha DESC"
    return query(sql, p)

def crear_incidente(d):
    folio = "INC-" + str(int(__import__("time").time()))[-6:]
    d = dict(d); d["folio"] = folio
    execute("""
        INSERT INTO incidentes
            (folio,codigo_eco,id_obra,fecha,tipo,descripcion,severidad,estado,responsable,reportado_por)
        VALUES (%(folio)s,%(codigo_eco)s,%(id_obra)s,%(fecha)s,%(tipo)s,%(descripcion)s,
                %(severidad)s,%(estado)s,%(responsable)s,%(reportado_por)s)
    """, d)
    return folio

def actualizar_estado_incidente(iid, estado):
    execute("UPDATE incidentes SET estado=%s WHERE id=%s", (estado, iid))

# ══════════════════════════════════════════════════════════════════
#  REGISTRO DIARIO
# ══════════════════════════════════════════════════════════════════
def get_registros(fi=None, ff=None, obra=None):
    sql = """SELECT r.*, ob.nombre AS obra_nombre
             FROM registro_diario r LEFT JOIN obras ob ON ob.id=r.id_obra WHERE 1=1"""
    p = []
    if fi: sql += " AND r.fecha >= %s"; p.append(fi)
    if ff: sql += " AND r.fecha <= %s"; p.append(ff)
    if obra: sql += " AND r.id_obra=%s"; p.append(obra)
    sql += " ORDER BY r.fecha DESC, r.id DESC"
    return query(sql, p)

def crear_registro(d):
    return execute("""
        INSERT INTO registro_diario
            (fecha,id_obra,autor,clima,equipos_activos,notas,registrado_por)
        VALUES (%(fecha)s,%(id_obra)s,%(autor)s,%(clima)s,%(equipos_activos)s,%(notas)s,%(registrado_por)s)
    """, d)

# ══════════════════════════════════════════════════════════════════
#  EXPORTAR  — todas las funciones aceptan lista=[] (vacío = todos)
# ══════════════════════════════════════════════════════════════════


def _filtro_eco(campo, lista):
    """Devuelve (fragmento_sql, params_extra) para filtrar por lista de ECOs.
    Aplica TRIM para evitar problemas con espacios ocultos en la base de datos."""
    if not lista:
        return "", []
    placeholders = ",".join(["%s"] * len(lista))
    # Usamos TRIM() para limpiar los espacios de la columna en la base de datos
    return f" AND TRIM({campo}) IN ({placeholders})", [e.strip() for e in lista]


def get_estado_export(fi, ff, lista=None):
    """Exporta el historial de lecturas de estado filtrado por fechas y equipos.
    lista: lista de codigo_eco a incluir; None o [] = todos."""
    lista = lista or []
    extra, extra_params = _filtro_eco("codigo_eco", lista)
    sql = f"""
        SELECT id, codigo_eco, serie, nombre_equipo, marca, modelo, fecha_ultima_actualizacion,
               latitud, longitud, horas_totales_horometro, nivel_combustible, capacidad_litros
        FROM estado
        WHERE DATE(fecha_ultima_actualizacion) BETWEEN %s AND %s{extra}
        ORDER BY codigo_eco, fecha_ultima_actualizacion
    """
    return query(sql, [fi, ff] + extra_params)


def get_horas_export(fi, ff, lista=None):
    """Exporta horas diarias entre fi y ff.
    lista: lista de codigo_eco a incluir; None o [] = todos."""
    lista = lista or []
    extra, extra_params = _filtro_eco("codigo_eco", lista)
    sql = f"""
        SELECT codigo_eco, nombre_equipo, marca, modelo, fecha,
               horas_trabajadas, horas_motor_conectado, horas_ralenti, motor_desconectado
        FROM horas_diarias
        WHERE fecha BETWEEN %s AND %s{extra}
        ORDER BY codigo_eco, fecha
    """
    return query(sql, [fi, ff] + extra_params)


def get_utilizacion_export(fi, ff, lista=None):
    """Exporta utilización y consumo entre fi y ff.
    lista: lista de codigo_eco a incluir; None o [] = todos."""
    lista = lista or []
    extra, extra_params = _filtro_eco("codigo_eco", lista)
    sql = f"""
        SELECT codigo_eco, nombre_equipo, marca, modelo, fecha,
               litros_hora, litros_consumidos, horas_maquina, horas_ralenti
        FROM utilizacion
        WHERE fecha BETWEEN %s AND %s{extra}
        ORDER BY codigo_eco, fecha
    """
    return query(sql, [fi, ff] + extra_params)


def get_combustible_export(fi, ff, lista=None):
    """Exporta reportes 360 de combustible entre fi y ff.
    lista: lista de codigo_eco a incluir; None o [] = todos."""
    lista = lista or []
    extra, extra_params = _filtro_eco("r.codigo_eco", lista)
    sql = f"""
        SELECT r.codigo_eco, r.nombre_equipo, r.marca, ob.nombre AS obra, r.fecha,
               r.operador, r.litros_cargados, r.litros_telemetria, r.litros_faltantes,
               r.desviacion_pct, r.semaforo, r.justificado, r.observaciones
        FROM reportes_combustible r
        LEFT JOIN obras ob ON ob.id = r.id_obra
        WHERE r.fecha BETWEEN %s AND %s{extra}
        ORDER BY r.fecha, r.codigo_eco
    """
    return query(sql, [fi, ff] + extra_params)

# ══════════════════════════════════════════════════════════════════
#  PERMISOS CRUD POR ROL
# ══════════════════════════════════════════════════════════════════

MODULOS_PERMISOS = [
    ("equipos",            "Equipos y Maquinaria"),
    ("obras",              "Obras"),
    ("documentos",         "Documentos"),
    ("inspecciones",       "Inspecciones"),
    ("incidentes",         "Incidentes"),
    ("registro",           "Registro Diario"),
    ("combustible",        "Combustible / Reportes 360"),
    ("mapa",               "Mapa GPS"),
    ("planta",             "Planta de Asfalto"),
    ("dashboard_completo", "Dashboard completo (KPIs, Alertas, Telemetría)"),
    ("exportar",           "Exportar Excel"),
    ("usuarios",           "Usuarios"),
]

ROLES_PERMISOS = ["admin", "supervisor", "operador", "reportes", "cliente"]

# Nombres visibles de cada rol (el código interno admin/supervisor/operador/
# reportes/cliente NO cambia — se sigue usando en sesión, permisos_rol, la
# tabla usuarios y las URLs de /permisos — solo cambia lo que se muestra).
ROLES_LABELS = {
    "admin":      "Admin",
    "supervisor": "Superintendente de Obra",
    "operador":   "Administrador de Obra",
    "reportes":   "Control Interno y Auditoría",
    "cliente":    "Operación de Proyectos",
}

# Roles que administran obra por obra: solo pueden modificar la obra
# que tienen asignada en usuarios.id_obra_asignada
ROLES_RESTRINGIDOS_A_OBRA = ("supervisor", "operador")

ACCIONES = ["crear", "leer", "editar", "eliminar"]

def _init_tabla_permisos():
    """Crea la tabla permisos_rol si no existe."""
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS permisos_rol (
            id       INT AUTO_INCREMENT PRIMARY KEY,
            rol      VARCHAR(20) NOT NULL,
            modulo   VARCHAR(40) NOT NULL,
            crear    TINYINT(1) NOT NULL DEFAULT 0,
            leer     TINYINT(1) NOT NULL DEFAULT 0,
            editar   TINYINT(1) NOT NULL DEFAULT 0,
            eliminar TINYINT(1) NOT NULL DEFAULT 0,
            UNIQUE KEY uq_rol_modulo (rol, modulo)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

def _defaults_permisos():
    """Devuelve los permisos por defecto para cada rol."""
    # (crear, leer, editar, eliminar)
    defaults = {
        "admin":      {m: (1,1,1,1) for m,_ in MODULOS_PERMISOS},
        "supervisor": {
            "equipos":     (0,1,1,0), "obras":       (0,1,1,0),
            "documentos":  (1,1,1,1), "inspecciones":(1,1,1,0),
            "incidentes":  (1,1,1,0), "registro":    (1,1,1,0),
            "combustible": (1,1,1,0), "mapa":        (0,1,0,0),
            "planta":      (1,1,1,0), "dashboard_completo": (0,0,0,0),
            "exportar":    (0,1,0,0), "usuarios":    (0,0,0,0),
        },
        "operador": {
            "equipos":     (0,1,0,0), "obras":       (0,1,0,0),
            "documentos":  (0,1,0,0), "inspecciones":(1,1,0,0),
            "incidentes":  (1,1,0,0), "registro":    (1,1,1,0),
            "combustible": (0,0,0,0), "mapa":        (0,1,0,0),
            "planta":      (1,1,1,0), "dashboard_completo": (0,0,0,0),
            "exportar":    (0,0,0,0), "usuarios":    (0,0,0,0),
        },
        "reportes": {
            "equipos":     (0,1,0,0), "obras":       (0,1,0,0),
            "documentos":  (0,1,0,0), "inspecciones":(0,1,0,0),
            "incidentes":  (0,1,0,0), "registro":    (0,1,0,0),
            "combustible": (1,1,1,0), "mapa":        (0,1,0,0),
            "planta":      (0,0,0,0), "dashboard_completo": (0,0,0,0),
            "exportar":    (0,1,0,0), "usuarios":    (0,0,0,0),
        },
        "cliente": {
            "equipos":     (0,1,0,0), "obras":       (0,1,0,0),
            "documentos":  (0,1,0,0), "inspecciones":(0,1,0,0),
            "incidentes":  (0,0,0,0), "registro":    (0,1,0,0),
            "combustible": (0,0,0,0), "mapa":        (0,1,0,0),
            "planta":      (0,0,0,0), "dashboard_completo": (0,0,0,0),
            "exportar":    (0,0,0,0), "usuarios":    (0,0,0,0),
        },
    }
    return defaults

def get_permisos_rol(rol):
    """Devuelve dict {modulo: {crear,leer,editar,eliminar}} para un rol."""
    filas = query("SELECT * FROM permisos_rol WHERE rol=%s", (rol,))
    resultado = {}
    for f in filas:
        resultado[f["modulo"]] = {
            "crear": bool(f["crear"]), "leer": bool(f["leer"]),
            "editar": bool(f["editar"]), "eliminar": bool(f["eliminar"])
        }
    return resultado

def get_todos_permisos():
    """Devuelve {rol: {modulo: {accion: bool}}} para todos los roles."""
    filas = query("SELECT * FROM permisos_rol ORDER BY rol, modulo")
    result = {}
    for f in filas:
        r = f["rol"]
        if r not in result: result[r] = {}
        result[r][f["modulo"]] = {
            "crear": bool(f["crear"]), "leer": bool(f["leer"]),
            "editar": bool(f["editar"]), "eliminar": bool(f["eliminar"])
        }
    return result

def guardar_permisos_rol(rol, permisos_dict):
    """permisos_dict = {modulo: {crear,leer,editar,eliminar}}"""
    for modulo, acc in permisos_dict.items():
        execute("""
            INSERT INTO permisos_rol (rol, modulo, crear, leer, editar, eliminar)
            VALUES (%s, %s, %s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                crear=%s, leer=%s, editar=%s, eliminar=%s
        """, (rol, modulo,
              int(acc.get("crear",0)), int(acc.get("leer",0)),
              int(acc.get("editar",0)), int(acc.get("eliminar",0)),
              int(acc.get("crear",0)), int(acc.get("leer",0)),
              int(acc.get("editar",0)), int(acc.get("eliminar",0))))

def init_permisos_si_vacios():
    """Pobla permisos por defecto si la tabla está vacía o faltan módulos nuevos."""
    _init_tabla_permisos()
    count = query("SELECT COUNT(*) AS n FROM permisos_rol", one=True)
    if count and count["n"] == 0:
        defaults = _defaults_permisos()
        for rol, mods in defaults.items():
            for modulo, (c, r, e, d) in mods.items():
                execute("""
                    INSERT IGNORE INTO permisos_rol (rol,modulo,crear,leer,editar,eliminar)
                    VALUES (%s,%s,%s,%s,%s,%s)
                """, (rol, modulo, c, r, e, d))
    else:
        # Migración: insertar módulos nuevos que no existan aún
        defaults = _defaults_permisos()
        for rol, mods in defaults.items():
            for modulo, (c, r, e, d) in mods.items():
                execute("""
                    INSERT IGNORE INTO permisos_rol (rol,modulo,crear,leer,editar,eliminar)
                    VALUES (%s,%s,%s,%s,%s,%s)
                """, (rol, modulo, c, r, e, d))


# ══════════════════════════════════════════════════════════════════
#  MANTENIMIENTOS
# ══════════════════════════════════════════════════════════════════

INTERVALO_MANTENIMIENTO_HORAS = 250

def _init_tabla_mantenimientos():
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS mantenimientos (
            id              INT AUTO_INCREMENT PRIMARY KEY,
            codigo_eco      VARCHAR(30) NOT NULL,
            fecha           DATE NOT NULL,
            hora            TIME NOT NULL,
            horometro       DECIMAL(10,2) NOT NULL,
            descripcion     TEXT DEFAULT NULL,
            registrado_por  INT DEFAULT NULL,
            creado_en       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_eco (codigo_eco)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    # Migración: si la tabla ya existía con descripcion VARCHAR(255), ampliarla a TEXT
    try:
        execute_ddl("ALTER TABLE mantenimientos MODIFY COLUMN descripcion TEXT DEFAULT NULL")
    except Exception:
        pass

def get_ultimo_mantenimiento(eco):
    """Último mantenimiento registrado para un ECO (por horómetro más alto)."""
    return query("""
        SELECT * FROM mantenimientos
        WHERE codigo_eco=%s
        ORDER BY horometro DESC, fecha DESC, hora DESC
        LIMIT 1
    """, (eco,), one=True)

def get_mantenimientos_maquina(eco):
    return query("""
        SELECT m.*, u.nombre AS registrado_por_nombre
        FROM mantenimientos m
        LEFT JOIN usuarios u ON u.id = m.registrado_por
        WHERE m.codigo_eco=%s
        ORDER BY m.horometro DESC
    """, (eco,))

def crear_mantenimiento(eco, fecha, hora, horometro, descripcion, registrado_por):
    return execute("""
        INSERT INTO mantenimientos (codigo_eco, fecha, hora, horometro, descripcion, registrado_por)
        VALUES (%s,%s,%s,%s,%s,%s)
    """, (eco, fecha, hora, horometro, descripcion, registrado_por))

def get_ultimos_mantenimientos_todos():
    """Devuelve {codigo_eco: {horometro, fecha, hora}} con el último mantenimiento de cada equipo."""
    filas = query("""
        SELECT m1.codigo_eco, m1.horometro, m1.fecha, m1.hora
        FROM mantenimientos m1
        INNER JOIN (
            SELECT codigo_eco, MAX(horometro) AS maxh
            FROM mantenimientos GROUP BY codigo_eco
        ) m2 ON m2.codigo_eco = m1.codigo_eco AND m2.maxh = m1.horometro
    """)
    return {f["codigo_eco"]: f for f in filas}

def calcular_semaforo_mantenimiento(horometro_actual, horometro_ultimo_mant):
    """
    Devuelve dict con: horas_desde_ultimo, horas_restantes, pct, nivel, sin_dato
    Basado en intervalo fijo de 250 horas, dividido en 3 tercios (~83.3 h c/u):
      - ok        : 0    a 83.3 h desde el último mantenimiento   -> verde
      - atencion  : 83.3 a 166.6 h                                -> amarillo
      - proximo   : 166.6 a 250 h                                 -> naranja
      - vencido   : > 250 h                                       -> rojo
    """
    if horometro_actual is None:
        return {"sin_dato": True}
    horometro_actual = float(horometro_actual)
    if horometro_ultimo_mant is None:
        # Sin mantenimiento registrado: se asume desde 0
        horometro_ultimo_mant = 0.0
    else:
        horometro_ultimo_mant = float(horometro_ultimo_mant)

    horas_desde_ultimo = horometro_actual - horometro_ultimo_mant
    horas_restantes = INTERVALO_MANTENIMIENTO_HORAS - horas_desde_ultimo
    pct = max(0, min(100, (horas_desde_ultimo / INTERVALO_MANTENIMIENTO_HORAS) * 100))

    tercio = INTERVALO_MANTENIMIENTO_HORAS / 3  # 83.33...

    if horas_desde_ultimo > INTERVALO_MANTENIMIENTO_HORAS:
        nivel = "vencido"
    elif horas_desde_ultimo > tercio * 2:
        nivel = "proximo"
    elif horas_desde_ultimo > tercio:
        nivel = "atencion"
    else:
        nivel = "ok"

    return {
        "sin_dato": False,
        "horas_desde_ultimo": round(horas_desde_ultimo, 1),
        "horas_restantes": round(horas_restantes, 1),
        "pct": round(pct, 1),
        "nivel": nivel,
    }

# ══════════════════════════════════════════════════════════════════
#  ACARREO DE MATERIALES (Reportes 360 · pestaña Acarreo)
#  Bitácora de viajes por material + comparación Acarreado vs Pagado
# ══════════════════════════════════════════════════════════════════

MATERIALES_ACARREO = ["Arena", "Sello 3/8", "Grava 3/4", "Grava 1/2",
                       "Carpeta", "Fresado", "Otro"]

def _init_tabla_acarreo():
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS acarreo_viajes (
            id              INT AUTO_INCREMENT PRIMARY KEY,
            obra_id         INT DEFAULT NULL,
            semana          VARCHAR(20) NOT NULL,
            fecha           DATE NOT NULL,
            material        VARCHAR(50) NOT NULL,
            placa           VARCHAR(20) DEFAULT NULL,
            origen          VARCHAR(120) DEFAULT NULL,
            destino         VARCHAR(120) DEFAULT NULL,
            volumen         DECIMAL(10,2) NOT NULL DEFAULT 0,
            folio_esma      VARCHAR(30) DEFAULT NULL,
            registrado_por  INT DEFAULT NULL,
            creado_en       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_obra_semana (obra_id, semana),
            INDEX idx_material (material)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS acarreo_pagado (
            id              INT AUTO_INCREMENT PRIMARY KEY,
            obra_id         INT DEFAULT NULL,
            semana          VARCHAR(20) NOT NULL,
            material        VARCHAR(50) NOT NULL,
            m3_pagados      DECIMAL(10,2) NOT NULL DEFAULT 0,
            actualizado_por INT DEFAULT NULL,
            actualizado_en  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                            ON UPDATE CURRENT_TIMESTAMP,
            UNIQUE KEY uq_obra_semana_material (obra_id, semana, material)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

def insertar_viaje_acarreo(obra_id, semana, fecha, material, placa, origen,
                            destino, volumen, folio_esma, registrado_por):
    return execute("""
        INSERT INTO acarreo_viajes
          (obra_id, semana, fecha, material, placa, origen, destino,
           volumen, folio_esma, registrado_por)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (obra_id, semana, fecha, material, placa, origen, destino,
          volumen, folio_esma, registrado_por))

def get_viajes_acarreo(obra_id=None, semana=None, material=None, limit=200):
    sql = """SELECT v.*, o.nombre AS obra_nombre
             FROM acarreo_viajes v LEFT JOIN obras o ON o.id=v.obra_id
             WHERE 1=1"""
    params = []
    if obra_id:
        sql += " AND v.obra_id=%s"; params.append(obra_id)
    if semana:
        sql += " AND v.semana=%s"; params.append(semana)
    if material:
        sql += " AND v.material=%s"; params.append(material)
    sql += " ORDER BY v.fecha DESC, v.id DESC LIMIT %s"; params.append(limit)
    return query(sql, params)

def get_resumen_acarreo(obra_id=None, semana=None):
    """Totales de viajes y volumen acarreado, agrupado por material."""
    sql = """SELECT material, COUNT(*) AS viajes, COALESCE(SUM(volumen),0) AS m3_acarreados
             FROM acarreo_viajes WHERE 1=1"""
    params = []
    if obra_id:
        sql += " AND obra_id=%s"; params.append(obra_id)
    if semana:
        sql += " AND semana=%s"; params.append(semana)
    sql += " GROUP BY material ORDER BY m3_acarreados DESC"
    return query(sql, params)

def get_kpis_acarreo(obra_id=None, semana=None):
    sql = """SELECT COUNT(*) AS total_viajes,
                    COALESCE(SUM(volumen),0) AS total_m3,
                    COUNT(DISTINCT material) AS materiales,
                    COUNT(DISTINCT placa) AS camiones
             FROM acarreo_viajes WHERE 1=1"""
    params = []
    if obra_id:
        sql += " AND obra_id=%s"; params.append(obra_id)
    if semana:
        sql += " AND semana=%s"; params.append(semana)
    return query(sql, params, one=True)

def set_pagado_acarreo(obra_id, semana, material, m3_pagados, actualizado_por):
    execute("""
        INSERT INTO acarreo_pagado (obra_id, semana, material, m3_pagados, actualizado_por)
        VALUES (%s,%s,%s,%s,%s)
        ON DUPLICATE KEY UPDATE m3_pagados=VALUES(m3_pagados),
                                 actualizado_por=VALUES(actualizado_por)
    """, (obra_id, semana, material, m3_pagados, actualizado_por))

def get_pagado_acarreo(obra_id=None, semana=None):
    """Devuelve dict {material: m3_pagados} para la obra/semana dadas."""
    sql = "SELECT material, m3_pagados FROM acarreo_pagado WHERE 1=1"
    params = []
    if obra_id:
        sql += " AND obra_id=%s"; params.append(obra_id)
    if semana:
        sql += " AND semana=%s"; params.append(semana)
    rows = query(sql, params)
    return {r["material"]: float(r["m3_pagados"]) for r in rows}

def get_semanas_acarreo():
    """Lista de semanas ya capturadas (para el filtro), más reciente primero."""
    rows = query("SELECT DISTINCT semana FROM acarreo_viajes ORDER BY semana DESC")
    return [r["semana"] for r in rows]

# ══════════════════════════════════════════════════════════════════
#  PLANTA DE ASFALTO — CONTROL DE PRODUCCIÓN
#  Réplica funcional del Excel "Control de Producción — Planta de
#  Asfalto": kardex de insumos, avance físico, remisiones y alertas.
#  Todo se recalcula en cada consulta a partir de planta_config
#  (nunca se guardan valores fijos de rendimiento/umbral/semáforo).
# ══════════════════════════════════════════════════════════════════

PLANTA_CONFIG_DEFAULTS = {
    "densidad_asfalto": 0.94, "capacidad_camion_m3": 14.0,
    "umbral_asfalto_lt": 15000, "rend_ref_asfalto": 80.0, "rend_max_asfalto": 100.0,
    "umbral_alterno_lt": 10000,
    "umbral_emulsion_lt": 5000, "rend_ref_emulsion": 0.7, "rend_max_emulsion": 1.2,
    "factor_grava": 0.6, "factor_arena": 0.4,
    "umbral_grava_m3": 200, "umbral_arena_m3": 150,
    "tolerancia_remision_tn": 0.3, "tramo": "",
}

def _init_tabla_planta():
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS planta_config (
            id                   INT AUTO_INCREMENT PRIMARY KEY,
            id_obra              INT NOT NULL UNIQUE,
            densidad_asfalto     DECIMAL(6,3)  NOT NULL DEFAULT 0.94,
            capacidad_camion_m3  DECIMAL(6,2)  NOT NULL DEFAULT 14,
            umbral_asfalto_lt    INT           NOT NULL DEFAULT 15000,
            rend_ref_asfalto     DECIMAL(6,2)  NOT NULL DEFAULT 80,
            rend_max_asfalto     DECIMAL(6,2)  NOT NULL DEFAULT 100,
            umbral_alterno_lt    INT           NOT NULL DEFAULT 10000,
            umbral_emulsion_lt   INT           NOT NULL DEFAULT 5000,
            rend_ref_emulsion    DECIMAL(6,3)  NOT NULL DEFAULT 0.7,
            rend_max_emulsion    DECIMAL(6,3)  NOT NULL DEFAULT 1.2,
            factor_grava         DECIMAL(5,3)  NOT NULL DEFAULT 0.6,
            factor_arena         DECIMAL(5,3)  NOT NULL DEFAULT 0.4,
            umbral_grava_m3      INT           NOT NULL DEFAULT 200,
            umbral_arena_m3      INT           NOT NULL DEFAULT 150,
            tolerancia_remision_tn DECIMAL(5,2) NOT NULL DEFAULT 0.3,
            tramo                VARCHAR(150) DEFAULT NULL,
            actualizado_en       TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                                  ON UPDATE CURRENT_TIMESTAMP
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS planta_produccion (
            id           INT AUTO_INCREMENT PRIMARY KEY,
            id_obra      INT NOT NULL,
            fecha        DATE NOT NULL,
            material     VARCHAR(30) DEFAULT NULL,
            num_camiones INT DEFAULT NULL,
            vol_m3       DECIMAL(10,2) DEFAULT NULL,
            asf_ini      DECIMAL(10,2) DEFAULT NULL,
            asf_desc     DECIMAL(10,2) DEFAULT NULL,
            asf_final    DECIMAL(10,2) DEFAULT NULL,
            alt_ini      DECIMAL(10,2) DEFAULT NULL,
            alt_desc     DECIMAL(10,2) DEFAULT NULL,
            alt_final    DECIMAL(10,2) DEFAULT NULL,
            emu_ini      DECIMAL(10,2) DEFAULT NULL,
            emu_desc     DECIMAL(10,2) DEFAULT NULL,
            emu_final    DECIMAL(10,2) DEFAULT NULL,
            grava_ini    DECIMAL(10,2) DEFAULT NULL,
            grava_recib  DECIMAL(10,2) DEFAULT NULL,
            arena_ini    DECIMAL(10,2) DEFAULT NULL,
            arena_recib  DECIMAL(10,2) DEFAULT NULL,
            validado     TINYINT(1) NOT NULL DEFAULT 0,
            creado_por   INT DEFAULT NULL,
            creado_en    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_obra_fecha (id_obra, fecha)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS planta_avance_fisico (
            id         INT AUTO_INCREMENT PRIMARY KEY,
            id_obra    INT NOT NULL,
            fecha      DATE NOT NULL,
            carril     VARCHAR(30) DEFAULT NULL,
            inicio     DECIMAL(10,2) DEFAULT NULL,
            termino    DECIMAL(10,2) DEFAULT NULL,
            ancho      DECIMAL(6,2) DEFAULT NULL,
            espesor    DECIMAL(6,3) DEFAULT NULL,
            creado_por INT DEFAULT NULL,
            creado_en  TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_obra_fecha (id_obra, fecha)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)
    execute_ddl("""
        CREATE TABLE IF NOT EXISTS planta_remisiones (
            id                 INT AUTO_INCREMENT PRIMARY KEY,
            id_obra            INT NOT NULL,
            producto           ENUM('asfalto','emulsion') NOT NULL DEFAULT 'asfalto',
            proveedor          VARCHAR(80) DEFAULT NULL,
            fecha_llegada      DATE DEFAULT NULL,
            fecha_salida       DATE DEFAULT NULL,
            remision           VARCHAR(40) DEFAULT NULL,
            certificado        VARCHAR(40) DEFAULT NULL,
            placas_tracto      VARCHAR(20) DEFAULT NULL,
            placas_tanque      VARCHAR(20) DEFAULT NULL,
            peso_neto_envio    DECIMAL(8,2) DEFAULT NULL,
            peso_bruto_recibo  DECIMAL(8,2) DEFAULT NULL,
            tara_recibo        DECIMAL(8,2) DEFAULT NULL,
            creado_por         INT DEFAULT NULL,
            creado_en          TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
            INDEX idx_obra_producto (id_obra, producto)
        ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """)

# ── CONFIG (parámetros por obra, editables — todo lo demás recalcula) ──
def get_planta_config(id_obra):
    row = query("SELECT * FROM planta_config WHERE id_obra=%s", (id_obra,), one=True)
    if not row:
        execute("""INSERT INTO planta_config (id_obra) VALUES (%s)""", (id_obra,))
        row = query("SELECT * FROM planta_config WHERE id_obra=%s", (id_obra,), one=True)
    return row

def guardar_planta_config(id_obra, datos):
    get_planta_config(id_obra)  # asegura que exista la fila
    campos = list(PLANTA_CONFIG_DEFAULTS.keys())
    sets = ", ".join(f"{c}=%s" for c in campos)
    valores = [datos.get(c) for c in campos]
    execute(f"UPDATE planta_config SET {sets} WHERE id_obra=%s", valores + [id_obra])

# ── KARDEX: el "final" del registro anterior alimenta el "inicial" del nuevo ──
def _kardex_anterior(id_obra, fecha):
    return query("""
        SELECT asf_final, alt_final, emu_final, grava_ini, grava_recib,
               arena_ini, arena_recib, vol_m3
        FROM planta_produccion
        WHERE id_obra=%s AND fecha<=%s
        ORDER BY fecha DESC, id DESC LIMIT 1
    """, (id_obra, fecha), one=True)

def crear_planta_produccion(datos):
    cfg = get_planta_config(datos["id_obra"])
    prev = _kardex_anterior(datos["id_obra"], datos["fecha"])
    if prev:
        prev_grava_final = float(prev["grava_ini"] or 0) + float(prev["grava_recib"] or 0) \
                            - float(prev["vol_m3"] or 0) * float(cfg["factor_grava"])
        prev_arena_final = float(prev["arena_ini"] or 0) + float(prev["arena_recib"] or 0) \
                            - float(prev["vol_m3"] or 0) * float(cfg["factor_arena"])
    def _auto(val, campo_prev, default_prev=0.0):
        if val not in (None, ""):
            return val
        return float(prev[campo_prev]) if prev and prev.get(campo_prev) is not None else default_prev
    asf_ini   = _auto(datos.get("asf_ini"), "asf_final")
    alt_ini   = _auto(datos.get("alt_ini"), "alt_final")
    emu_ini   = _auto(datos.get("emu_ini"), "emu_final")
    grava_ini = datos.get("grava_ini") if datos.get("grava_ini") not in (None, "") \
                else (round(prev_grava_final, 2) if prev else 0.0)
    arena_ini = datos.get("arena_ini") if datos.get("arena_ini") not in (None, "") \
                else (round(prev_arena_final, 2) if prev else 0.0)
    return execute("""
        INSERT INTO planta_produccion
        (id_obra, fecha, material, num_camiones, vol_m3,
         asf_ini, asf_desc, asf_final, alt_ini, alt_desc, alt_final,
         emu_ini, emu_desc, emu_final, grava_ini, grava_recib, arena_ini, arena_recib,
         creado_por)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    """, (datos["id_obra"], datos["fecha"], datos.get("material"),
          datos.get("num_camiones"), datos.get("vol_m3"),
          asf_ini, datos.get("asf_desc"), datos.get("asf_final"),
          alt_ini, datos.get("alt_desc"), datos.get("alt_final"),
          emu_ini, datos.get("emu_desc"), datos.get("emu_final"),
          grava_ini, datos.get("grava_recib"), arena_ini, datos.get("arena_recib"),
          datos.get("creado_por")))

def validar_planta_produccion(pid):
    execute("UPDATE planta_produccion SET validado=1 WHERE id=%s", (pid,))

def _avance_del_dia(id_obra, fecha):
    return query("""
        SELECT COALESCE(SUM((termino-inicio)*ancho),0) AS area,
               COALESCE(SUM((termino-inicio)*ancho*espesor),0) AS vol_compacto
        FROM planta_avance_fisico WHERE id_obra=%s AND fecha=%s
    """, (id_obra, fecha), one=True)

def _calc_fila_produccion(f, cfg):
    """Añade a la fila los campos calculados (equivalentes a las fórmulas del Excel)."""
    def cons(ini, desc, fin):
        if fin is None or ini is None: return None
        return round(float(ini) + float(desc or 0) - float(fin), 2)
    f["asf_cons"] = cons(f["asf_ini"], f["asf_desc"], f["asf_final"])
    f["alt_cons"] = cons(f["alt_ini"], f["alt_desc"], f["alt_final"])
    f["emu_cons"] = cons(f["emu_ini"], f["emu_desc"], f["emu_final"])
    vol = float(f["vol_m3"] or 0)
    f["asf_kg"]  = round(f["asf_cons"] * float(cfg["densidad_asfalto"]), 1) if f["asf_cons"] is not None else None
    f["asf_rend"] = round(f["asf_cons"] / vol, 2) if f["asf_cons"] is not None and vol > 0 else None
    f["grava_cons"]  = round(vol * float(cfg["factor_grava"]), 2)
    f["arena_cons"]  = round(vol * float(cfg["factor_arena"]), 2)
    f["grava_final"] = round(float(f["grava_ini"] or 0) + float(f["grava_recib"] or 0) - f["grava_cons"], 2)
    f["arena_final"] = round(float(f["arena_ini"] or 0) + float(f["arena_recib"] or 0) - f["arena_cons"], 2)
    av = _avance_del_dia(f["id_obra"], f["fecha"])
    f["vol_avance_dia"]  = float(av["vol_compacto"] or 0)
    f["area_avance_dia"] = float(av["area"] or 0)
    f["abundamiento"] = round(vol / f["vol_avance_dia"], 3) if f["vol_avance_dia"] > 0 else None
    f["emu_rend"] = round(f["emu_cons"] / f["area_avance_dia"], 3) \
                    if f["emu_cons"] is not None and f["area_avance_dia"] > 0 else None
    return f

def get_planta_producciones(id_obra, fi=None, ff=None):
    cfg = get_planta_config(id_obra)
    sql = "SELECT * FROM planta_produccion WHERE id_obra=%s"
    p = [id_obra]
    if fi: sql += " AND fecha>=%s"; p.append(fi)
    if ff: sql += " AND fecha<=%s"; p.append(ff)
    sql += " ORDER BY fecha DESC, id DESC"
    return [_calc_fila_produccion(f, cfg) for f in query(sql, p)]

def get_planta_stock_actual(id_obra):
    """Últimos valores conocidos de cada insumo (equivalente a fila 6 'Resumen ejecutivo')."""
    cfg = get_planta_config(id_obra)
    ultimo = query("""SELECT * FROM planta_produccion WHERE id_obra=%s
                       ORDER BY fecha DESC, id DESC LIMIT 1""", (id_obra,), one=True)
    if not ultimo:
        return {"asf_final": 0, "alt_final": 0, "emu_final": 0, "grava_final": 0, "arena_final": 0,
                "asf_rend_prom": None, "dias_stock_asf": None, "fecha": None}
    ultimo = _calc_fila_produccion(ultimo, cfg)
    rend_prom = query("""SELECT AVG(asf_cons_por_m3) AS r FROM (
                            SELECT (asf_ini+COALESCE(asf_desc,0)-asf_final)/vol_m3 AS asf_cons_por_m3
                            FROM planta_produccion
                            WHERE id_obra=%s AND vol_m3>0 AND asf_final IS NOT NULL
                              AND fecha >= CURDATE()-INTERVAL 7 DAY) t""", (id_obra,), one=True)
    consumo_diario_prom = query("""SELECT AVG(asf_ini+COALESCE(asf_desc,0)-asf_final) AS c
                                    FROM planta_produccion
                                    WHERE id_obra=%s AND asf_final IS NOT NULL
                                      AND fecha >= CURDATE()-INTERVAL 7 DAY""", (id_obra,), one=True)
    cdiario = float(consumo_diario_prom["c"]) if consumo_diario_prom and consumo_diario_prom["c"] else 0
    return {
        "fecha": ultimo["fecha"], "asf_final": float(ultimo["asf_final"] or 0),
        "alt_final": float(ultimo["alt_final"] or 0), "emu_final": float(ultimo["emu_final"] or 0),
        "grava_final": ultimo["grava_final"], "arena_final": ultimo["arena_final"],
        "asf_rend_prom": round(float(rend_prom["r"]), 1) if rend_prom and rend_prom["r"] else None,
        "dias_stock_asf": round(float(ultimo["asf_final"] or 0) / cdiario, 1) if cdiario > 0 else None,
    }

# ── AVANCE FÍSICO ──
def crear_planta_avance(datos):
    return execute("""INSERT INTO planta_avance_fisico
        (id_obra, fecha, carril, inicio, termino, ancho, espesor, creado_por)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)""",
        (datos["id_obra"], datos["fecha"], datos.get("carril"), datos.get("inicio"),
         datos.get("termino"), datos.get("ancho"), datos.get("espesor"), datos.get("creado_por")))

def get_planta_avance(id_obra, fi=None, ff=None):
    sql = """SELECT *, (termino-inicio) AS distancia, (termino-inicio)*ancho AS area,
                    (termino-inicio)*ancho*espesor AS vol_compacto
             FROM planta_avance_fisico WHERE id_obra=%s"""
    p = [id_obra]
    if fi: sql += " AND fecha>=%s"; p.append(fi)
    if ff: sql += " AND fecha<=%s"; p.append(ff)
    sql += " ORDER BY fecha DESC, id DESC"
    filas = query(sql, p)
    acum = 0.0
    for f in reversed(filas):
        acum += float(f["vol_compacto"] or 0)
        f["acumulado"] = round(acum, 2)
    return filas

# ── REMISIONES (base real de pago de asfalto/emulsión) ──
def crear_planta_remision(datos):
    return execute("""INSERT INTO planta_remisiones
        (id_obra, producto, proveedor, fecha_llegada, fecha_salida, remision, certificado,
         placas_tracto, placas_tanque, peso_neto_envio, peso_bruto_recibo, tara_recibo, creado_por)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (datos["id_obra"], datos.get("producto","asfalto"), datos.get("proveedor"),
         datos.get("fecha_llegada"), datos.get("fecha_salida"), datos.get("remision"),
         datos.get("certificado"), datos.get("placas_tracto"), datos.get("placas_tanque"),
         datos.get("peso_neto_envio"), datos.get("peso_bruto_recibo"), datos.get("tara_recibo"),
         datos.get("creado_por")))

def get_planta_remisiones(id_obra, producto=None):
    cfg = get_planta_config(id_obra)
    tol = float(cfg["tolerancia_remision_tn"])
    sql = "SELECT * FROM planta_remisiones WHERE id_obra=%s"
    p = [id_obra]
    if producto: sql += " AND producto=%s"; p.append(producto)
    sql += " ORDER BY fecha_llegada DESC, id DESC"
    filas = query(sql, p)
    acum = 0.0
    out = []
    for f in reversed(filas):
        neto_recibo = round(float(f["peso_bruto_recibo"] or 0) - float(f["tara_recibo"] or 0), 2)
        diferencia = round(neto_recibo - float(f["peso_neto_envio"] or 0), 2)
        acum += neto_recibo
        f["peso_neto_recibo"] = neto_recibo
        f["diferencia"] = diferencia
        f["merma"] = abs(diferencia) > tol
        f["tn_acumuladas"] = round(acum, 2)
        out.insert(0, f)
    return out

# ── ALERTAS (equivalente a la hoja "Alertas Semana") ──
def get_planta_alertas(id_obra):
    cfg = get_planta_config(id_obra)
    stock = get_planta_stock_actual(id_obra)
    pendientes = query("""SELECT COUNT(*) AS n FROM planta_produccion
                           WHERE id_obra=%s AND validado=0""", (id_obra,), one=True)["n"]
    def nivel(valor, umbral, invertido=False):
        if valor is None: return "ok"
        if invertido:  # rendimiento: alerta si excede el máximo
            return "danger" if valor > umbral else "ok"
        if valor < umbral: return "danger"
        if valor < umbral * 1.3: return "warn"
        return "ok"
    alertas = []
    alertas.append({"indicador": "Asfalto restante", "valor": f"{stock['asf_final']:,.0f} lt"
                     + (f" — {stock['dias_stock_asf']} días de stock" if stock['dias_stock_asf'] else ""),
                     "accion": "Solicitar descarga si <5 días de stock",
                     "nivel": nivel(stock["asf_final"], float(cfg["umbral_asfalto_lt"]))})
    if stock["asf_rend_prom"]:
        rn = "danger" if stock["asf_rend_prom"] > float(cfg["rend_max_asfalto"]) \
             else ("warn" if stock["asf_rend_prom"] > float(cfg["rend_ref_asfalto"]) else "ok")
        alertas.append({"indicador": "Rendimiento asfalto (lts/m³)",
                         "valor": f"{stock['asf_rend_prom']} lts/m³ (ref: {cfg['rend_ref_asfalto']})",
                         "accion": "Revisar dosificación si excede la referencia", "nivel": rn})
    alertas.append({"indicador": "Combustible alterno restante", "valor": f"{stock['alt_final']:,.0f} lt",
                     "accion": "Solicitar suministro si bajo el umbral",
                     "nivel": nivel(stock["alt_final"], float(cfg["umbral_alterno_lt"]))})
    alertas.append({"indicador": "Emulsión restante", "valor": f"{stock['emu_final']:,.0f} lt",
                     "accion": "Revisar vs. programa de riego semanal",
                     "nivel": nivel(stock["emu_final"], float(cfg["umbral_emulsion_lt"]))})
    if stock["grava_final"] is not None:
        alertas.append({"indicador": "Grava restante", "valor": f"{stock['grava_final']:,.0f} m³",
                         "accion": "Solicitar acarreo de grava si bajo el umbral",
                         "nivel": nivel(stock["grava_final"], float(cfg["umbral_grava_m3"]))})
    if stock["arena_final"] is not None:
        alertas.append({"indicador": "Arena restante", "valor": f"{stock['arena_final']:,.0f} m³",
                         "accion": "Solicitar acarreo de arena si bajo el umbral",
                         "nivel": nivel(stock["arena_final"], float(cfg["umbral_arena_m3"]))})
    alertas.append({"indicador": "Registros sin validar", "valor": f"{pendientes} pendientes",
                     "accion": "Validar antes del viernes 12:00 pm",
                     "nivel": "warn" if pendientes > 0 else "ok"})
    remis_merma = query("""SELECT COUNT(*) AS n FROM planta_remisiones
                            WHERE id_obra=%s AND ABS(COALESCE(peso_bruto_recibo,0)-COALESCE(tara_recibo,0)
                                  -COALESCE(peso_neto_envio,0)) > %s""",
                         (id_obra, float(cfg["tolerancia_remision_tn"])), one=True)["n"]
    alertas.append({"indicador": "Remisiones con merma/exceso", "valor": f"{remis_merma} remisiones",
                     "accion": "Conciliar peso de envío vs. recibo antes de pagar",
                     "nivel": "danger" if remis_merma > 0 else "ok"})
    return alertas

def get_planta_alertas_todas(limite_por_obra=3):
    """Para el widget del dashboard global: alertas no-OK de todas las obras con planta activa."""
    obras_con_planta = query("""SELECT DISTINCT id_obra FROM planta_config""")
    out = []
    for row in obras_con_planta:
        oid = row["id_obra"]
        obra = get_obra(oid)
        if not obra: continue
        for a in get_planta_alertas(oid):
            if a["nivel"] != "ok":
                out.append({**a, "obra": obra["nombre"], "id_obra": oid})
    orden = {"danger": 0, "warn": 1}
    out.sort(key=lambda a: orden.get(a["nivel"], 2))
    return out
