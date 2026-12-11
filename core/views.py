"""
Vistas principales de PRO-12: portada pública dinámica y acceso a auditoría.
"""

from datetime import datetime, timezone
import os
from zoneinfo import ZoneInfo

import pymongo
from django.apps import apps
from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.shortcuts import render

ZONA_CHILE = ZoneInfo("America/Santiago")


def _obtener_modelo(app_label: str, candidatos_nombres: list[str]):
    """Busca de forma segura un modelo registrado en Django por posibles nombres."""
    for nombre in candidatos_nombres:
        try:
            modelo = apps.get_model(app_label, nombre)
            if modelo is not None:
                return modelo
        except LookupError:
            continue
    return None


def _contar_voluntarios_inscritos() -> int:
    """Obtiene el número exacto de voluntarios inscritos registrados en el sistema."""
    modelo_voluntario = _obtener_modelo(
        "volunteers",
        ["Voluntario", "Volunteer", "PerfilVoluntario", "FichaVoluntario"],
    )
    if modelo_voluntario is not None:
        campos = {f.name for f in modelo_voluntario._meta.fields}
        qs = modelo_voluntario.objects.all()
        if "activo" in campos:
            qs = qs.filter(activo=True)
        elif "estado" in campos:
            qs = qs.exclude(estado__iexact="INACTIVO")
        return qs.count()

    modelo_usuario = _obtener_modelo("accounts", ["Usuario", "User"])
    if modelo_usuario is not None:
        campos_u = {f.name for f in modelo_usuario._meta.fields}
        qs_u = modelo_usuario.objects.filter(is_active=True)
        if "rol" in campos_u:
            qs_u = qs_u.filter(rol__codigo__iexact="VOLUNTARIO")
        return qs_u.count()

    return 0


def _obtener_operativos_oficiales():
    """
    Obtiene las misiones/operativos oficialmente realizados o confirmados
    y su conteo exacto desde la base de datos.
    """
    modelo_mision = _obtener_modelo(
        "missions",
        ["Mision", "Mission", "Operativo", "SolicitudAyuda", "Solicitud"],
    )
    if modelo_mision is None:
        return 0, []

    campos = {f.name for f in modelo_mision._meta.fields}
    qs = modelo_mision.objects.all()

    filtro_realizado = Q()
    tiene_filtro = False

    if "estado" in campos:
        filtro_realizado |= Q(estado__in=[
            "COMPLETADA",
            "COMPLETADO",
            "REALIZADA",
            "REALIZADO",
            "FINALIZADA",
            "FINALIZADO",
            "CONFIRMADA",
            "CONFIRMADO",
            "CERRADA",
            "CERRADO",
        ])
        tiene_filtro = True

    for campo_bool in (
        "completada",
        "completado",
        "realizada",
        "realizado",
        "confirmada",
        "confirmado",
        "finalizada",
    ):
        if campo_bool in campos:
            filtro_realizado |= Q(**{campo_bool: True})
            tiene_filtro = True

    if tiene_filtro:
        realizadas_qs = qs.filter(filtro_realizado)
    else:
        realizadas_qs = qs.none()

    if "fecha_termino" in campos:
        realizadas_qs = realizadas_qs.order_by("-fecha_termino", "-pk")
    elif "fecha_creacion" in campos:
        realizadas_qs = realizadas_qs.order_by("-fecha_creacion", "-pk")
    elif "creado_en" in campos:
        realizadas_qs = realizadas_qs.order_by("-creado_en", "-pk")
    else:
        realizadas_qs = realizadas_qs.order_by("-pk")

    total_realizadas = realizadas_qs.count()
    operativos_tarjetas = []

    for obj in realizadas_qs[:6]:
        titulo = (
            getattr(obj, "titulo", None)
            or getattr(obj, "nombre", None)
            or getattr(obj, "asunto", None)
            or f"Operativo #{obj.pk}"
        )
        zona = (
            getattr(obj, "comuna", None)
            or getattr(obj, "ubicacion", None)
            or getattr(obj, "sector", None)
            or getattr(obj, "zona", None)
            or "Zona de cobertura PRO-12"
        )
        resumen = (
            getattr(obj, "descripcion", None)
            or getattr(obj, "detalle", None)
            or getattr(obj, "resumen", None)
            or "Operativo registrado y validado dentro de la plataforma PRO-12."
        )
        estado_raw = getattr(obj, "estado", None) or "Realizado"
        fecha_obj = (
            getattr(obj, "fecha_termino", None)
            or getattr(obj, "fecha_creacion", None)
            or getattr(obj, "creado_en", None)
            or getattr(obj, "fecha", None)
        )
        fecha_texto = fecha_obj.strftime("%d-%m-%Y") if hasattr(fecha_obj, "strftime") else "Registro oficial"

        operativos_tarjetas.append(
            {
                "titulo": str(titulo),
                "zona": str(zona),
                "fecha": fecha_texto,
                "resumen": str(resumen),
                "estado": str(estado_raw).replace("_", " ").title(),
            }
        )

    return total_realizadas, operativos_tarjetas


