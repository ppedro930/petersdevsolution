"""
app.py — Servidor Flask principal
GRUPO ESMA — Plataforma de Telemetría
Estructura tipo Procore: Inicio · Reportes 360 (Combustible) · Documentos ·
Equipos · Obras · Inspecciones · Incidentes · Registro diario · Mapa GPS.
"""
import os, hashlib
from datetime import datetime, date, timedelta
from flask import (Flask, render_template, jsonify, request,
                   redirect, url_for, session, flash, send_file, abort)
from flask_socketio import SocketIO
import database as db



app = Flask(__name__)
app.secret_key = "esma_telemetria_2026_secreto"
socketio = SocketIO(app, cors_allowed_origins="*")

UPLOAD_FOLDER = os.path.join(os.path.dirname(__file__), "uploads")
os.makedirs(UPLOAD_FOLDER, exist_ok=True)

ROLES_ORDEN = {"admin": 5, "supervisor": 4, "operador": 3, "reportes": 2, "cliente": 1}

app.jinja_env.filters['rol_label'] = lambda r: db.ROLES_LABELS.get(r, r)

def hash_pwd(pwd):
    return hashlib.sha256(pwd.encode()).hexdigest()

# ── Decoradores de acceso ─────────────────────────────────────────
def login_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated

def rol_minimo(rol):
    def decorator(f):
        from functools import wraps
        @wraps(f)
        def decorated(*args, **kwargs):
            user_rol = session.get("user_rol", "cliente")
            if ROLES_ORDEN.get(user_rol, 0) < ROLES_ORDEN.get(rol, 0):
                flash("No tienes permisos para esta acción.", "danger")
                return redirect(url_for("dashboard"))
            return f(*args, **kwargs)
        return decorated
    return decorator

def get_current_user():
    if "user_id" in session:
        return {"id": session["user_id"], "nombre": session["user_nombre"],
                "email": session["user_email"], "rol": session["user_rol"],
                "id_obra_asignada": session.get("user_obra_asignada")}
    return None

def tiene_permiso(modulo, accion="leer"):
    """Verifica si el usuario en sesión tiene permiso para la acción sobre el módulo.
    Admin siempre tiene permiso. Para otros roles, consulta permisos_rol."""
    rol = session.get("user_rol", "cliente")
    if rol == "admin":
        return True
    perms = db.get_permisos_rol(rol)
    return bool(perms.get(modulo, {}).get(accion))

def obra_permitida(oid):
    """True si el usuario en sesión puede administrar la obra `oid`.
    Admin: siempre. Superintendente de Obra / Administrador de Obra: solo
    la obra que tienen asignada. Otros roles: no (esta función es solo
    para acciones de administración de obra, no de solo lectura)."""
    rol = session.get("user_rol", "cliente")
    if rol == "admin":
        return True
    if rol in db.ROLES_RESTRINGIDOS_A_OBRA:
        asignada = session.get("user_obra_asignada")
        return asignada is not None and int(asignada) == int(oid)
    return False

def hoy_str():       return date.today().strftime("%Y-%m-%d")
def hace(dias):      return (date.today() - timedelta(days=dias)).strftime("%Y-%m-%d")

# ══════════════════════════════════════════════════════════════════
#  AUTH
# ══════════════════════════════════════════════════════════════════
@app.route("/login", methods=["GET","POST"])
def login():
    if "user_id" in session:
        return redirect(url_for("dashboard"))
    error = None
    if request.method == "POST":
        email = request.form.get("email","").strip()
        pwd   = request.form.get("password","")
        user  = db.get_usuario_by_email(email)
        if user and user["password"] == hash_pwd(pwd):
            session["user_id"]     = user["id"]
            session["user_nombre"] = user["nombre"]
            session["user_email"]  = user["email"]
            session["user_rol"]    = user["rol"]
            session["user_obra_asignada"] = user.get("id_obra_asignada")
            return redirect(url_for("dashboard"))
        error = "Correo o contraseña incorrectos"
    return render_template("login.html", error=error)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ══════════════════════════════════════════════════════════════════
#  INICIO / DASHBOARD
# ══════════════════════════════════════════════════════════════════
@app.route("/")
@login_required
def dashboard():
    kpis = db.get_kpis()
    user = get_current_user()
    incidentes = db.get_incidentes()[:6]
    try:
        alertas_planta = db.get_planta_alertas_todas()[:8]
    except Exception:
        alertas_planta = []
    return render_template("dashboard.html", kpis=kpis, user=user, incidentes=incidentes,
                           alertas_planta=alertas_planta)

# ══════════════════════════════════════════════════════════════════
#  REPORTES 360 · COMBUSTIBLE  (núcleo de auditoría)
# ══════════════════════════════════════════════════════════════════
@app.route("/combustible")
@login_required
def combustible():
    if not tiene_permiso("combustible", "leer"):
        flash("No tienes permisos para acceder a Reportes 360.", "danger")
        return redirect(url_for("dashboard"))
    fi  = request.args.get("fecha_ini", hace(30))
    ff  = request.args.get("fecha_fin", hoy_str())
    sem = request.args.get("semaforo", "")
    obr = request.args.get("obra", "")
    eco = request.args.get("eco", "")
    reportes = db.get_reportes_combustible(fi, ff, sem or None,
                                           int(obr) if obr else None, eco or None)
    kpis     = db.get_combustible_kpis(fi, ff)
    por_obra = db.get_combustible_por_obra(fi, ff)
    obras    = db.get_obras()
    user     = get_current_user()
    return render_template("combustible.html", reportes=reportes, kpis=kpis,
                           por_obra=por_obra, obras=obras, user=user,
                           fi=fi, ff=ff, sem=sem, obr=obr, eco=eco)

