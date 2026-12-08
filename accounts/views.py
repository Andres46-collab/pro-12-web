"""
Vistas de autenticación por RUT (voluntarios) y nombre genérico (administración/secretaría),
verificación MFA (TOTP + códigos de respaldo), bloqueo por fuerza bruta
y vinculación inicial mediante QR para PRO-12.
"""

import base64
import hashlib
import re
import secrets
import time
from io import BytesIO

import pyotp
import qrcode
from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import redirect, render
from django.views.decorators.http import require_http_methods

from core.audit import AccionAuditoria, registrar_evento
from core.crypto import cifrar_texto, descifrar_texto
from volunteers.models import Voluntario

User = get_user_model()

SESSION_PRE_MFA_USER_ID = "pre_mfa_user_id"
SESSION_SETUP_MFA_SECRET = "setup_mfa_secret"
SESSION_LOGIN_MODE = "login_access_mode"
SESSION_BACKUP_CODES_DISPLAY = "mfa_backup_codes_display"

MODO_VOLUNTARIO = "VOLUNTARIO"
MODO_GESTION = "GESTION"

MAX_INTENTOS_FALLIDOS = 5
VENTANA_BLOQUEO_SEGUNDOS = 15 * 60  # 15 minutos
TIEMPO_SESION_SEGUNDOS = 30 * 60    # 30 minutos


def _normalizar_rut_busqueda(valor: str) -> str:
    """Devuelve el RUT limpio en formato 12345678-9 (sin puntos y con guion antes del DV)."""
    limpio = re.sub(r"[^0-9kK]", "", (valor or "").strip()).upper()
    if len(limpio) < 2:
        return (valor or "").strip()
    return f"{limpio[:-1]}-{limpio[-1]}"


def _obtener_ip_cliente(request) -> str:
    x_forwarded = (request.META.get("HTTP_X_FORWARDED_FOR") or "").strip()
    if x_forwarded:
        return x_forwarded.split(",")[0].strip()
    return (request.META.get("REMOTE_ADDR") or "0.0.0.0").strip()


def _clave_cache_intentos(identificador_ingresado: str, ip: str) -> str:
    texto = (identificador_ingresado or "").strip()
    if any(ch.isdigit() for ch in texto):
        ident = _normalizar_rut_busqueda(texto).lower() or "vacio"
    else:
        ident = texto.lower() or "vacio"
    digest = hashlib.sha256(f"{ident}:{ip}".encode("utf-8")).hexdigest()[:24]
    return f"pro12_login_fail_{digest}"


def _obtener_estado_bloqueo(identificador_ingresado: str, ip: str) -> tuple[bool, int]:
    clave = _clave_cache_intentos(identificador_ingresado, ip)
    data = cache.get(clave) or {}
    bloqueado_hasta = int(data.get("bloqueado_hasta") or 0)
    ahora = int(time.time())
    if bloqueado_hasta > ahora:
        return True, bloqueado_hasta - ahora
    return False, 0


def _registrar_intento_fallido(identificador_ingresado: str, ip: str) -> tuple[int, bool, int]:
    clave = _clave_cache_intentos(identificador_ingresado, ip)
    ahora = int(time.time())
    data = cache.get(clave) or {"intentos": 0, "bloqueado_hasta": 0}
    if int(data.get("bloqueado_hasta") or 0) > ahora:
        return (
            int(data.get("intentos") or MAX_INTENTOS_FALLIDOS),
            True,
            int(data["bloqueado_hasta"]) - ahora,
        )

    intentos = int(data.get("intentos") or 0) + 1
    bloqueado = False
    restante = 0
    bloqueado_hasta = 0
    if intentos >= MAX_INTENTOS_FALLIDOS:
        bloqueado = True
        restante = VENTANA_BLOQUEO_SEGUNDOS
        bloqueado_hasta = ahora + VENTANA_BLOQUEO_SEGUNDOS

    cache.set(
        clave,
        {"intentos": intentos, "bloqueado_hasta": bloqueado_hasta},
        timeout=VENTANA_BLOQUEO_SEGUNDOS,
    )
    return intentos, bloqueado, restante


