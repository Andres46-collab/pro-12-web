"""
Envío de correos transaccionales y de convocatoria para PRO-12 (HU-09 / CAL-03 / CAL-07 / EB-02).
Usa Brevo Transactional Email API si BREVO_API_KEY está configurada,
con reintentos exponenciales (2s, 8s, 30s) y fallback al backend de Django.
"""

import json
import logging
import time
import urllib.error
import urllib.request

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)

BACKOFF_SEGUNDOS: tuple[int, ...] = (2, 8, 30)


def enviar_correo_transaccional(
    *,
    destinatario_email: str,
    destinatario_nombre: str,
    asunto: str,
    cuerpo: str,
) -> tuple[bool, str]:
    """
    Envía un correo real mediante la API de Brevo si BREVO_API_KEY está configurada;
    en caso contrario usa send_mail de Django. Retorna (enviado_ok, canal_o_error).
    """
    correo = (destinatario_email or "").strip()
    if not correo:
        return False, "sin_correo"

    brevo_key = (getattr(settings, "BREVO_API_KEY", "") or "").strip()
    remitente_email = (getattr(settings, "DEFAULT_FROM_EMAIL", "") or "").strip()

    if brevo_key and brevo_key != "tu_api_key_brevo":
        payload = {
            "sender": {
                "name": "PRO-12 Coordinación",
                "email": remitente_email or "notificaciones@pro12.cl",
            },
            "to": [{"email": correo, "name": destinatario_nombre or correo}],
            "subject": asunto,
            "textContent": cuerpo,
        }

        ultimo_error = "error_brevo_desconocido"
        for intento in range(len(BACKOFF_SEGUNDOS) + 1):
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
                with urllib.request.urlopen(req, timeout=8) as resp:
                    if 200 <= resp.status < 300:
                        return True, f"brevo_api (intento {intento + 1})"
            except urllib.error.HTTPError as exc:
                detalle = exc.read().decode("utf-8", errors="replace")
                ultimo_error = f"error_brevo_http_{exc.code}: {detalle}"
                if exc.code in (400, 401, 403):
                    logger.error("Error de configuración Brevo para %s: %s", correo, ultimo_error)
                    return False, ultimo_error
            except Exception as exc:
                ultimo_error = f"error_brevo_red: {exc}"

            if intento < len(BACKOFF_SEGUNDOS):
                espera = BACKOFF_SEGUNDOS[intento]
                logger.warning("Reintentando envío Brevo a %s en %ss (%s)", correo, espera, ultimo_error)
                time.sleep(espera)

        logger.error("Fallo definitivo Brevo tras reintentos para %s: %s", correo, ultimo_error)
        return False, ultimo_error

    try:
        send_mail(
            subject=asunto,
            message=cuerpo,
            from_email=remitente_email or "no-reply@pro12.local",
            recipient_list=[correo],
            fail_silently=False,
        )
        backend = getattr(settings, "EMAIL_BACKEND", "")
        canal = "django_console_dev" if "console" in backend else "django_smtp"
        return True, canal
    except Exception as exc:
        logger.error("Error enviando correo Django a %s: %s", correo, exc)
        return False, f"error_mail: {exc}"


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
    texto_distancia = f"{distancia_km} km aprox." if distancia_km is not None else "Comuna de origen"
    asunto = f"[PRO-12] Convocatoria a Operativo: {operativo_titulo} ({operativo_comuna})"
    cuerpo = (
        f"Hola {destinatario_nombre},\n\n"
        f"Has sido convocado/a para participar en un operativo de Fundación Apoyo Comunitario (PRO-12):\n\n"
        f"- Operativo: {operativo_titulo}\n"
        f"- Comuna: {operativo_comuna}\n"
        f"- Dirección exacta: Se habilitará en pantalla una vez confirmes tu cupo (Ley 21.719)\n"
        f"- Fecha y hora de inicio: {fecha_inicio_texto}\n"
        f"- Distancia estimada: {texto_distancia}\n"
        f"- Plazo de respuesta: 2 horas desde esta notificación (asignación FIFO)\n\n"
        f"Ingresa a tu portal de voluntario para aceptar o rechazar dentro del plazo de 2 horas:\n"
        f"{url_detalle}\n\n"
        f"Gracias por tu compromiso.\n"
        f"Equipo de Coordinación PRO-12"
    )
    return enviar_correo_transaccional(
        destinatario_email=destinatario_email,
        destinatario_nombre=destinatario_nombre,
        asunto=asunto,
        cuerpo=cuerpo,
    )