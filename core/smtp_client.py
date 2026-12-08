"""
Cliente de envío transaccional de correos para PRO-12 (EB-02 / HU-09).
Prioriza la API REST de Brevo (BREVO_API_KEY) para entrega real con tracking y usa
Django EmailBackend (SMTP) como respaldo, aplicando reintentos exponenciales (2s, 8s, 30s).
"""

import json
import logging
import time
import urllib.error
import urllib.request
from typing import Iterable

from django.conf import settings
from django.core.mail import EmailMultiAlternatives

logger = logging.getLogger(__name__)

BACKOFF_SEGUNDOS: tuple[int, ...] = (2, 8, 30)
BREVO_API_URL = "https://api.brevo.com/v3/smtp/email"


def _enviar_via_brevo_api(
    *,
    api_key: str,
    remitente_email: str,
    remitente_nombre: str,
    destinatarios: list[str],
    asunto: str,
    cuerpo_texto: str,
    cuerpo_html: str | None = None,
) -> tuple[bool, str]:
    payload: dict = {
        "sender": {"name": remitente_nombre, "email": remitente_email},
        "to": [{"email": email} for email in destinatarios],
        "subject": asunto,
        "textContent": cuerpo_texto,
    }
    if cuerpo_html:
        payload["htmlContent"] = cuerpo_html

    req = urllib.request.Request(
        BREVO_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "accept": "application/json",
            "api-key": api_key,
            "content-type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            status_code = resp.getcode()
            if status_code in (200, 201, 202):
                return True, "brevo_api"
            return False, f"brevo_http_{status_code}"
    except urllib.error.HTTPError as exc:
        cuerpo_err = ""
        try:
            cuerpo_err = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        logger.warning("Brevo API HTTP %s: %s", exc.code, cuerpo_err)
        return False, f"brevo_http_{exc.code}"
    except Exception as exc:
        logger.warning("Error de red al invocar Brevo API: %s", exc)
        return False, "brevo_network_error"


def _enviar_via_django_email(
    *,
    remitente_email: str,
    remitente_nombre: str,
    destinatarios: list[str],
    asunto: str,
    cuerpo_texto: str,
    cuerpo_html: str | None = None,
) -> tuple[bool, str]:
    backend = getattr(settings, "EMAIL_BACKEND", "")
    from_header = f"{remitente_nombre} <{remitente_email}>" if remitente_nombre else remitente_email

    try:
        msg = EmailMultiAlternatives(
            subject=asunto,
            body=cuerpo_texto,
            from_email=from_header,
            to=destinatarios,
        )
        if cuerpo_html:
            msg.attach_alternative(cuerpo_html, "text/html")
        enviados = msg.send(fail_silently=False)
        if enviados > 0:
            canal = "django_console" if "console" in backend else "django_smtp"
            return True, canal
        return False, "django_zero_sent"
    except Exception as exc:
        logger.warning("Error enviando correo vía Django backend (%s): %s", backend, exc)
        return False, "django_smtp_error"


def enviar_correo_con_reintentos(
    *,
    destinatarios: Iterable[str],
    asunto: str,
    cuerpo_texto: str,
    cuerpo_html: str | None = None,
) -> tuple[bool, str]:
    """
    Envía un correo real a los destinatarios inscritos usando Brevo API (si BREVO_API_KEY está
    configurada) o el backend de correo de Django, con reintentos exponenciales (2s, 8s, 30s).
    Retorna (enviado_ok, detalle_canal).
    """
    correos_limpios = [
        (correo or "").strip()
        for correo in destinatarios
        if (correo or "").strip()
    ]
    if not correos_limpios:
        return False, "sin_correo_inscrito"

    api_key = (getattr(settings, "BREVO_API_KEY", "") or "").strip()
    remitente_email = (
        getattr(settings, "BREVO_SENDER_EMAIL", "")
        or getattr(settings, "DEFAULT_FROM_EMAIL", "")
        or "no-reply@pro12.local"
    ).strip()
    remitente_nombre = (
        getattr(settings, "BREVO_SENDER_NAME", "") or "PRO-12 · Fundación Apoyo Comunitario"
    ).strip()

    ultimo_motivo = "sin_intentos"
    total_intentos = len(BACKOFF_SEGUNDOS) + 1

    for intento in range(1, total_intentos + 1):
        if api_key:
            ok, canal = _enviar_via_brevo_api(
                api_key=api_key,
                remitente_email=remitente_email,
                remitente_nombre=remitente_nombre,
                destinatarios=correos_limpios,
                asunto=asunto,
                cuerpo_texto=cuerpo_texto,
                cuerpo_html=cuerpo_html,
            )
        else:
            ok, canal = _enviar_via_django_email(
                remitente_email=remitente_email,
                remitente_nombre=remitente_nombre,
                destinatarios=correos_limpios,
                asunto=asunto,
                cuerpo_texto=cuerpo_texto,
                cuerpo_html=cuerpo_html,
            )

        if ok:
            return True, f"{canal}:intento_{intento}"

        ultimo_motivo = f"{canal}:intento_{intento}"
        if intento <= len(BACKOFF_SEGUNDOS):
            espera = BACKOFF_SEGUNDOS[intento - 1]
            logger.info(
                "Reintentando envío a %s en %s s (intento %s/%s, motivo=%s)",
                ", ".join(correos_limpios),
                espera,
                intento,
                total_intentos,
                canal,
            )
            time.sleep(espera)

    logger.error(
        "Fallo definitivo tras reintentos para %s (%s)",
        ", ".join(correos_limpios),
        ultimo_motivo,
    )
    return False, ultimo_motivo