def _conectar_coleccion_auditoria():
    """Conecta a la colección de auditoría en MongoDB Atlas y devuelve (coleccion, conectado)."""
    uri = (getattr(settings, "MONGODB_URI", "") or os.getenv("MONGODB_URI", "")).strip()
    if not uri or any(
        marcador in uri
        for marcador in ("<usuario>", "<password>", "<cluster>", "<db_password>")
    ):
        return None, False

    db_name = (
        getattr(settings, "MONGODB_DB_NAME", "")
        or os.getenv("MONGODB_DB_NAME", "pro12_auditoria")
    ).strip() or "pro12_auditoria"
    col_name = (
        getattr(settings, "MONGODB_COLLECTION", "")
        or os.getenv("MONGODB_COLLECTION", "audit_logs")
    ).strip() or "audit_logs"

    try:
        client = pymongo.MongoClient(uri, serverSelectionTimeoutMS=5000)
        client.admin.command("ping")
        coleccion = client[db_name][col_name]
        return coleccion, True
    except Exception:
        return None, False


def _obtener_acciones_auditoria(coleccion) -> list[str]:
    """Obtiene las acciones disponibles desde AccionAuditoria o desde los registros de Atlas."""
    acciones_lista: list[str] = []
    try:
        from core.audit import AccionAuditoria  # type: ignore

        if hasattr(AccionAuditoria, "values"):
            acciones_lista = list(AccionAuditoria.values)
        elif hasattr(AccionAuditoria, "choices"):
            acciones_lista = [c[0] for c in AccionAuditoria.choices]
    except Exception:
        acciones_lista = []

    if not acciones_lista and coleccion is not None:
        try:
            valores = coleccion.distinct("accion")
            acciones_lista = sorted([str(v) for v in valores if v])
        except Exception:
            acciones_lista = []

    return acciones_lista


def _a_hora_chile(valor):
    """Convierte un datetime o ISO string en UTC a hora local de Chile (America/Santiago)."""
    if isinstance(valor, datetime):
        if valor.tzinfo is None:
            valor = valor.replace(tzinfo=timezone.utc)
        return valor.astimezone(ZONA_CHILE)
    if isinstance(valor, str) and valor.strip():
        try:
            dt = datetime.fromisoformat(valor.strip())
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(ZONA_CHILE)
        except ValueError:
            return valor
    return valor


def home_view(request):
    """Renderiza la portada pública con Misión, Visión y datos dinámicos del sistema."""
    mision_fundacion = (
        "Coordinar y movilizar voluntarios preparados y solicitudes de ayuda comunitaria "
        "ante emergencias y necesidades sociales, garantizando respuestas oportunas, "
        "seguras, transparentes y trazables."
    )
    vision_fundacion = (
        "Consolidar una red solidaria y operativa de referencia, ágil y confiable, "
        "donde cada comunidad afectada reciba apoyo efectivo y cada voluntario cuente "
        "con procesos claros, protegidos y auditables."
    )

    total_voluntarios = _contar_voluntarios_inscritos()
    total_realizadas, operativos_realizados = _obtener_operativos_oficiales()

    metricas_impacto = [
        {
            "valor": str(total_realizadas),
            "etiqueta": "Misiones y operativos realizados",
        },
        {
            "valor": str(total_voluntarios),
            "etiqueta": "Voluntarios inscritos",
        },
        {
            "valor": str(len(operativos_realizados)),
            "etiqueta": "Operativos recientes visibles",
        },
    ]

    return render(
        request,
        "core/home.html",
        {
            "mision_fundacion": mision_fundacion,
            "vision_fundacion": vision_fundacion,
            "total_voluntarios": total_voluntarios,
            "total_realizadas": total_realizadas,
            "metricas_impacto": metricas_impacto,
            "operativos_realizados": operativos_realizados,
        },
    )


@login_required
def auditoria_view(request):
    """Renderiza la bitácora de auditoría conectada a MongoDB Atlas con hora de Chile."""
    accion_filtro = (request.GET.get("accion") or "").strip()
    limite_raw = (request.GET.get("limite") or "").strip()

    try:
        limite = int(limite_raw) if limite_raw else 50
        limite = max(1, min(limite, 200))
    except ValueError:
        limite = 50

    eventos = []
    coleccion, atlas_conectado = _conectar_coleccion_auditoria()
    acciones = _obtener_acciones_auditoria(coleccion)

    if atlas_conectado and coleccion is not None:
        try:
            filtro_mongo = {"accion": accion_filtro} if accion_filtro else {}
            cursor = coleccion.find(filtro_mongo).sort("_id", -1).limit(limite)
            for doc in cursor:
                doc["timestamp_chile"] = _a_hora_chile(doc.get("timestamp_utc"))
                eventos.append(doc)
        except Exception:
            eventos = []

    return render(
        request,
        "core/auditoria_lista.html",
        {
            "eventos": eventos,
            "atlas_conectado": atlas_conectado,
            "acciones": acciones,
            "accion_filtro": accion_filtro,
            "limite": limite,
        },
    )