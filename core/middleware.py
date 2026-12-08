"""
Middleware de seguridad de sesión para PRO-12:
Cierra automáticamente la sesión tras 5 minutos de inactividad y redirige a la portada pública.
"""

import time

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.shortcuts import redirect

SESSION_LAST_ACTIVITY_KEY = "pro12_last_activity_ts"
DEFAULT_IDLE_TIMEOUT_SECONDS = 300


class InactividadSesionMiddleware:
    """Expira la sesión de usuarios autenticados si superan el tiempo máximo sin actividad."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            timeout_segundos = getattr(
                settings,
                "SESSION_IDLE_TIMEOUT_SECONDS",
                DEFAULT_IDLE_TIMEOUT_SECONDS,
            )
            ahora = time.time()
            ultima_actividad = request.session.get(SESSION_LAST_ACTIVITY_KEY)

            if ultima_actividad is not None and (ahora - float(ultima_actividad)) > timeout_segundos:
                logout(request)
                messages.warning(
                    request,
                    "Tu sesión se cerró automáticamente por 5 minutos de inactividad.",
                )
                return redirect("core:home")

            request.session[SESSION_LAST_ACTIVITY_KEY] = ahora

        return self.get_response(request)