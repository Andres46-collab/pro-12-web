"""
Cliente de auditoría append-only con encadenamiento hash SHA-256 sobre MongoDB Atlas
para PRO-12. Usa MONGODB_URI, MONGODB_DB_NAME y MONGODB_COLLECTION ('audit_logs').
"""

import hashlib
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from django.conf import settings
from pymongo import MongoClient
from pymongo.errors import PyMongoError

logger = logging.getLogger(__name__)

_mongo_client: MongoClient | None = None
_mongo_deshabilitado: bool = False
ZONA_CHILE = ZoneInfo("America/Santiago")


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
    LIDER_ASIGNADO_ANTIGUEDAD = "LIDER_ASIGNADO_ANTIGUEDAD"
    ASISTENCIA_REGISTRADA = "ASISTENCIA_REGISTRADA"
    CIERRE_OPERATIVO = "CIERRE_OPERATIVO"


def _normalizar_uri_mongo(uri: str) -> str:
    """
    Normaliza una URI mongodb+srv:// o mongodb:// escapando usuario y contraseña
    con quote_plus si contienen caracteres especiales (como '.', '@', ':', etc.).
    """
    limpia = (uri or "").strip()
    if not limpia:
        return ""
    if "<usuario>" in limpia or "<password>" in limpia or "<cluster>" in limpia or "<db_password>" in limpia:
        return ""

    match = re.match(r"^(mongodb(?:\+srv)?://)([^/]+)(/.*)$", limpia)
    if not match:
        return limpia

    scheme, authority, rest = match.groups()
    if "@" not in authority:
        return limpia

    userinfo, hostpart = authority.rsplit("@", 1)
    if ":" not in userinfo:
        return limpia

    user, password = userinfo.split(":", 1)
    user_esc = quote_plus(user)
    pass_esc = quote_plus(password)
    return f"{scheme}{user_esc}:{pass_esc}@{hostpart}{rest}"


def obtener_coleccion_auditoria():
    """Retorna la colección 'audit_logs' en MongoDB Atlas o None si no está disponible."""
    global _mongo_client, _mongo_deshabilitado
    if _mongo_deshabilitado:
        return None

    uri_raw = getattr(settings, "MONGODB_URI", "")
    uri_normalizada = _normalizar_uri_mongo(uri_raw)
    if not uri_normalizada:
        return None

    try:
        if _mongo_client is None:
            _mongo_client = MongoClient(uri_normalizada, serverSelectionTimeoutMS=3000)
        db_name = getattr(settings, "MONGODB_DB_NAME", "pro12_auditoria")
        collection_name = getattr(settings, "MONGODB_COLLECTION", "audit_logs")
        return _mongo_client[db_name][collection_name]
    except Exception as exc:
        _mongo_deshabilitado = True
        logger.error("URI o conexión de MongoDB Atlas inválida; auditoría remota deshabilitada: %s", exc)
        return None


def _obtener_ip(request) -> str | None:
    if request is None:
        return None
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def _obtener_ultimo_hash(coleccion) -> str:
    ultimo = coleccion.find_one({}, sort=[("_id", -1)], projection={"hash_sha256": 1})
    if ultimo and isinstance(ultimo.get("hash_sha256"), str):
        return ultimo["hash_sha256"]
    return "GENESIS_PRO12"


def _calcular_hash_evento(payload: dict[str, Any], prev_hash: str) -> str:
    serializable = {
        "timestamp_utc": payload["timestamp_utc"].isoformat(),
        "accion": payload["accion"],
        "actor": payload["actor"],
        "recurso": payload["recurso"],
        "detalle": payload["detalle"],
        "ip_origen": payload["ip_origen"],
        "metadatos": payload["metadatos"],
        "prev_hash": prev_hash,
    }
    raw = json.dumps(serializable, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _convertir_a_hora_chile(valor: Any) -> Any:
    """Convierte un timestamp guardado en UTC a zona horaria America/Santiago para visualización."""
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
    Inserta un registro append-only con hash SHA-256 en MongoDB Atlas ('audit_logs').
    Nunca lanza excepciones hacia las vistas si falla la conexión o configuración.
    """
    try:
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
            documento_evento["prev_hash"] = "SIN_CONEXION_ATLAS"
            documento_evento["hash_sha256"] = _calcular_hash_evento(
                documento_evento, "SIN_CONEXION_ATLAS"
            )
            return documento_evento

        prev_hash = _obtener_ultimo_hash(coleccion)
        documento_evento["prev_hash"] = prev_hash
        documento_evento["hash_sha256"] = _calcular_hash_evento(documento_evento, prev_hash)
        resultado = coleccion.insert_one(documento_evento)
        documento_evento["_id"] = str(resultado.inserted_id)
        return documento_evento
    except PyMongoError as exc:
        logger.error("Error al escribir evento en MongoDB Atlas (%s): %s", accion, exc)
        return None
    except Exception as exc:
        logger.error("Error inesperado en auditoría (%s): %s", accion, exc)
        return None


def listar_eventos_auditoria(limite: int = 100, accion: str | None = None) -> list[dict[str, Any]]:
    """Consulta los últimos eventos registrados en MongoDB Atlas y convierte la hora a America/Santiago."""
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
            doc["timestamp_utc"] = _convertir_a_hora_chile(doc.get("timestamp_utc"))
            eventos.append(doc)
        return eventos
    except PyMongoError as exc:
        logger.error("Error al consultar eventos en MongoDB Atlas: %s", exc)
        return []
    except Exception as exc:
        logger.error("Error inesperado al listar auditoría: %s", exc)
        return []