@app.route("/combustible/nuevo", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def combustible_nuevo():
    if not tiene_permiso("combustible", "crear"):
        flash("No tienes permisos para crear reportes de combustible.", "danger")
        return redirect(url_for("combustible"))
    user  = get_current_user()
    obras = db.get_obras()
    maquinas = db.get_maquinas()
    pre_eco = request.args.get("eco", "")
    pre_fecha = request.args.get("fecha", hoy_str())
    # Sugerir telemetría si existe para ese eco/fecha
    sugerido = {}
    if pre_eco and pre_fecha:
        sugerido = db.telemetria_consumo_dia(pre_eco, pre_fecha)
    if request.method == "POST":
        f = request.form
        eco = f["eco"].upper()
        fecha = f["fecha"]
        maq = db.get_maquina(eco)
        # Si no escriben telemetría, tomarla de utilizacion
        tel = f.get("litros_telemetria")
        if not tel:
            t = db.telemetria_consumo_dia(eco, fecha)
            tel = t.get("litros_consumidos") or 0
        from datetime import datetime as _dt
        semana = (_dt.strptime(fecha,"%Y-%m-%d").date() - date(2025,12,29)).days // 7 + 1
        db.crear_reporte_combustible({
            "eco": eco, "nombre_equipo": (maq or {}).get("nombre_equipo",""),
            "marca": (maq or {}).get("marca",""), "id_obra": (maq or {}).get("id_obra"),
            "fecha": fecha, "semana": semana, "operador": f.get("operador",""),
            "litros_cargados": float(f.get("litros_cargados") or 0),
            "litros_telemetria": float(tel or 0),
            "horas_maquina": float(f.get("horas_maquina") or 0) or None,
            "observaciones": f.get("observaciones",""), "registrado_por": session["user_id"]})
        flash(f"Reporte de combustible de {eco} registrado.", "success")
        return redirect(url_for("combustible"))
    return render_template("combustible_form.html", user=user, obras=obras,
                           maquinas=maquinas, pre_eco=pre_eco, pre_fecha=pre_fecha,
                           sugerido=sugerido)

@app.route("/combustible/<int:rid>/justificar", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def combustible_justificar(rid):
    just = 1 if request.form.get("justificado") == "1" else 0
    obs  = request.form.get("observaciones")
    db.marcar_reporte_justificado(rid, just, obs)
    flash("Reporte actualizado.", "success")
    return redirect(request.referrer or url_for("combustible"))

# ══════════════════════════════════════════════════════════════════
#  REPORTES 360 · ACARREO DE MATERIALES
# ══════════════════════════════════════════════════════════════════
@app.route("/acarreo")
@login_required
def acarreo():
    if not tiene_permiso("combustible", "leer"):
        flash("No tienes permisos para acceder a Reportes 360.", "danger")
        return redirect(url_for("dashboard"))
    obr = request.args.get("obra", "")
    sem = request.args.get("semana", "")
    obra_id = int(obr) if obr else None
    kpis     = db.get_kpis_acarreo(obra_id, sem or None)
    resumen  = db.get_resumen_acarreo(obra_id, sem or None)
    pagado   = db.get_pagado_acarreo(obra_id, sem or None)
    viajes   = db.get_viajes_acarreo(obra_id, sem or None, limit=100)
    obras    = db.get_obras()
    semanas  = db.get_semanas_acarreo()
    user     = get_current_user()
    return render_template("acarreo.html", kpis=kpis, resumen=resumen, pagado=pagado,
                           viajes=viajes, obras=obras, semanas=semanas,
                           materiales=db.MATERIALES_ACARREO, user=user,
                           obr=obr, sem=sem)

@app.route("/acarreo/nuevo", methods=["POST"])
@login_required
@rol_minimo("reportes")
def acarreo_nuevo():
    user = get_current_user()
    obra_id = request.form.get("obra_id") or None
    db.insertar_viaje_acarreo(
        obra_id=int(obra_id) if obra_id else None,
        semana=request.form.get("semana"),
        fecha=request.form.get("fecha") or hoy_str(),
        material=request.form.get("material"),
        placa=request.form.get("placa"),
        origen=request.form.get("origen"),
        destino=request.form.get("destino"),
        volumen=request.form.get("volumen") or 0,
        folio_esma=request.form.get("folio_esma"),
        registrado_por=user["id"] if user else None,
    )
    flash("Viaje de acarreo registrado.", "success")
    return redirect(url_for("acarreo", obra=obra_id or "", semana=request.form.get("semana") or ""))

@app.route("/acarreo/pagado", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def acarreo_pagado():
    user = get_current_user()
    obra_id = request.form.get("obra_id") or None
    db.set_pagado_acarreo(
        obra_id=int(obra_id) if obra_id else None,
        semana=request.form.get("semana"),
        material=request.form.get("material"),
        m3_pagados=request.form.get("m3_pagados") or 0,
        actualizado_por=user["id"] if user else None,
    )
    flash("Volumen pagado actualizado.", "success")
    return redirect(url_for("acarreo", obra=obra_id or "", semana=request.form.get("semana") or ""))

# ══════════════════════════════════════════════════════════════════
#  DOCUMENTOS
# ══════════════════════════════════════════════════════════════════
@app.route("/planta")
@login_required
def planta():
    user = get_current_user()
    # Verificar permiso de lectura del módulo planta
    user_perms = db.get_permisos_rol(user["rol"]) if user["rol"] != "admin" else {}
    if user["rol"] != "admin" and not user_perms.get("planta", {}).get("leer"):
        flash("No tienes permisos para acceder a Planta de Asfalto.", "danger")
        return redirect(url_for("dashboard"))
    obras = db.get_obras()
    # Roles restringidos a obra solo ven su obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
        obr = str(user["id_obra_asignada"])
    else:
        obr = request.args.get("obra") or (str(user["id_obra_asignada"]) if user.get("id_obra_asignada") else "")
        if not obr and obras:
            obr = str(obras[0]["id"])
    id_obra = int(obr) if obr else None
    # Validar que el usuario tenga acceso a la obra seleccionada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        if id_obra and int(id_obra) != int(user["id_obra_asignada"]):
            flash("Solo puedes acceder a la planta de tu obra asignada.", "danger")
            return redirect(url_for("planta"))
    cfg = db.get_planta_config(id_obra) if id_obra else None
    stock = db.get_planta_stock_actual(id_obra) if id_obra else None
    alertas = db.get_planta_alertas(id_obra) if id_obra else []
    producciones = db.get_planta_producciones(id_obra)[:15] if id_obra else []
    return render_template("planta.html", user=user, obras=obras, obr=obr, cfg=cfg,
                           stock=stock, alertas=alertas, producciones=producciones)

@app.route("/planta/config", methods=["GET","POST"])
@login_required
@rol_minimo("supervisor")
def planta_config():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
    obr = request.args.get("obra") or request.form.get("id_obra") or (str(user["id_obra_asignada"]) if user.get("id_obra_asignada") else (str(obras[0]["id"]) if obras else ""))
    id_obra = int(obr)
    # Validar acceso
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        if int(id_obra) != int(user["id_obra_asignada"]):
            flash("Solo puedes configurar la planta de tu obra asignada.", "danger")
            return redirect(url_for("planta"))
    if request.method == "POST":
        f = request.form
        datos = {c: (f.get(c) or None) for c in db.PLANTA_CONFIG_DEFAULTS.keys()}
        db.guardar_planta_config(id_obra, datos)
        flash("Parámetros de planta actualizados.", "success")
        return redirect(url_for("planta", obra=id_obra))
    cfg = db.get_planta_config(id_obra)
    return render_template("planta_config_form.html", user=user, obras=obras, obr=obr, cfg=cfg)

@app.route("/planta/produccion/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def planta_produccion_nueva():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
    obr = request.args.get("obra") or request.form.get("id_obra") or (str(user["id_obra_asignada"]) if user.get("id_obra_asignada") else (str(obras[0]["id"]) if obras else ""))
    id_obra = int(obr)
    # Validar acceso
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        if int(id_obra) != int(user["id_obra_asignada"]):
            flash("Solo puedes registrar producción en tu obra asignada.", "danger")
            return redirect(url_for("planta"))
    if request.method == "POST":
        f = request.form
        campos_num = ["num_camiones","vol_m3","asf_ini","asf_desc","asf_final","alt_ini","alt_desc",
                      "alt_final","emu_ini","emu_desc","emu_final","grava_ini","grava_recib",
                      "arena_ini","arena_recib"]
        datos = {"id_obra": id_obra, "fecha": f["fecha"], "material": f.get("material"),
                  "creado_por": session["user_id"]}
        for c in campos_num:
            v = f.get(c)
            datos[c] = float(v) if v not in (None,"") else None
        db.crear_planta_produccion(datos)
        flash("Registro de producción guardado.", "success")
        return redirect(url_for("planta", obra=id_obra))
    return render_template("planta_produccion_form.html", user=user, obras=obras, obr=obr,
                           hoy=hoy_str())

@app.route("/planta/produccion/<int:pid>/validar", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def planta_produccion_validar(pid):
    db.validar_planta_produccion(pid)
    flash("Registro validado.", "success")
    return redirect(request.referrer or url_for("planta"))

@app.route("/planta/avance/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def planta_avance_nueva():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
    obr = request.args.get("obra") or request.form.get("id_obra") or (str(user["id_obra_asignada"]) if user.get("id_obra_asignada") else (str(obras[0]["id"]) if obras else ""))
    id_obra = int(obr)
    # Validar acceso
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        if int(id_obra) != int(user["id_obra_asignada"]):
            flash("Solo puedes registrar avance en tu obra asignada.", "danger")
            return redirect(url_for("planta"))
    if request.method == "POST":
        f = request.form
        datos = {"id_obra": id_obra, "fecha": f["fecha"], "carril": f.get("carril"),
                  "inicio": float(f["inicio"]), "termino": float(f["termino"]),
                  "ancho": float(f["ancho"]), "espesor": float(f["espesor"]),
                  "creado_por": session["user_id"]}
        db.crear_planta_avance(datos)
        flash("Avance físico registrado.", "success")
        return redirect(url_for("planta_avance", obra=id_obra))
    return render_template("planta_avance_form.html", user=user, obras=obras, obr=obr, hoy=hoy_str())

@app.route("/planta/avance")
@login_required
def planta_avance():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
        obr = str(user["id_obra_asignada"])
    else:
        obr = request.args.get("obra") or (str(obras[0]["id"]) if obras else "")
    id_obra = int(obr) if obr else None
    avance = db.get_planta_avance(id_obra) if id_obra else []
    return render_template("planta_avance.html", user=user, obras=obras, obr=obr, avance=avance)

@app.route("/planta/remisiones")
@login_required
def planta_remisiones():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
        obr = str(user["id_obra_asignada"])
    else:
        obr = request.args.get("obra") or (str(obras[0]["id"]) if obras else "")
    prod = request.args.get("producto") or ""
    id_obra = int(obr) if obr else None
    remisiones = db.get_planta_remisiones(id_obra, prod or None) if id_obra else []
    return render_template("planta_remisiones.html", user=user, obras=obras, obr=obr,
                           prod=prod, remisiones=remisiones)

@app.route("/planta/remisiones/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def planta_remision_nueva():
    user = get_current_user()
    obras = db.get_obras()
    # Restringir a obra asignada
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        obras = [o for o in obras if o["id"] == int(user["id_obra_asignada"])]
    obr = request.args.get("obra") or request.form.get("id_obra") or (str(user["id_obra_asignada"]) if user.get("id_obra_asignada") else (str(obras[0]["id"]) if obras else ""))
    id_obra = int(obr)
    # Validar acceso
    if user["rol"] in db.ROLES_RESTRINGIDOS_A_OBRA and user.get("id_obra_asignada"):
        if int(id_obra) != int(user["id_obra_asignada"]):
            flash("Solo puedes registrar remisiones en tu obra asignada.", "danger")
            return redirect(url_for("planta"))
    if request.method == "POST":
        f = request.form
        datos = {"id_obra": id_obra, "producto": f.get("producto","asfalto"),
                  "proveedor": f.get("proveedor"), "fecha_llegada": f.get("fecha_llegada") or None,
                  "fecha_salida": f.get("fecha_salida") or None, "remision": f.get("remision"),
                  "certificado": f.get("certificado"), "placas_tracto": f.get("placas_tracto"),
                  "placas_tanque": f.get("placas_tanque"),
                  "peso_neto_envio": float(f["peso_neto_envio"]) if f.get("peso_neto_envio") else None,
                  "peso_bruto_recibo": float(f["peso_bruto_recibo"]) if f.get("peso_bruto_recibo") else None,
                  "tara_recibo": float(f["tara_recibo"]) if f.get("tara_recibo") else None,
                  "creado_por": session["user_id"]}
        db.crear_planta_remision(datos)
        flash("Remisión registrada.", "success")
        return redirect(url_for("planta_remisiones", obra=id_obra, producto=datos["producto"]))
    return render_template("planta_remision_form.html", user=user, obras=obras, obr=obr, hoy=hoy_str())

@app.route("/documentos")
@login_required
def documentos():
    if not tiene_permiso("documentos", "leer"):
        flash("No tienes permisos para acceder a Documentos.", "danger")
        return redirect(url_for("dashboard"))
    tipo       = request.args.get("tipo", "")
    search     = request.args.get("q", "")
    # Parámetros de navegación
    obra_id    = request.args.get("obra_id") or None
    carpeta_id = request.args.get("carpeta", "__none__")

    # Convertir obra_id a int
    oid_filter = int(obra_id) if obra_id else None

    # Convertir carpeta_id al filtro SQL
    if carpeta_id == "raiz":
        cid_filter = None          # documentos sin carpeta
    elif carpeta_id == "__none__":
        cid_filter = "__none__"    # todos
    else:
        try:    cid_filter = int(carpeta_id)
        except: cid_filter = "__none__"

    # Todas las carpetas (para construir el árbol completo en el panel)
    todas_carpetas = db.get_carpetas()
    obras          = db.get_obras()
    maquinas       = db.get_maquinas()
    user           = get_current_user()

    # Documentos filtrados
    lista = db.get_documentos(
        tipo=tipo or None,
        search=search or None,
        id_obra=oid_filter if (carpeta_id == "__none__" and oid_filter) else None,
        id_carpeta=cid_filter
    )

    return render_template("documentos.html",
                           documentos=lista, obras=obras,
                           maquinas=maquinas, todas_carpetas=todas_carpetas,
                           user=user, tipo=tipo, search=search,
                           carpeta_activa=carpeta_id, obra_activa=obra_id or "")

@app.route("/documentos/subir", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def subir_documento():
    archivo    = request.files.get("archivo")
    tipo       = request.form.get("tipo","otro")
    nombre     = request.form.get("nombre","")
    id_maquina = request.form.get("id_maquina") or None
    id_obra    = request.form.get("id_obra") or None
    id_carpeta = request.form.get("id_carpeta") or None
    if id_carpeta:
        try: id_carpeta = int(id_carpeta)
        except (ValueError, TypeError): id_carpeta = None
    if not archivo or archivo.filename == "":
        flash("Selecciona un archivo.", "danger")
        return redirect(request.referrer)
    fname= f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{archivo.filename}"
    archivo.save(os.path.join(UPLOAD_FOLDER, fname))
    db.crear_documento(tipo, nombre or archivo.filename, fname,
                       id_maquina, id_obra, session["user_id"], id_carpeta)
    flash("Documento subido correctamente.", "success")
    return redirect(request.referrer)

@app.route("/documentos/carpetas/nueva", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def nueva_carpeta():
    nombre   = request.form.get("nombre","").strip()
    padre_id = request.form.get("padre_id") or None
    id_obra  = request.form.get("id_obra") or None
    if padre_id:
        try: padre_id = int(padre_id)
        except (ValueError, TypeError): padre_id = None
    if id_obra:
        try: id_obra = int(id_obra)
        except (ValueError, TypeError): id_obra = None
    if not nombre:
        flash("Escribe un nombre para la carpeta.", "danger")
    else:
        db.crear_carpeta(nombre, padre_id, id_obra)
        flash(f"Carpeta '{nombre}' creada.", "success")
    return redirect(request.referrer or url_for("documentos"))

@app.route("/documentos/carpetas/<int:cid>/eliminar", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def eliminar_carpeta(cid):
    db.eliminar_carpeta(cid)
    flash("Carpeta eliminada.", "success")
    return redirect(url_for("documentos"))

@app.route("/documentos/<int:did>/descargar")
@login_required
def descargar_documento(did):
    doc = db.query("SELECT * FROM documentos WHERE id=%s", (did,), one=True)
    if not doc: abort(404)
    path = os.path.join(UPLOAD_FOLDER, doc["archivo"])
    if not os.path.exists(path): abort(404)
    
    # Extraemos la extensión del archivo real (ej. '.pdf', '.xlsx')
    _, extension = os.path.splitext(doc["archivo"])
    
    # Tomamos el nombre que le puso el usuario
    nombre_descarga = doc["nombre"]
    
    # Si el usuario no escribió la extensión en el nombre, se la agregamos automáticamente
    if not nombre_descarga.lower().endswith(extension.lower()):
        nombre_descarga += extension
        
    return send_file(path, as_attachment=True, download_name=nombre_descarga)

@app.route("/documentos/<int:did>/eliminar", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def eliminar_documento(did):
    doc = db.eliminar_documento(did)
    if doc:
        p = os.path.join(UPLOAD_FOLDER, doc["archivo"])
        if os.path.exists(p):
            try: os.remove(p)
            except OSError: pass
    flash("Documento eliminado.", "success")
    return redirect(request.referrer or url_for("documentos"))

# ══════════════════════════════════════════════════════════════════
#  MAQUINAS / EQUIPOS
# ══════════════════════════════════════════════════════════════════
@app.route("/maquinas")
@login_required
def maquinas():
    if not tiene_permiso("equipos", "leer"):
        flash("No tienes permisos para acceder a Equipos.", "danger")
        return redirect(url_for("dashboard"))
    search = request.args.get("q","")
    clasif = request.args.get("clasificacion","")
    lista  = db.get_maquinas(search or None, clasif or None)
    obras  = db.get_obras()
    clasifs= db.get_clasificaciones()
    user   = get_current_user()

    # Enriquecer cada máquina con su último mantenimiento y semáforo
    ult_mants = db.get_ultimos_mantenimientos_todos()
    for m in lista:
        um = ult_mants.get(m["eco"])
        m["ultimo_mant"] = um
        m["sem_mant"] = db.calcular_semaforo_mantenimiento(
            m.get("horas_totales_horometro"),
            um["horometro"] if um else None
        )

    return render_template("maquinas.html", maquinas=lista, obras=obras,
                           clasifs=clasifs, search=search, clasificacion=clasif, user=user)

@app.route("/ficha/<eco>")
def ficha_publica(eco):
    """Ficha técnica pública del equipo — sin login, pensada para acceso por QR."""
    maq = db.get_maquina(eco)
    if not maq: abort(404)
    ultimo_mant = db.get_ultimo_mantenimiento(eco)
    sem_mant = db.calcular_semaforo_mantenimiento(
        maq.get("horas_totales_horometro"),
        ultimo_mant["horometro"] if ultimo_mant else None
    )
    mantenimientos = db.get_mantenimientos_maquina(eco)
    user = get_current_user()
    return render_template("ficha_publica.html", maq=maq, ultimo_mant=ultimo_mant,
                           sem_mant=sem_mant, mantenimientos=mantenimientos, user=user)

@app.route("/maquinas/<eco>")
@login_required
def maquina_detalle(eco):
    maq   = db.get_maquina(eco)
    if not maq: abort(404)
    horas = _jsonable(db.get_horas_maquina(eco, 30))
    consu = _jsonable(db.get_consumo_maquina(eco, 30))
    reportes = db.get_reportes_maquina(eco, 30)
    docs  = db.get_documentos(id_maquina=maq["id"])
    mantenimientos = db.get_mantenimientos_maquina(eco)
    ultimo_mant = db.get_ultimo_mantenimiento(eco)
    sem_mant = db.calcular_semaforo_mantenimiento(
        maq.get("horas_totales_horometro"),
        ultimo_mant["horometro"] if ultimo_mant else None
    )
    user  = get_current_user()
    return render_template("maquina_detalle.html", maq=maq, horas=horas,
                           consumo=consu, reportes=reportes, documentos=docs,
                           mantenimientos=mantenimientos, ultimo_mant=ultimo_mant,
                           sem_mant=sem_mant, user=user)

@app.route("/maquinas/<eco>/mantenimiento/nuevo", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def mantenimiento_nuevo(eco):
    maq = db.get_maquina(eco)
    if not maq: abort(404)
    f = request.form
    user = get_current_user()
    db.crear_mantenimiento(
        eco,
        f.get("fecha") or hoy_str(),
        f.get("hora") or datetime.now().strftime("%H:%M"),
        f.get("horometro"),
        f.get("descripcion", ""),
        user["id"]
    )
    flash(f"Mantenimiento registrado para {eco}.", "success")
    return redirect(url_for("maquina_detalle", eco=eco))

@app.route("/maquinas/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("supervisor")
def maquina_nueva():
    obras = db.get_obras()
    user  = get_current_user()
    if request.method == "POST":
        f = request.form
        db.crear_maquina({
            "eco": f["eco"].upper(), "proveedor": f.get("proveedor",""),
            "nombre_equipo": f["nombre_equipo"], "marca": f.get("marca",""),
            "modelo": f.get("modelo",""), "serie": f.get("serie",""),
            "anio": f.get("anio") or None, "clasificacion": f.get("clasificacion",""),
            "cantidad": int(f.get("cantidad",1)), "id_obra": f.get("id_obra") or None,
            "ubicacion": f.get("ubicacion",""), "link_ubicacion": f.get("link_ubicacion",""),
        })
        flash(f"Máquina {f['eco'].upper()} creada correctamente.", "success")
        return redirect(url_for("maquinas"))
    return render_template("maquina_form.html", maq=None, obras=obras, user=user, accion="Nueva")

@app.route("/maquinas/<eco>/editar", methods=["GET","POST"])
@login_required
@rol_minimo("supervisor")
def maquina_editar(eco):
    maq  = db.get_maquina(eco)
    if not maq: abort(404)
    obras = db.get_obras()
    user  = get_current_user()
    if request.method == "POST":
        f = request.form
        db.actualizar_maquina({
            "eco": eco, "proveedor": f.get("proveedor",""),
            "nombre_equipo": f["nombre_equipo"], "marca": f.get("marca",""),
            "modelo": f.get("modelo",""), "serie": f.get("serie",""),
            "anio": f.get("anio") or None, "clasificacion": f.get("clasificacion",""),
            "cantidad": int(f.get("cantidad",1)), "id_obra": f.get("id_obra") or None,
            "ubicacion": f.get("ubicacion",""), "link_ubicacion": f.get("link_ubicacion",""),
        })
        flash("Máquina actualizada correctamente.", "success")
        return redirect(url_for("maquina_detalle", eco=eco))
    return render_template("maquina_form.html", maq=maq, obras=obras, user=user, accion="Editar")

# ══════════════════════════════════════════════════════════════════
#  MAPA
# ══════════════════════════════════════════════════════════════════
@app.route("/mapa")
@login_required
def mapa():
    if not tiene_permiso("mapa", "leer"):
        flash("No tienes permisos para acceder al Mapa GPS.", "danger")
        return redirect(url_for("dashboard"))
    user = get_current_user()
    return render_template("mapa.html", user=user)

# ══════════════════════════════════════════════════════════════════
#  OBRAS
# ══════════════════════════════════════════════════════════════════
@app.route("/obras")
@login_required
def obras():
    ver = request.args.get("ver", "vigentes")
    lista = db.get_obras(archivada=(1 if ver == "archivadas" else 0))
    user  = get_current_user()
    return render_template("obras.html", obras=lista, user=user, ver=ver)

@app.route("/obras/<int:oid>")
@login_required
def obra_detalle(oid):
    obra     = db.get_obra(oid)
    if not obra: abort(404)
    equipos  = db.get_equipos_obra(oid)
    docs          = db.get_documentos(id_obra=oid, id_carpeta="__all__")
    maquinas_disp = db.get_maquinas_para_asignar(oid)
    carpetas_obra = db.get_carpetas(id_obra=oid)
    user          = get_current_user()
    return render_template("obra_detalle.html", obra=obra, equipos=equipos,
                           documentos=docs, maquinas_disp=maquinas_disp,
                           carpetas_obra=carpetas_obra, user=user)

# --- NUEVAS RUTAS PARA ASIGNAR/LIBERAR MÁQUINAS ---
@app.route("/obras/<int:oid>/asignar_maquina", methods=["POST"])
@login_required
@rol_minimo("operador")
def obra_asignar_maquina(oid):
    if not obra_permitida(oid):
        flash("Solo puedes administrar la obra que tienes asignada.", "danger")
        return redirect(url_for("obra_detalle", oid=oid))
    eco = request.form.get("eco")
    if eco:
        db.actualizar_obra_maquina(eco, oid)
        flash(f"Máquina {eco} transferida a esta obra exitosamente.", "success")
    return redirect(url_for("obra_detalle", oid=oid))

@app.route("/obras/<int:oid>/liberar_maquina", methods=["POST"])
@login_required
@rol_minimo("operador")
def obra_liberar_maquina(oid):
    if not obra_permitida(oid):
        flash("Solo puedes administrar la obra que tienes asignada.", "danger")
        return redirect(url_for("obra_detalle", oid=oid))
    eco = request.form.get("eco")
    if eco:
        db.actualizar_obra_maquina(eco, None)
        flash(f"Máquina {eco} liberada de esta obra.", "success")
    return redirect(url_for("obra_detalle", oid=oid))



@app.route("/obras/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("admin")
def obra_nueva():
    # Superintendente de Obra y Administrador de Obra solo administran su obra
    # asignada; crear obras nuevas es exclusivo del Admin.
    user = get_current_user()
    if request.method == "POST":
        f = request.form
        db.crear_obra({
            "nombre": f["nombre"], "cliente": f.get("cliente",""),
            "ubicacion": f.get("ubicacion",""),
            "fecha_inicio": f.get("fecha_inicio") or None,
            "fecha_fin":    f.get("fecha_fin") or None,
            "estado":       f.get("estado","activa"),
        })
        flash("Obra creada correctamente.", "success")
        return redirect(url_for("obras"))
    return render_template("obra_form.html", obra=None, user=user, accion="Nueva")

@app.route("/obras/<int:oid>/editar", methods=["GET","POST"])
@login_required
@rol_minimo("operador")
def obra_editar(oid):
    obra = db.get_obra(oid)
    if not obra: abort(404)
    if not obra_permitida(oid):
        flash("Solo puedes administrar la obra que tienes asignada.", "danger")
        return redirect(url_for("obra_detalle", oid=oid))
    user = get_current_user()
    if request.method == "POST":
        f = request.form
        db.actualizar_obra({
            "id": oid, "nombre": f["nombre"], "cliente": f.get("cliente",""),
            "ubicacion": f.get("ubicacion",""),
            "fecha_inicio": f.get("fecha_inicio") or None,
            "fecha_fin":    f.get("fecha_fin") or None,
            "estado":       f.get("estado","activa"),
        })
        flash("Obra actualizada.", "success")
        return redirect(url_for("obra_detalle", oid=oid))
    return render_template("obra_form.html", obra=obra, user=user, accion="Editar")

@app.route("/obras/<int:oid>/archivar", methods=["POST"])
@login_required
@rol_minimo("operador")
def obra_archivar(oid):
    obra = db.get_obra(oid)
    if not obra: abort(404)
    if not obra_permitida(oid):
        flash("Solo puedes administrar la obra que tienes asignada.", "danger")
        return redirect(url_for("obra_detalle", oid=oid))
    db.archivar_obra(oid)
    flash(f"Obra «{obra['nombre']}» movida al archivo histórico.", "success")
    return redirect(request.referrer or url_for("obras"))

@app.route("/obras/<int:oid>/desarchivar", methods=["POST"])
@login_required
@rol_minimo("operador")
def obra_desarchivar(oid):
    obra = db.get_obra(oid)
    if not obra: abort(404)
    if not obra_permitida(oid):
        flash("Solo puedes administrar la obra que tienes asignada.", "danger")
        return redirect(url_for("obra_detalle", oid=oid))
    db.desarchivar_obra(oid)
    flash(f"Obra «{obra['nombre']}» regresó a obras vigentes.", "success")
    return redirect(request.referrer or url_for("obras"))

# ══════════════════════════════════════════════════════════════════
#  INSPECCIONES
# ══════════════════════════════════════════════════════════════════
@app.route("/inspecciones")
@login_required
def inspecciones():
    if not tiene_permiso("inspecciones", "leer"):
        flash("No tienes permisos para acceder a Inspecciones.", "danger")
        return redirect(url_for("dashboard"))
    fi  = request.args.get("fecha_ini", hace(30))
    ff  = request.args.get("fecha_fin", hoy_str())
    res = request.args.get("resultado", "")
    lista = db.get_inspecciones(fi, ff, res or None)
    user  = get_current_user()
    return render_template("inspecciones.html", inspecciones=lista, user=user,
                           fi=fi, ff=ff, res=res)

@app.route("/inspecciones/nueva", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def inspeccion_nueva():
    if not tiene_permiso("inspecciones", "crear"):
        flash("No tienes permisos para crear inspecciones.", "danger")
        return redirect(url_for("inspecciones"))
    user = get_current_user()
    obras = db.get_obras()
    maquinas = db.get_maquinas()
    if request.method == "POST":
        f = request.form
        folio = db.crear_inspeccion({
            "codigo_eco": f.get("codigo_eco","").upper() or None,
            "id_obra": f.get("id_obra") or None, "fecha": f["fecha"],
            "inspector": f.get("inspector",""), "tipo": f.get("tipo","rutinaria"),
            "resultado": f.get("resultado","conforme"), "severidad": f.get("severidad","bajo"),
            "hallazgos": f.get("hallazgos",""), "registrado_por": session["user_id"]})
        flash(f"Inspección {folio} registrada.", "success")
        return redirect(url_for("inspecciones"))
    return render_template("inspeccion_form.html", user=user, obras=obras,
                           maquinas=maquinas, hoy=hoy_str())

# ══════════════════════════════════════════════════════════════════
#  INCIDENTES
# ══════════════════════════════════════════════════════════════════
@app.route("/incidentes")
@login_required
def incidentes():
    if not tiene_permiso("incidentes", "leer"):
        flash("No tienes permisos para acceder a Incidentes.", "danger")
        return redirect(url_for("dashboard"))
    est = request.args.get("estado", "")
    sev = request.args.get("severidad", "")
    lista = db.get_incidentes(est or None, sev or None)
    user  = get_current_user()
    return render_template("incidentes.html", incidentes=lista, user=user, est=est, sev=sev)

@app.route("/incidentes/nuevo", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def incidente_nuevo():
    if not tiene_permiso("incidentes", "crear"):
        flash("No tienes permisos para crear incidentes.", "danger")
        return redirect(url_for("incidentes"))
    user = get_current_user()
    obras = db.get_obras()
    maquinas = db.get_maquinas()
    if request.method == "POST":
        f = request.form
        folio = db.crear_incidente({
            "codigo_eco": f.get("codigo_eco","").upper() or None,
            "id_obra": f.get("id_obra") or None, "fecha": f["fecha"],
            "tipo": f.get("tipo","operativo"), "descripcion": f.get("descripcion",""),
            "severidad": f.get("severidad","medio"), "estado": f.get("estado","abierto"),
            "responsable": f.get("responsable",""), "reportado_por": session["user_id"]})
        flash(f"Incidente {folio} registrado.", "success")
        return redirect(url_for("incidentes"))
    return render_template("incidente_form.html", user=user, obras=obras,
                           maquinas=maquinas, hoy=hoy_str())

@app.route("/incidentes/<int:iid>/estado", methods=["POST"])
@login_required
@rol_minimo("supervisor")
def incidente_estado(iid):
    db.actualizar_estado_incidente(iid, request.form.get("estado","abierto"))
    flash("Estado del incidente actualizado.", "success")
    return redirect(request.referrer or url_for("incidentes"))

# ══════════════════════════════════════════════════════════════════
#  REGISTRO DIARIO
# ══════════════════════════════════════════════════════════════════
@app.route("/registro")
@login_required
def registro():
    if not tiene_permiso("registro", "leer"):
        flash("No tienes permisos para acceder a Registro Diario.", "danger")
        return redirect(url_for("dashboard"))
    fi = request.args.get("fecha_ini", hace(14))
    ff = request.args.get("fecha_fin", hoy_str())
    lista = db.get_registros(fi, ff)
    user  = get_current_user()
    return render_template("registro.html", registros=lista, user=user, fi=fi, ff=ff)

@app.route("/registro/nuevo", methods=["GET","POST"])
@login_required
@rol_minimo("reportes")
def registro_nuevo():
    if not tiene_permiso("registro", "crear"):
        flash("No tienes permisos para crear registros diarios.", "danger")
        return redirect(url_for("registro"))
    user = get_current_user()
    obras = db.get_obras()
    if request.method == "POST":
        f = request.form
        db.crear_registro({
            "fecha": f["fecha"], "id_obra": f.get("id_obra") or None,
            "autor": f.get("autor",""), "clima": f.get("clima",""),
            "equipos_activos": f.get("equipos_activos") or None,
            "notas": f.get("notas",""), "registrado_por": session["user_id"]})
        flash("Registro diario guardado.", "success")
        return redirect(url_for("registro"))
    return render_template("registro_form.html", user=user, obras=obras, hoy=hoy_str())

# ══════════════════════════════════════════════════════════════════
#  USUARIOS (solo admin)
# ══════════════════════════════════════════════════════════════════
@app.route("/usuarios")
@login_required
@rol_minimo("admin")
def usuarios():
    lista = db.get_usuarios()
    user  = get_current_user()
    return render_template("usuarios.html", usuarios=lista, user=user)

@app.route("/usuarios/nuevo", methods=["GET","POST"])
@login_required
@rol_minimo("admin")
def usuario_nuevo():
    user = get_current_user()
    obras = db.get_obras()
    if request.method == "POST":
        f = request.form
        obra_asig = f.get("id_obra_asignada") or None
        db.crear_usuario(f["nombre"], f["email"], hash_pwd(f["password"]), f["rol"],
                         int(obra_asig) if obra_asig else None)
        flash("Usuario creado.", "success")
        return redirect(url_for("usuarios"))
    return render_template("usuario_form.html", u=None, user=user, accion="Nuevo",
                           obras=obras, roles_restringidos=db.ROLES_RESTRINGIDOS_A_OBRA)

@app.route("/usuarios/<int:uid>/editar", methods=["GET","POST"])
@login_required
@rol_minimo("admin")
def usuario_editar(uid):
    u    = db.get_usuario_by_id(uid)
    user = get_current_user()
    obras = db.get_obras()
    if request.method == "POST":
        f = request.form
        obra_asig = f.get("id_obra_asignada") or None
        db.actualizar_usuario(uid, f["nombre"], f["email"], f["rol"], int(f.get("activo",1)),
                              int(obra_asig) if obra_asig else None)
        if f.get("password"):
            db.cambiar_password(uid, hash_pwd(f["password"]))
        flash("Usuario actualizado.", "success")
        return redirect(url_for("usuarios"))
    return render_template("usuario_form.html", u=u, user=user, accion="Editar",
                           obras=obras, roles_restringidos=db.ROLES_RESTRINGIDOS_A_OBRA)

# ══════════════════════════════════════════════════════════════════
#  EXPORTAR EXCEL
# ══════════════════════════════════════════════════════════════════
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment


@app.route('/exportar')
@login_required
def exportar():
    if not tiene_permiso("exportar", "leer"):
        flash("No tienes permisos para exportar datos.", "danger")
        return redirect(url_for("dashboard"))
    user = get_current_user()
    # Traemos eco + nombre_equipo para mostrar etiqueta pero filtrar por ECO
    equipos = db.query("SELECT eco, serie FROM maquinas ORDER BY serie")
    obras   = db.get_obras()
    return render_template('exportar.html',
        hoy=hoy_str(),
        hace30=hace(30),
        equipos=equipos,
        obras=obras,
        user=user
    )

@app.route('/exportar/equipos_obra/<int:oid>')
@login_required
def equipos_por_obra(oid):
    """Devuelve JSON con los equipos asignados a una obra (para el selector dinámico)."""
    from flask import jsonify
    equipos = db.query(
        "SELECT eco, nombre_equipo, serie FROM maquinas WHERE id_obra=%s ORDER BY eco", (oid,))
    return jsonify(equipos)


# ══════════════════════════════════════════════════════════════════
#  EXPORTAR EXCEL
# ══════════════════════════════════════════════════════════════════


@app.route('/exportar/excel')
@login_required
def exportar_excel():
    tabla   = request.args.get('tabla')
    fi      = request.args.get('fecha_ini')
    ff      = request.args.get('fecha_fin')
    equipos = request.args.get('equipos', '')
    lista   = [e.strip() for e in equipos.split(',')] if equipos else []

    wb = Workbook()  # ← faltaba esto

    FONT_HEADER = Font(bold=True, color="FFFFFF")
    FILL_HEADER = PatternFill("solid", fgColor="1FBBA6")
    ALIGN_C     = Alignment(horizontal="center")
    SEM_FILL    = {
        "OK":               "3FB950",
        "Revisar":          "D29922",
        "Alerta":           "E8843A",
        "Fraude Probable":  "F85149"
    }

    def escribir_hoja(ws, encabezados, filas, col_semaforo=None):
        ws.append(encabezados)
        for cell in ws[1]:
            cell.font = FONT_HEADER
            cell.fill = FILL_HEADER
            cell.alignment = ALIGN_C
        for fila in filas:
            ws.append([str(v) if v is not None else "" for v in fila.values()])
            if col_semaforo and col_semaforo in fila:
                color = SEM_FILL.get(str(fila[col_semaforo]))
                if color:
                    idx = list(fila.keys()).index(col_semaforo) + 1
                    c = ws.cell(row=ws.max_row, column=idx)
                    c.fill = PatternFill("solid", fgColor=color)
                    c.font = Font(bold=True, color="FFFFFF")
        for col in ws.columns:
            mx = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(mx + 4, 42)

    if tabla == "estado":
        ws = wb.active
        ws.title = "Estado Equipos"
        escribir_hoja(ws,
            ["ID","ECO","Serie","Equipo","Marca","Modelo","Última actualización",
             "Latitud","Longitud","Horómetro (hrs)","Nivel combustible (%)","Capacidad (L)"],
            db.get_estado_export(fi, ff, lista))

    elif tabla == "horas":
        ws = wb.active
        ws.title = "Horas Diarias"
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Modelo","Fecha","Hrs trabajadas",
             "Hrs motor conectado","Hrs ralentí","Motor desconectado"],
            db.get_horas_export(fi, ff, lista))
        

    

    elif tabla == "utilizacion":
        ws = wb.active
        ws.title = "Utilización"
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Modelo","Fecha",
             "Lts/Hr","Lts consumidos","Hrs máquina","Hrs ralentí"],
            db.get_utilizacion_export(fi, ff, lista))

    elif tabla == "combustible":
        ws = wb.active
        ws.title = "Reportes 360 Combustible"
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Obra","Fecha","Operador",
             "Lts cargados","Lts telemetría","Lts faltantes","Desviación %",
             "Semáforo","Justificado","Observaciones"],
            db.get_combustible_export(fi, ff, lista),
            col_semaforo="semaforo")

    elif tabla == "completo":
        wb.remove(wb.active)
        ws = wb.create_sheet("Estado")
        escribir_hoja(ws,
            ["ID","ECO","Serie","Equipo","Marca","Modelo","Últ. act.",
             "Lat","Lon","Horómetro","Nivel","Capacidad"],
            db.get_estado_export(fi, ff, lista))
        
        ws = wb.create_sheet("Horas")
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Modelo","Fecha","Hrs trab",
             "Hrs motor","Hrs ralentí","Motor desc"],
            db.get_horas_export(fi, ff, lista))
        ws = wb.create_sheet("Utilización")
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Modelo","Fecha",
             "Lts/Hr","Lts cons","Hrs máq","Hrs ralentí"],
            db.get_utilizacion_export(fi, ff, lista))
        ws = wb.create_sheet("Combustible 360")
        escribir_hoja(ws,
            ["ECO","Equipo","Marca","Obra","Fecha","Operador",
             "Lts cargados","Lts telemetría","Lts faltantes",
             "Desv %","Semáforo","Justif.","Obs"],
            db.get_combustible_export(fi, ff, lista),
            col_semaforo="semaforo")

    else:
        flash("Tabla no válida.", "danger")
        return redirect(url_for("exportar"))

    nombre_archivo = f"ESMA_{tabla}_{fi}_{ff}.xlsx"
    ruta = os.path.join(UPLOAD_FOLDER, nombre_archivo)
    wb.save(ruta)
    return send_file(ruta, as_attachment=True, download_name=nombre_archivo)

# ══════════════════════════════════════════════════════════════════
#  API JSON
# ══════════════════════════════════════════════════════════════════
@app.route("/api/mapa")
@login_required
def api_mapa():
    filas = db.get_maquinas_mapa()
    salida = []
    for f in filas:
        lat, lon = f.get("latitud"), f.get("longitud")
        if lat is not None and lon is not None:
            f["latitud"]  = float(lat); f["longitud"] = float(lon)
            f["fuente_ubicacion"] = "gps"
        else:
            f["latitud"] = None; f["longitud"] = None
            f["fuente_ubicacion"] = "sin_ubicacion"
        if f.get("nivel_combustible") is not None:
            f["nivel_combustible"] = float(f["nivel_combustible"])
        if f.get("horas_totales_horometro") is not None:
            f["horas_totales_horometro"] = float(f["horas_totales_horometro"])
        f["fecha_ultima_actualizacion"] = str(f.get("fecha_ultima_actualizacion") or "")
        salida.append(f)
    return jsonify(salida)

@app.route("/api/kpis")
@login_required
def api_kpis():
    k = db.get_kpis()
    return jsonify({key:(float(v) if hasattr(v,"is_integer") or str(type(v))=="<class 'decimal.Decimal'>" else v) for key,v in k.items()})

@app.route("/api/estado")
@login_required
def api_estado():
    return jsonify(_jsonable(db.get_estado_equipos()))

@app.route("/api/consumo_semana")
@login_required
def api_consumo():
    return jsonify(_jsonable(db.get_consumo_semana()))

@app.route("/api/horas_semana")
@login_required
def api_horas():
    return jsonify(_jsonable(db.get_horas_semana()))

@app.route("/api/top_consumo")
@login_required
def api_top():
    return jsonify(_jsonable(db.get_top_consumo()))

@app.route("/api/resumen_combustible_obra")
@login_required
def api_resumen_combustible_obra():
    fi = request.args.get("fecha_ini", hace(30))
    ff = request.args.get("fecha_fin", hoy_str())
    return jsonify(_jsonable(db.get_resumen_combustible_obra(fi, ff)))

@app.route("/api/cargas_semanal")
@login_required
def api_cargas_semanal():
    semanas = request.args.get("semanas", 8, type=int)
    return jsonify(_jsonable(db.get_cargas_vs_reporte_semanal(semanas)))

@app.route("/api/combustible_tendencia")
@login_required
def api_comb_tend():
    fi = request.args.get("fecha_ini", hace(30))
    ff = request.args.get("fecha_fin", hoy_str())
    return jsonify(_jsonable(db.get_combustible_tendencia(fi, ff)))

def _jsonable(rows):
    import decimal, datetime as _dt
    out = []
    for r in rows:
        d = {}
        for k, v in r.items():
            if isinstance(v, decimal.Decimal): d[k] = float(v)
            elif isinstance(v, (_dt.date, _dt.datetime)): d[k] = str(v)
            else: d[k] = v
        out.append(d)
    return out

app.jinja_env.globals['logo_path'] = '/uploads/logo.png'

from flask import send_from_directory

@app.route('/uploads/<filename>')
def uploaded_file(filename):
    return send_from_directory(UPLOAD_FOLDER, filename)

@app.route("/api/telemetria", methods=["POST"])
def recibir_telemetria():
    data = request.get_json(silent=True)
    if not data: return jsonify({"error":"JSON inválido"}), 400
    eco = data.get("eco","").upper()
    if not eco: return jsonify({"error":"ECO requerido"}), 400
    base = {"eco":eco,"serie":data.get("serie",""),
        "nombre_equipo":data.get("nombre_equipo",""),"marca":data.get("marca",""),
        "modelo":data.get("modelo",""),"fecha":data.get("fecha"),
        "lat":data.get("latitud"),"lon":data.get("longitud"),
        "horometro":data.get("horas_totales_horometro"),
        "nivel_combustible":data.get("nivel_combustible"),
        "capacidad_litros":data.get("capacidad_litros")}
    db.insertar_estado(base)
    if data.get("horas_trabajadas") is not None:
        db.upsert_horas({"eco":eco,"serie":data.get("serie",""),
            "nombre_equipo":data.get("nombre_equipo",""),"marca":data.get("marca",""),
            "modelo":data.get("modelo",""),"fecha":data.get("fecha_dia"),
            "horas_trabajadas":data.get("horas_trabajadas"),
            "horas_motor_conectado":data.get("horas_motor_conectado"),
            "horas_ralenti":data.get("horas_ralenti"),
            "motor_desconectado":data.get("motor_desconectado")})
    if data.get("litros_consumidos") is not None:
        db.upsert_utilizacion({"eco":eco,"serie":data.get("serie",""),
            "nombre_equipo":data.get("nombre_equipo",""),"marca":data.get("marca",""),
            "modelo":data.get("modelo",""),"fecha":data.get("fecha_dia"),
            "litros_hora":data.get("litros_hora"),
            "litros_consumidos":data.get("litros_consumidos"),
            "horas_maquina":data.get("horas_maquina"),
            "horas_ralenti":data.get("horas_ralenti"),
            "ralenti_porcentaje":data.get("ralenti_porcentaje")})
    socketio.emit("actualizacion", {"eco":eco,
        "nivel_combustible":data.get("nivel_combustible"),
        "latitud":data.get("latitud"),"longitud":data.get("longitud"),
        "horometro":data.get("horas_totales_horometro")})
    return jsonify({"ok":True,"eco":eco})


# ══════════════════════════════════════════════════════════════════
#  PERMISOS CRUD POR ROL
# ══════════════════════════════════════════════════════════════════
@app.route("/permisos", methods=["GET", "POST"])
@login_required
@rol_minimo("admin")
def permisos():
    user = get_current_user()
    if request.method == "POST":
        f = request.form
        rol = f.get("rol")
        if rol and rol != "admin":  # admin siempre tiene todo, no se toca
            permisos_dict = {}
            for modulo, _ in db.MODULOS_PERMISOS:
                permisos_dict[modulo] = {
                    "crear":    1 if f.get(f"{modulo}_crear")    else 0,
                    "leer":     1 if f.get(f"{modulo}_leer")     else 0,
                    "editar":   1 if f.get(f"{modulo}_editar")   else 0,
                    "eliminar": 1 if f.get(f"{modulo}_eliminar") else 0,
                }
            db.guardar_permisos_rol(rol, permisos_dict)
            flash(f"Permisos del rol «{rol}» actualizados.", "success")
        else:
            flash("El rol admin siempre tiene acceso total.", "warning")
        return redirect(url_for("permisos") + f"?rol={rol}")

    rol_sel = request.args.get("rol", "supervisor")
    todos   = db.get_todos_permisos()
    perms_rol = todos.get(rol_sel, {})
    return render_template("permisos.html",
                           user=user,
                           rol_sel=rol_sel,
                           roles=db.ROLES_PERMISOS,
                           modulos=db.MODULOS_PERMISOS,
                           acciones=db.ACCIONES,
                           perms=perms_rol,
                           todos=todos)

# ══════════════════════════════════════════════════════════════════
@app.context_processor
def inject_globals():
    kpis_nav = {}
    user_perms = {}
    if "user_id" in session:
        try:
            kpis_nav = db.get_kpis()
        except Exception:
            kpis_nav = {}
        try:
            kpis_nav["alertas_planta"] = len([a for a in db.get_planta_alertas_todas()
                                               if a["nivel"] == "danger"])
        except Exception:
            kpis_nav["alertas_planta"] = 0
        try:
            rol = session.get("user_rol", "cliente")
            if rol == "admin":
                user_perms = {m: {"crear":True,"leer":True,"editar":True,"eliminar":True} for m,_ in db.MODULOS_PERMISOS}
            else:
                user_perms = db.get_permisos_rol(rol)
        except Exception:
            user_perms = {}
    def puede_editar_obra(obra_id):
        return obra_permitida(obra_id)

    def puede_crear_obra():
        return session.get("user_rol") == "admin"

    return {"ROLES_ORDEN": ROLES_ORDEN, "kpis_nav": kpis_nav, "user_perms": user_perms,
            "puede_editar_obra": puede_editar_obra, "puede_crear_obra": puede_crear_obra,
            "tiene_permiso": tiene_permiso}

# Inicializar tabla de permisos al arrancar
try:
    db.init_permisos_si_vacios()
except Exception as _e:
    print(f"[WARN] No se pudo inicializar permisos: {_e}")

# Inicializar tabla de mantenimientos al arrancar
try:
    db._init_tabla_mantenimientos()
except Exception as _e:
    print(f"[WARN] No se pudo inicializar mantenimientos: {_e}")

# Inicializar tablas de acarreo al arrancar
try:
    db._init_tabla_acarreo()
except Exception as _e:
    print(f"[WARN] No se pudo inicializar acarreo: {_e}")

# Migración: usuarios.id_obra_asignada y obras.archivada
try:
    db._init_columnas_obra_asignada()
except Exception as _e:
    print(f"[WARN] No se pudo migrar columnas de obra asignada/archivada: {_e}")

# Inicializar tablas de Planta de Asfalto al arrancar
try:
    db._init_tabla_planta()
except Exception as _e:
    print(f"[WARN] No se pudo inicializar planta de asfalto: {_e}")

if __name__ == "__main__":
    print("="*50)
    print("  GRUPO ESMA — Plataforma de Telemetría")
    print("  http://localhost:5000")
    print("="*50)
    socketio.run(app, host="0.0.0.0", port=5000, debug=True, allow_unsafe_werkzeug=True)