def _limpiar_intentos_fallidos(identificador_ingresado: str, ip: str) -> None:
    cache.delete(_clave_cache_intentos(identificador_ingresado, ip))


def _generar_codigos_respaldo(cantidad: int = 8) -> list[str]:
    return [f"{secrets.randbelow(10**8):08d}" for _ in range(cantidad)]


def _hash_codigo_respaldo(codigo: str) -> str:
    limpio = re.sub(r"[^0-9A-Za-z]", "", (codigo or "").strip()).upper()
    return hashlib.sha256(limpio.encode("utf-8")).hexdigest()


def _guardar_codigos_respaldo_en_usuario(user, codigos_planos: list[str]) -> None:
    hashes = [_hash_codigo_respaldo(c) for c in codigos_planos]
    for attr in ("mfa_codigos_respaldo", "mfa_backup_codes", "codigos_respaldo_mfa"):
        if hasattr(user, attr):
            setattr(user, attr, hashes)
            try:
                user.save(update_fields=[attr])
            except Exception:
                user.save()
            return


def _consumir_codigo_respaldo_si_valido(user, codigo_ingresado: str) -> bool:
    limpio = re.sub(r"[^0-9A-Za-z]", "", (codigo_ingresado or "").strip()).upper()
    if len(limpio) != 8:
        return False
    hash_ingresado = _hash_codigo_respaldo(limpio)
    for attr in ("mfa_codigos_respaldo", "mfa_backup_codes", "codigos_respaldo_mfa"):
        if hasattr(user, attr):
            actuales = getattr(user, attr) or []
            if isinstance(actuales, list) and hash_ingresado in actuales:
                restantes = [h for h in actuales if h != hash_ingresado]
                setattr(user, attr, restantes)
                try:
                    user.save(update_fields=[attr])
                except Exception:
                    user.save()
                return True
    return False


def _obtener_codigo_rol(user) -> str:
    rol = getattr(user, "rol", None)
    return (
        getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")
    ).strip().upper()


def _es_usuario_gestion(user) -> bool:
    codigo = _obtener_codigo_rol(user)
    return (
        codigo in {"ADMIN", "COORDINADOR", "SECRETARIA"}
        or bool(getattr(user, "is_superuser", False))
        or bool(getattr(user, "is_staff", False))
    )


def _es_usuario_voluntario(user) -> bool:
    if _es_usuario_gestion(user):
        return False
    codigo = _obtener_codigo_rol(user)
    tiene_ficha = Voluntario.objects.filter(usuario=user).exists()
    return codigo == "VOLUNTARIO" and tiene_ficha


def _validar_acceso_segun_modo(user, modo_acceso: str) -> tuple[bool, str | None]:
    """
    Valida estrictamente que el usuario tenga el rol y registro correspondiente al modo elegido.
    """
    modo = (modo_acceso or MODO_VOLUNTARIO).strip().upper()

    if modo == MODO_GESTION:
        if _es_usuario_gestion(user):
            return True, None
        return (
            False,
            "No se encontró registro de administración o secretaría para este perfil.",
        )

    codigo = _obtener_codigo_rol(user)
    if codigo != MODO_VOLUNTARIO:
        return (
            False,
            "No se encontró registro de voluntario para este RUT.",
        )
    if not Voluntario.objects.filter(usuario=user).exists():
        return (
            False,
            "No se encontró una ficha de voluntario asociada a este RUT.",
        )
    return True, None


def _requiere_mfa(user, modo_acceso: str = "") -> bool:
    """
    Determina si el usuario debe pasar por vinculación QR / verificación MFA TOTP.
    Es obligatorio para roles de gestión (ADMIN, COORDINADOR, SECRETARIA, superuser/staff)
    y si el rol o usuario lo tienen habilitado.
    """
    codigo = _obtener_codigo_rol(user)
    rol = getattr(user, "rol", None)
    mfa_por_rol = bool(getattr(rol, "mfa_obligatorio", False))
    es_gestion = (
        (modo_acceso or "").strip().upper() == MODO_GESTION
        or codigo in {"ADMIN", "COORDINADOR", "SECRETARIA"}
        or bool(getattr(user, "is_superuser", False))
        or bool(getattr(user, "is_staff", False))
    )
    return bool(
        es_gestion
        or mfa_por_rol
        or getattr(user, "mfa_habilitado", False)
    )


