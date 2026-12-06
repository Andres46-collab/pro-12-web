"""
Vistas de autenticación, verificación MFA (TOTP), reconfiguración de QR y cierre de sesión para PRO-12.
"""

import base64
from io import BytesIO

import pyotp
import qrcode
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from core.audit import AccionAuditoria, registrar_evento
from core.crypto import cifrar_texto, descifrar_texto

User = get_user_model()

SESSION_PRE_MFA_USER_ID = "pre_mfa_user_id"
SESSION_SETUP_MFA_SECRET = "setup_mfa_secret"


def _requiere_mfa(user) -> bool:
    """Determina si el usuario debe pasar por verificación MFA por rol o por activación personal."""
    rol = getattr(user, "rol", None)
    mfa_por_rol = bool(getattr(rol, "mfa_obligatorio", False))
    return bool(getattr(user, "mfa_habilitado", False) or mfa_por_rol or user.is_superuser)


def _generar_qr_base64(otp_uri: str) -> str:
    """Genera un código QR en PNG codificado en Base64 para incrustar directo en el HTML."""
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(otp_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _redirigir_segun_rol(user):
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or "").upper()
    if codigo in {"ADMIN", "COORDINADOR"} or user.is_superuser:
        return redirect("missions:lista")
    return redirect("volunteers:lista")


@require_http_methods(["GET", "POST"])
def login_view(request):
    """Autenticación por username o RUT con redirección a configuración QR o verificación TOTP."""
    if request.user.is_authenticated:
        return _redirigir_segun_rol(request.user)

    error = None
    identificador = ""

    if request.method == "POST":
        identificador = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""

        user = authenticate(request, username=identificador, password=password)
        if user is None and identificador:
            candidato = User.objects.filter(rut__iexact=identificador).first()
            if candidato:
                user = authenticate(request, username=candidato.get_username(), password=password)

        if user is not None and user.is_active:
            if _requiere_mfa(user):
                request.session[SESSION_PRE_MFA_USER_ID] = user.pk
                if not getattr(user, "mfa_secreto_cifrado", ""):
                    return redirect("accounts:mfa_setup")
                return redirect("accounts:mfa_verify")

            login(request, user)
            registrar_evento(
                request=request,
                accion=AccionAuditoria.LOGIN_EXITOSO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Ingreso directo de {user.get_username()} sin MFA obligatorio.",
            )
            return _redirigir_segun_rol(user)

        error = "Credenciales inválidas o usuario inactivo."
        registrar_evento(
            request=request,
            accion=AccionAuditoria.LOGIN_FALLIDO,
            modelo_afectado="Usuario",
            objeto_id=identificador or "desconocido",
            detalle="Intento de inicio de sesión fallido.",
        )

    return render(
        request,
        "accounts/login.html",
        {"error": error, "username": identificador},
    )


@require_http_methods(["GET", "POST"])
def mfa_setup_view(request):
    """
    Permite a cualquier administrador o usuario vincular su celular escaneando el QR
    la primera vez que ingresa o tras restablecer su MFA, sin depender de la consola.
    """
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    if not user_id and request.user.is_authenticated:
        user_id = request.user.pk

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        return redirect("accounts:login")

    secret = request.session.get(SESSION_SETUP_MFA_SECRET)
    if not secret:
        secret = pyotp.random_base32()
        request.session[SESSION_SETUP_MFA_SECRET] = secret

    totp = pyotp.TOTP(secret)
    otp_uri = totp.provisioning_uri(
        name=user.email or user.get_username(),
        issuer_name="PRO-12 Comunidad",
    )
    qr_base64 = _generar_qr_base64(otp_uri)
    error = None

    if request.method == "POST":
        codigo = (request.POST.get("codigo") or "").strip().replace(" ", "")
        if totp.verify(codigo, valid_window=1):
            user.mfa_secreto_cifrado = cifrar_texto(secret)
            user.mfa_habilitado = True
            user.save(update_fields=["mfa_secreto_cifrado", "mfa_habilitado"])

            request.session.pop(SESSION_PRE_MFA_USER_ID, None)
            request.session.pop(SESSION_SETUP_MFA_SECRET, None)
            login(request, user)

            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Vinculación inicial MFA completada para {user.get_username()}.",
            )
            messages.success(request, "Autenticación en dos pasos (MFA) vinculada correctamente.")
            return _redirigir_segun_rol(user)

        error = "El código de 6 dígitos no coincide. Verifica la hora de tu celular e inténtalo de nuevo."

    return render(
        request,
        "accounts/mfa_setup.html",
        {
            "qr_base64": qr_base64,
            "secret": secret,
            "error": error,
        },
    )


@require_http_methods(["GET", "POST"])
def mfa_verify_view(request):
    """Valida el código de 6 dígitos generado por la app autenticadora del usuario."""
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    if not user_id:
        return redirect("accounts:login")

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        return redirect("accounts:login")

    if not getattr(user, "mfa_secreto_cifrado", ""):
        return redirect("accounts:mfa_setup")

    secret = descifrar_texto(user.mfa_secreto_cifrado)
    error = None

    if request.method == "POST":
        codigo = (request.POST.get("codigo") or "").strip().replace(" ", "")
        totp = pyotp.TOTP(secret)
        if totp.verify(codigo, valid_window=1):
            request.session.pop(SESSION_PRE_MFA_USER_ID, None)
            login(request, user)
            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Verificación MFA exitosa para {user.get_username()}.",
            )
            return _redirigir_segun_rol(user)

        error = "Código MFA inválido o expirado."

    return render(request, "accounts/mfa_verify.html", {"error": error})


@require_http_methods(["POST"])
def mfa_reset_view(request):
    """
    Limpia el secreto MFA del usuario en sesión previa para que pueda generar
    y escanear un código QR nuevo sin usar la consola.
    """
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    if not user_id:
        return redirect("accounts:login")

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        request.session.pop(SESSION_PRE_MFA_USER_ID, None)
        return redirect("accounts:login")

    user.mfa_secreto_cifrado = ""
    user.mfa_habilitado = False
    user.save(update_fields=["mfa_secreto_cifrado", "mfa_habilitado"])

    request.session.pop(SESSION_SETUP_MFA_SECRET, None)

    registrar_evento(
        request=request,
        accion=AccionAuditoria.MFA_VERIFICADO,
        modelo_afectado="Usuario",
        objeto_id=user.pk,
        detalle=f"Reconfiguración de QR solicitada desde /accounts/mfa/ por {user.get_username()}.",
    )

    messages.info(request, "MFA restablecido. Escanea el nuevo código QR para vincular tu dispositivo.")
    return redirect("accounts:mfa_setup")


@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    messages.info(request, "Has cerrado sesión correctamente.")
    return redirect("accounts:login")