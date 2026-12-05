"""
Envío de correos de convocatoria para PRO-12.
Usa Brevo Transactional Email API si BREVO_API_KEY está configurada,
con fallback al backend de correo de Django (consola/SMTP) en desarrollo.
"""

import json
import logging
import urllib.request

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def enviar_correo_convocatoria(
    *,
    destinatario_email: str,
    destinatario_nombre: str,
    operativo_titulo: str,
    operativo_comuna: str,
    operativo_sector: str,
    fecha_inicio_texto: str,
    distancia_km: float | None,
    url_detalle: str,
) -> tuple[bool, str]:
    """
    Envía el correo de convocatoria a un voluntario habilitado.
    Retorna (enviado_ok, canal_o_error).
    """
    if not destinatario_email:
        return False, "sin_correo"

    texto_distancia = f"{distancia_km} km aprox." if distancia_km is not None else "No calculada"
    asunto = f"[PRO-12] Convocatoria a Operativo: {operativo_titulo} ({operativo_comuna})"
    cuerpo = (
        f"Hola {destinatario_nombre},\n\n"
        f"Has sido convocado/a para participar en un operativo de Fundación Apoyo Comunitario (PRO-12):\n\n"
        f"- Operativo: {operativo_titulo}\n"
        f"- Comuna: {operativo_comuna}\n"
        f"- Sector / Dirección: {operativo_sector or 'Por confirmar'}\n"
        f"- Fecha y hora de inicio: {fecha_inicio_texto}\n"
        f"- Distancia estimada desde tu comuna: {texto_distancia}\n\n"
        f"Puedes revisar el detalle del operativo en el siguiente enlace:\n"
        f"{url_detalle}\n\n"
        f"Gracias por tu compromiso.\n"
        f"Equipo de Coordinación PRO-12"
    )

    brevo_key = getattr(settings, "BREVO_API_KEY", "").strip()
    if brevo_key and brevo_key != "tu_api_key_brevo":
        payload = {
            "sender": {
                "name": "PRO-12 Coordinación",
                "email": getattr(settings, "DEFAULT_FROM_EMAIL", "notificaciones@pro12.cl"),
            },
            "to": [{"email": destinatario_email, "name": destinatario_nombre}],
            "subject": asunto,
            "textContent": cuerpo,
        }
        req = urllib.request.Request(
            "https://api.brevo.com/v3/smtp/email",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "accept": "application/json",
                "content-type": "application/json",
                "api-key": brevo_key,
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=6) as resp:
                if 200 <= resp.status < 300:
                    return True, "brevo_api"
        except Exception as exc:
            logger.error("Error enviando convocatoria por Brevo a %s: %s", destinatario_email, exc)
            return False, f"error_brevo: {exc}"

    try:
        send_mail(
            subject=asunto,
            message=cuerpo,
            from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "no-reply@pro12.local"),
            recipient_list=[destinatario_email],
            fail_silently=False,
        )
        return True, "django_mail"
    except Exception as exc:
        logger.error("Error enviando correo Django a %s: %s", destinatario_email, exc)
        return False, f"error_mail: {exc}"