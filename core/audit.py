"""
Cliente de auditoría append-only sobre MongoDB Atlas para PRO-12.
Usa MONGODB_URI, MONGODB_DB_NAME y MONGODB_COLLECTION ('audit_logs') desde settings.
"""

import logging
from datetime import datetime, timezone
from typing import Any

from django.conf import settings
from pymongo import MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

_mongo_client: MongoClient | None = None


class AccionAuditoria:
    LOGIN_EXITOSO = "LOGIN_EXITOSO"
    LOGIN_FALLIDO = "LOGIN_FALLIDO"
    MFA_VERIFICADO = "MFA_VERIFICADO"
    SUBIDA_DOCUMENTO = "SUBIDA_DOCUMENTO"
    REVISION_DOCUMENTO = "REVISION_DOCUMENTO"
    DESCARGA_DOCUMENTO = "DESCARGA_DOCUMENTO"
    CREACION_OPERATIVO = "CREACION_OPERATIVO"
    ASIGNACION_OPERATIVO = "ASIGNACION_OPERATIVO"
    ASIGNACION_RECHAZADA_DOC = "ASIGNACION_RECHAZADA_DOC"
    ESTADO_ASIGNACION = "ESTADO_ASIGNACION"


def _uri_atlas_valida(uri: str) -> bool:
    """Verifica que la URI no sea vacía ni conserve placeholders sin reemplazar."""
    limpia = (uri or "").strip()
    if not limpia:
        return False
    if "<usuario>" in limpia or "<password>" in limpia or "<cluster>" in limpia:
        return False
    return True


def obtener_coleccion_auditoria():
    """Retorna la colección 'audit_logs' en MongoDB Atlas o None si aún no está configurada."""
    global _mongo_client
    uri = getattr(settings, "MONGODB_URI", "")
    if not _uri_atlas_valida(uri):
        return None

    if _mongo_client is None:
        _mongo_client = MongoClient(uri.strip(), serverSelectionTimeoutMS=3000)

    db_name = getattr(settings, "MONGODB_DB_NAME", "pro12_auditoria")
    collection_name = getattr(settings, "MONGODB_COLLECTION", "audit_logs")
    return _mongo_client[db_name][collection_name]


def _obtener_ip(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def registrar_evento(
    *,
    request=None,
    accion: str,
    modelo_afectado: str,
    objeto_id: str | int,
    detalle: str = "",
    metadatos: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Inserta un registro append-only en MongoDB Atlas ('audit_logs').
    Nunca almacena datos sensibles descifrados.
    """
    usuario = (
        request.user
        if (request is not None and getattr(request.user, "is_authenticated", False))
        else None
    )
    rol_obj = getattr(usuario, "rol", None) if usuario else None
    rol_codigo = (
        getattr(rol_obj, "codigo", None) or (rol_obj if isinstance(rol_obj, str) else None)
    )

    documento_evento: dict[str, Any] = {
        "timestamp_utc": datetime.now(timezone.utc),
        "accion": accion,
        "actor": {
            "user_id": usuario.pk if usuario else None,
            "username": usuario.get_username() if usuario else "sistema",
            "rol": rol_codigo,
        },
        "recurso": {
            "modelo": modelo_afectado,
            "objeto_id": str(objeto_id),
        },
        "detalle": detalle,
        "ip_origen": _obtener_ip(request),
        "metadatos": metadatos or {},
    }

    coleccion = obtener_coleccion_auditoria()
    if coleccion is None:
        logger.warning(
            "MongoDB Atlas no configurado con credenciales reales; evento omitido: %s",
            documento_evento["accion"],
        )
        return documento_evento

    try:
        resultado = coleccion.insert_one(documento_evento)
        documento_evento["_id"] = str(resultado.inserted_id)
        return documento_evento
    except PyMongoError as exc:
        logger.error("Error al escribir evento en MongoDB Atlas (%s): %s", accion, exc)
        return None


def listar_eventos_auditoria(limite: int = 100, accion: str | None = None) -> list[dict[str, Any]]:
    """Consulta los últimos eventos registrados en MongoDB Atlas ordenados por fecha descendente."""
    coleccion = obtener_coleccion_auditoria()
    if coleccion is None:
        return []

    filtro: dict[str, Any] = {}
    if accion:
        filtro["accion"] = accion

    try:
        cursor = coleccion.find(filtro).sort("timestamp_utc", -1).limit(max(1, min(limite, 500)))
        eventos = []
        for doc in cursor:
            doc["id_str"] = str(doc.pop("_id", ""))
            eventos.append(doc)
        return eventos
    except PyMongoError as exc:
        logger.error("Error al consultar eventos en MongoDB Atlas: %s", exc)
        return []