def _generar_qr_base64(otp_uri: str) -> str:
    """Genera un código QR en PNG codificado en Base64 para incrustar directo en el HTML."""
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(otp_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _buscar_usuario_gestion_por_nombre(nombre_ingresado: str):
    """
    Busca una cuenta de administración o secretaría por nombre genérico o username
    (sin exigir RUT).
    """
    texto = (nombre_ingresado or "").strip()
    if not texto:
        return None

    alias = {
        "administrador": ["administrador", "admin"],
        "secretaria": ["secretaria", "secretaría"],
        "secretaría": ["secretaria", "secretaría"],
    }
    variantes = alias.get(texto.lower(), [texto])

    filtro_nombre = Q()
    for v in variantes:
        filtro_nombre |= Q(username__iexact=v) | Q(first_name__iexact=v)

    filtro_gestion = (
        Q(is_staff=True)
        | Q(is_superuser=True)
        | Q(rol__codigo__in=["ADMIN", "COORDINADOR", "SECRETARIA"])
    )

    return User.objects.filter(filtro_gestion).filter(filtro_nombre).order_by("id").first()


def _buscar_usuario_por_rut(rut_ingresado: str):
    """
    Busca una cuenta por su RUT registrado (aceptando con o sin puntos) o por username igual al RUT.
    """
    texto = (rut_ingresado or "").strip()
    if not texto:
        return None

    rut_norm = _normalizar_rut_busqueda(texto)
    rut_sin_guion = rut_norm.replace("-", "")

    return (
        User.objects.filter(rut__iexact=rut_norm).first()
        or User.objects.filter(rut__iexact=texto).first()
        or User.objects.filter(rut__iexact=rut_sin_guion).first()
        or User.objects.filter(username__iexact=rut_norm).first()
        or User.objects.filter(username__iexact=texto).first()
    )


def _completar_ingreso(request, user, modo_acceso: str):
    permitido, motivo_error = _validar_acceso_segun_modo(user, modo_acceso)
    if not permitido:
        request.session.pop(SESSION_PRE_MFA_USER_ID, None)
        request.session.pop(SESSION_SETUP_MFA_SECRET, None)
        request.session.pop(SESSION_LOGIN_MODE, None)
        return None, motivo_error

    backend_a_usar = getattr(user, "backend", None)
    if not backend_a_usar:
        if modo_acceso == MODO_GESTION:
            backend_a_usar = "accounts.backends.GestionNombreBackend"
        else:
            backend_a_usar = settings.AUTHENTICATION_BACKENDS[-1]

    login(request, user, backend=backend_a_usar)
    request.session.set_expiry(TIEMPO_SESION_SEGUNDOS)
    request.session.pop(SESSION_PRE_MFA_USER_ID, None)
    request.session.pop(SESSION_SETUP_MFA_SECRET, None)
    request.session.pop(SESSION_LOGIN_MODE, None)
    request.session.pop(SESSION_BACKUP_CODES_DISPLAY, None)

    # Descarta mensajes pendientes previos (por ejemplo, al cerrar sesión) para un ingreso limpio
    list(messages.get_messages(request))

    identificador_log = (
        (user.first_name or user.get_username())
        if modo_acceso == MODO_GESTION
        else (user.rut or user.get_username())
    )
    registrar_evento(
        request=request,
        accion=AccionAuditoria.LOGIN_EXITOSO,
        modelo_afectado="Usuario",
        objeto_id=user.pk,
        detalle=f"Ingreso ({identificador_log}) en modo {modo_acceso}.",
    )

    if modo_acceso == MODO_GESTION:
        return redirect("missions:lista"), None
    return redirect("volunteers:mi_portal"), None


@require_http_methods(["GET", "POST"])
def login_view(request):
    """
    Autenticación por RUT para voluntarios y por nombre genérico para administración/secretaría,
    con control de intentos fallidos, MFA TOTP en gestión y sesión de 30 min.
    """
    error = None
    identificador_ingresado = ""
    modo_acceso = (
        request.POST.get("modo_acceso")
        or request.GET.get("modo")
        or MODO_VOLUNTARIO
    ).strip().upper()
    if modo_acceso not in {MODO_VOLUNTARIO, MODO_GESTION}:
        modo_acceso = MODO_VOLUNTARIO

    if request.user.is_authenticated:
        if _es_usuario_gestion(request.user):
            return redirect("missions:lista")
        if _es_usuario_voluntario(request.user):
            return redirect("volunteers:mi_portal")
        logout(request)
        error = "No se encontró un registro válido de voluntario o perfil de gestión."

    if request.method == "POST":
        identificador_ingresado = (request.POST.get("username") or "").strip()
        password = request.POST.get("password") or ""
        ip_cliente = _obtener_ip_cliente(request)

        bloqueado, segundos_restantes = _obtener_estado_bloqueo(
            identificador_ingresado, ip_cliente
        )
        if bloqueado:
            minutos = max(1, (segundos_restantes + 59) // 60)
            error = f"Has alcanzado el límite de {MAX_INTENTOS_FALLIDOS} intentos fallidos. Intenta nuevamente en {minutos} min."
            registrar_evento(
                request=request,
                accion=AccionAuditoria.LOGIN_FALLIDO,
                modelo_afectado="Usuario",
                objeto_id=identificador_ingresado or "desconocido",
                detalle=f"Intento bloqueado por fuerza bruta ({segundos_restantes}s restantes).",
            )
        else:
            user = None
            if modo_acceso == MODO_GESTION:
                candidato = _buscar_usuario_gestion_por_nombre(identificador_ingresado)
                if candidato is not None:
                    user = authenticate(
                        request,
                        username=candidato.get_username(),
                        password=password,
                    )
                    if user is None:
                        user = authenticate(
                            request,
                            username=identificador_ingresado,
                            password=password,
                        )
            else:
                candidato = _buscar_usuario_por_rut(identificador_ingresado)
                if candidato is not None:
                    user = authenticate(
                        request,
                        username=candidato.get_username(),
                        password=password,
                    )

            if user is not None and user.is_active:
                permitido, motivo_error = _validar_acceso_segun_modo(user, modo_acceso)
                if not permitido:
                    error = motivo_error
                    registrar_evento(
                        request=request,
                        accion=AccionAuditoria.LOGIN_FALLIDO,
                        modelo_afectado="Usuario",
                        objeto_id=user.pk,
                        detalle=f"Intento de acceso denegado en modo {modo_acceso}: {motivo_error}",
                    )
                else:
                    _limpiar_intentos_fallidos(identificador_ingresado, ip_cliente)
                    if _requiere_mfa(user, modo_acceso):
                        request.session[SESSION_PRE_MFA_USER_ID] = user.pk
                        request.session[SESSION_LOGIN_MODE] = modo_acceso
                        if not getattr(user, "mfa_secreto_cifrado", ""):
                            return redirect("accounts:mfa_setup")
                        return redirect("accounts:mfa_verify")

                    respuesta, motivo = _completar_ingreso(request, user, modo_acceso)
                    if respuesta is not None:
                        return respuesta
                    error = motivo
            else:
                intentos, ahora_bloqueado, seg_rest = _registrar_intento_fallido(
                    identificador_ingresado, ip_cliente
                )
                if ahora_bloqueado:
                    minutos = max(1, (seg_rest + 59) // 60)
                    error = f"Has alcanzado el límite de {MAX_INTENTOS_FALLIDOS} intentos fallidos. Cuenta/IP bloqueada por {minutos} min."
                else:
                    restantes = MAX_INTENTOS_FALLIDOS - intentos
                    if modo_acceso == MODO_GESTION:
                        error = f"Nombre o contraseña inválidos. Te quedan {restantes} intento(s) antes del bloqueo temporal."
                    else:
                        error = f"RUT o contraseña inválidos. Te quedan {restantes} intento(s) antes del bloqueo temporal."
                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.LOGIN_FALLIDO,
                    modelo_afectado="Usuario",
                    objeto_id=identificador_ingresado or "desconocido",
                    detalle=f"Intento de inicio de sesión fallido (#{intentos}/{MAX_INTENTOS_FALLIDOS}).",
                )

    return render(
        request,
        "accounts/login.html",
        {
            "error": error,
            "username": identificador_ingresado,
            "modo_acceso": modo_acceso,
        },
    )


@require_http_methods(["GET", "POST"])
def mfa_setup_view(request):
    """
    Permite vincular el dispositivo autenticador mediante QR una única vez,
    genera 8 códigos de respaldo y completa el ingreso de forma continua al validar el código.
    """
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    modo_acceso = request.session.get(SESSION_LOGIN_MODE) or MODO_VOLUNTARIO
    if not user_id:
        return redirect("accounts:login")

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        return redirect("accounts:login")

    permitido, motivo_error = _validar_acceso_segun_modo(user, modo_acceso)
    if not permitido:
        request.session.pop(SESSION_PRE_MFA_USER_ID, None)
        request.session.pop(SESSION_SETUP_MFA_SECRET, None)
        request.session.pop(SESSION_LOGIN_MODE, None)
        return render(
            request,
            "accounts/login.html",
            {
                "error": motivo_error,
                "username": user.first_name or user.get_username(),
                "modo_acceso": modo_acceso,
            },
        )

    if getattr(user, "mfa_secreto_cifrado", ""):
        request.session.pop(SESSION_SETUP_MFA_SECRET, None)
        return redirect("accounts:mfa_verify")

    secret = request.session.get(SESSION_SETUP_MFA_SECRET)
    if not secret:
        secret = pyotp.random_base32()
        request.session[SESSION_SETUP_MFA_SECRET] = secret

    totp = pyotp.TOTP(secret)
    otp_uri = totp.provisioning_uri(
        name=user.email or user.first_name or user.get_username(),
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

            codigos_respaldo = _generar_codigos_respaldo(8)
            _guardar_codigos_respaldo_en_usuario(user, codigos_respaldo)
            request.session.pop(SESSION_SETUP_MFA_SECRET, None)
            request.session.pop(SESSION_BACKUP_CODES_DISPLAY, None)

            etiqueta_usuario = user.first_name or user.get_username()
            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Vinculación inicial MFA y 8 códigos de respaldo generados para {etiqueta_usuario}.",
            )

            respuesta, motivo = _completar_ingreso(request, user, modo_acceso)
            if respuesta is not None:
                return respuesta
            error = motivo
        else:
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
    """Valida el código TOTP de 6 dígitos o un código de respaldo de un solo uso."""
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    modo_acceso = request.session.get(SESSION_LOGIN_MODE) or MODO_VOLUNTARIO
    if not user_id:
        return redirect("accounts:login")

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        return redirect("accounts:login")

    permitido, motivo_error = _validar_acceso_segun_modo(user, modo_acceso)
    if not permitido:
        request.session.pop(SESSION_PRE_MFA_USER_ID, None)
        request.session.pop(SESSION_LOGIN_MODE, None)
        return render(
            request,
            "accounts/login.html",
            {
                "error": motivo_error,
                "username": user.first_name or user.get_username(),
                "modo_acceso": modo_acceso,
            },
        )

    if not getattr(user, "mfa_secreto_cifrado", ""):
        return redirect("accounts:mfa_setup")

    secret = descifrar_texto(user.mfa_secreto_cifrado)
    error = None

    if request.method == "POST":
        codigo = (request.POST.get("codigo") or "").strip().replace(" ", "")
        totp = pyotp.TOTP(secret)
        valido_totp = totp.verify(codigo, valid_window=1)
        valido_respaldo = (
            False
            if valido_totp
            else _consumir_codigo_respaldo_si_valido(user, codigo)
        )

        if valido_totp or valido_respaldo:
            etiqueta_usuario = user.first_name or user.get_username()
            detalle_mfa = (
                f"Verificación MFA TOTP exitosa para {etiqueta_usuario}."
                if valido_totp
                else f"Verificación MFA mediante código de respaldo de un solo uso para {etiqueta_usuario}."
            )
            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=detalle_mfa,
            )
            respuesta, motivo = _completar_ingreso(request, user, modo_acceso)
            if respuesta is not None:
                return respuesta
            error = motivo
        else:
            error = "Código MFA o código de respaldo inválido o expirado."

    return render(request, "accounts/mfa_verify.html", {"error": error})


@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    return redirect("accounts:login")