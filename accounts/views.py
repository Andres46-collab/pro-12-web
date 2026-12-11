"""
Vistas de autenticación por RUT (voluntarios) y nombre genérico (administración/secretaría),
MFA exclusivo por app autenticadora (QR de un solo escaneo, máximo 5 intentos con bloqueo y
envío automático de código por correo vía Brevo), gestión de perfil reutilizable y baja Ley 21.719.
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
from django.contrib.auth import authenticate, get_user_model, login, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.forms import PerfilCuentaGestionForm
from core.audit import AccionAuditoria, registrar_evento
from core.crypto import cifrar_texto, descifrar_texto
from core.notifications import enviar_correo_transaccional
from volunteers.models import Voluntario

User = get_user_model()

SESSION_PRE_MFA_USER_ID = "pre_mfa_user_id"
SESSION_SETUP_MFA_SECRET = "setup_mfa_secret"
SESSION_LOGIN_MODE = "login_access_mode"

MODO_VOLUNTARIO = "VOLUNTARIO"
MODO_GESTION = "GESTION"

MAX_INTENTOS_FALLIDOS = 5
MAX_INTENTOS_MFA = 5
VENTANA_BLOQUEO_SEGUNDOS = 15 * 60       # 15 minutos
TIEMPO_SESION_SEGUNDOS = 300             # 5 minutos (sincronizado con InactividadSesionMiddleware)
RECUPERACION_MFA_TTL_SEGUNDOS = 10 * 60  # 10 minutos para el código enviado por correo


def _normalizar_rut_busqueda(valor: str) -> str:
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


def _clave_cache_intentos_mfa(user_id: int, ip: str) -> str:
    digest = hashlib.sha256(f"mfa:{user_id}:{ip}".encode("utf-8")).hexdigest()[:24]
    return f"pro12_mfa_fail_{digest}"


def _obtener_estado_bloqueo_mfa(user_id: int, ip: str) -> tuple[bool, int]:
    clave = _clave_cache_intentos_mfa(user_id, ip)
    data = cache.get(clave) or {}
    bloqueado_hasta = int(data.get("bloqueado_hasta") or 0)
    ahora = int(time.time())
    if bloqueado_hasta > ahora:
        return True, bloqueado_hasta - ahora
    return False, 0


def _registrar_intento_fallido_mfa(user_id: int, ip: str) -> tuple[int, bool, int]:
    clave = _clave_cache_intentos_mfa(user_id, ip)
    ahora = int(time.time())
    data = cache.get(clave) or {"intentos": 0, "bloqueado_hasta": 0}
    if int(data.get("bloqueado_hasta") or 0) > ahora:
        return (
            int(data.get("intentos") or MAX_INTENTOS_MFA),
            True,
            int(data["bloqueado_hasta"]) - ahora,
        )

    intentos = int(data.get("intentos") or 0) + 1
    bloqueado = False
    restante = 0
    bloqueado_hasta = 0
    if intentos >= MAX_INTENTOS_MFA:
        bloqueado = True
        restante = VENTANA_BLOQUEO_SEGUNDOS
        bloqueado_hasta = ahora + VENTANA_BLOQUEO_SEGUNDOS

    cache.set(
        clave,
        {"intentos": intentos, "bloqueado_hasta": bloqueado_hasta},
        timeout=VENTANA_BLOQUEO_SEGUNDOS,
    )
    return intentos, bloqueado, restante


def _limpiar_intentos_fallidos_mfa(user_id: int, ip: str) -> None:
    cache.delete(_clave_cache_intentos_mfa(user_id, ip))


def _clave_cache_recuperacion_mfa(user_id: int) -> str:
    return f"pro12_mfa_reset_code_{user_id}"


def _enviar_codigo_recuperacion_mfa(user, motivo_bloqueo: bool = False) -> tuple[bool, str]:
    correo = (getattr(user, "email", "") or "").strip()
    if not correo:
        return False, "Tu cuenta no tiene un correo electrónico registrado para enviar el código."

    codigo = f"{secrets.randbelow(10**6):06d}"
    codigo_hash = hashlib.sha256(codigo.encode("utf-8")).hexdigest()
    cache.set(
        _clave_cache_recuperacion_mfa(user.pk),
        {"hash": codigo_hash, "intentos": 0},
        timeout=RECUPERACION_MFA_TTL_SEGUNDOS,
    )

    nombre_dest = user.nombre_titular or user.first_name or user.get_username()
    if motivo_bloqueo:
        asunto = "[PRO-12] Bloqueo MFA por intentos fallidos — Código de desbloqueo"
        intro = (
            "Se detectaron 5 intentos fallidos al verificar el código MFA de tu cuenta en PRO-12, "
            "por lo que el acceso MFA quedó bloqueado por seguridad."
        )
    else:
        asunto = "[PRO-12] Código para restablecer tu autenticación MFA"
        intro = "Solicitaste restablecer tu MFA en PRO-12."

    cuerpo = (
        f"Hola {nombre_dest},\n\n"
        f"{intro}\n"
        f"Tu código de recuperación de 6 dígitos es: {codigo}\n\n"
        f"Este código vence en 10 minutos. Ingrésalo en la pantalla de recuperación MFA para "
        f"desbloquear la cuenta y escanear un nuevo código QR por única vez.\n\n"
        f"Si tú no realizaste esta acción, cambia tu contraseña de inmediato."
    )

    enviado, detalle_canal = enviar_correo_transaccional(
        destinatario_email=correo,
        destinatario_nombre=nombre_dest,
        asunto=asunto,
        cuerpo=cuerpo,
    )
    if not enviado:
        return False, f"No se pudo enviar el correo de recuperación ({detalle_canal})."
    return True, correo


def _validar_y_consumir_codigo_recuperacion_mfa(user_id: int, codigo_ingresado: str) -> tuple[bool, str]:
    clave = _clave_cache_recuperacion_mfa(user_id)
    data = cache.get(clave)
    if not data:
        return False, "El código enviado al correo expiró o no fue solicitado. Solicita uno nuevo."

    intentos = int(data.get("intentos") or 0)
    if intentos >= 5:
        cache.delete(clave)
        return False, "Se excedió el número de intentos para este código. Solicita un nuevo código por correo."

    limpio = (codigo_ingresado or "").strip().replace(" ", "")
    hash_ingresado = hashlib.sha256(limpio.encode("utf-8")).hexdigest()
    if secrets.compare_digest(hash_ingresado, data.get("hash") or ""):
        cache.delete(clave)
        return True, ""

    data["intentos"] = intentos + 1
    cache.set(clave, data, timeout=RECUPERACION_MFA_TTL_SEGUNDOS)
    return False, "El código ingresado no coincide con el enviado a tu correo."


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
        return False, "No se encontró registro de voluntario para este RUT."
    if not Voluntario.objects.filter(usuario=user).exists():
        return False, "No se encontró una ficha de voluntario asociada a este RUT."
    return True, None


def _requiere_mfa(user, modo_acceso: str = "") -> bool:
    codigo = _obtener_codigo_rol(user)
    rol = getattr(user, "rol", None)
    mfa_por_rol = bool(getattr(rol, "mfa_obligatorio", False))
    es_gestion = (
        (modo_acceso or "").strip().upper() == MODO_GESTION
        or codigo in {"ADMIN", "COORDINADOR", "SECRETARIA"}
        or bool(getattr(user, "is_superuser", False))
        or bool(getattr(user, "is_staff", False))
    )
    return bool(es_gestion or mfa_por_rol or getattr(user, "mfa_habilitado", False))


def _generar_qr_base64(otp_uri: str) -> str:
    qr = qrcode.QRCode(box_size=6, border=2)
    qr.add_data(otp_uri)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    img.save(buffer, format="PNG")
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _buscar_usuario_gestion_por_nombre(nombre_ingresado: str):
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
        filtro_nombre |= Q(username__iexact=v)

    filtro_gestion = (
        Q(is_staff=True)
        | Q(is_superuser=True)
        | Q(rol__codigo__in=["ADMIN", "COORDINADOR", "SECRETARIA"])
    )

    return User.objects.filter(filtro_gestion).filter(filtro_nombre).order_by("id").first()


def _buscar_usuario_por_rut(rut_ingresado: str):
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

    list(messages.get_messages(request))

    identificador_log = (
        user.nombre_titular or user.first_name or user.get_username()
        if modo_acceso == MODO_GESTION
        else (user.rut or user.get_username())
    )
    registrar_evento(
        request=request,
        accion=AccionAuditoria.LOGIN_EXITOSO,
        modelo_afectado="Usuario",
        objeto_id=user.pk,
        detalle=f"Ingreso ({identificador_log} / {user.username}) en modo {modo_acceso}.",
    )

    if modo_acceso == MODO_GESTION:
        if not getattr(user, "perfil_titular_configurado", False):
            messages.info(
                request,
                "Completa o actualiza los datos del titular actual para esta cuenta de gestión.",
            )
            return redirect("accounts:perfil_gestion"), None
        return redirect("missions:lista"), None
    return redirect("volunteers:mi_portal"), None


@require_http_methods(["GET", "POST"])
def login_view(request):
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
                        if getattr(user, "mfa_habilitado", False) and getattr(user, "mfa_secreto_cifrado", ""):
                            return redirect("accounts:mfa_verify")
                        return redirect("accounts:mfa_setup")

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

    if getattr(user, "mfa_habilitado", False) and getattr(user, "mfa_secreto_cifrado", ""):
        request.session.pop(SESSION_SETUP_MFA_SECRET, None)
        return redirect("accounts:mfa_verify")

    secret = request.session.get(SESSION_SETUP_MFA_SECRET)
    if not secret:
        secret = pyotp.random_base32()
        request.session[SESSION_SETUP_MFA_SECRET] = secret

    totp = pyotp.TOTP(secret)
    otp_uri = totp.provisioning_uri(
        name=user.email or user.nombre_titular or user.get_username(),
        issuer_name="PRO-12 Comunidad",
    )
    qr_base64 = _generar_qr_base64(otp_uri)
    error = None

    if request.method == "POST":
        codigo = (request.POST.get("codigo") or "").strip().replace(" ", "")
        if len(codigo) == 6 and codigo.isdigit() and totp.verify(codigo, valid_window=1):
            user.mfa_secreto_cifrado = cifrar_texto(secret)
            user.mfa_habilitado = True
            user.save(update_fields=["mfa_secreto_cifrado", "mfa_habilitado"])
            request.session.pop(SESSION_SETUP_MFA_SECRET, None)

            etiqueta_usuario = user.nombre_titular or user.first_name or user.get_username()
            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Vinculación única de MFA por app autenticadora completada para {etiqueta_usuario}.",
            )

            respuesta, motivo = _completar_ingreso(request, user, modo_acceso)
            if respuesta is not None:
                return respuesta
            error = motivo
        else:
            error = "El código de 6 dígitos no coincide con la app autenticadora. Verifica la hora del teléfono e inténtalo de nuevo."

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
    """
    Valida el código TOTP de 6 dígitos desde la app autenticadora con un máximo de 5 intentos.
    Al 5.º intento fallido bloquea la verificación MFA y envía automáticamente un código por correo.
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

    if not getattr(user, "mfa_habilitado", False) or not getattr(user, "mfa_secreto_cifrado", ""):
        return redirect("accounts:mfa_setup")

    ip_cliente = _obtener_ip_cliente(request)
    bloqueado_mfa, seg_restantes = _obtener_estado_bloqueo_mfa(user.pk, ip_cliente)
    error = None
    info = None

    if bloqueado_mfa:
        minutos = max(1, (seg_restantes + 59) // 60)
        error = (
            f"Has superado los {MAX_INTENTOS_MFA} intentos de verificación MFA. "
            f"La verificación quedó bloqueada por {minutos} min y enviamos un código de recuperación a tu correo."
        )

    if request.method == "POST" and not bloqueado_mfa:
        codigo = (request.POST.get("codigo") or "").strip().replace(" ", "")
        secret = descifrar_texto(user.mfa_secreto_cifrado)
        totp = pyotp.TOTP(secret)

        if len(codigo) == 6 and codigo.isdigit() and totp.verify(codigo, valid_window=1):
            _limpiar_intentos_fallidos_mfa(user.pk, ip_cliente)
            etiqueta_usuario = user.nombre_titular or user.first_name or user.get_username()
            registrar_evento(
                request=request,
                accion=AccionAuditoria.MFA_VERIFICADO,
                modelo_afectado="Usuario",
                objeto_id=user.pk,
                detalle=f"Verificación MFA por app autenticadora exitosa para {etiqueta_usuario}.",
            )
            respuesta, motivo = _completar_ingreso(request, user, modo_acceso)
            if respuesta is not None:
                return respuesta
            error = motivo
        else:
            intentos, ahora_bloqueado, seg_rest = _registrar_intento_fallido_mfa(
                user.pk, ip_cliente
            )
            if ahora_bloqueado:
                bloqueado_mfa = True
                ok_envio, res_envio = _enviar_codigo_recuperacion_mfa(
                    user, motivo_bloqueo=True
                )
                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.LOGIN_FALLIDO,
                    modelo_afectado="Usuario",
                    objeto_id=user.pk,
                    detalle=(
                        f"Bloqueo MFA tras {MAX_INTENTOS_MFA} intentos fallidos. "
                        f"Código por correo enviado: {'sí' if ok_envio else 'no'}."
                    ),
                )
                if ok_envio:
                    error = (
                        f"Has superado los {MAX_INTENTOS_MFA} intentos MFA. "
                        f"Verificación bloqueada y enviamos un código de desbloqueo a {res_envio}."
                    )
                    info = "Ingresa el código recibido en tu correo para desbloquear y generar un nuevo QR."
                else:
                    error = (
                        f"Has superado los {MAX_INTENTOS_MFA} intentos MFA. "
                        f"Verificación bloqueada por 15 min ({res_envio})."
                    )
            else:
                restantes = MAX_INTENTOS_MFA - intentos
                error = (
                    f"Código MFA inválido o expirado. Te quedan {restantes} intento(s) "
                    f"antes del bloqueo y envío de código por correo."
                )
                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.LOGIN_FALLIDO,
                    modelo_afectado="Usuario",
                    objeto_id=user.pk,
                    detalle=f"Intento MFA fallido (#{intentos}/{MAX_INTENTOS_MFA}).",
                )

    return render(
        request,
        "accounts/mfa_verify.html",
        {
            "error": error,
            "info": info,
            "bloqueado_mfa": bloqueado_mfa,
        },
    )


@require_http_methods(["GET", "POST"])
def mfa_recuperar_correo_view(request):
    user_id = request.session.get(SESSION_PRE_MFA_USER_ID)
    modo_acceso = request.session.get(SESSION_LOGIN_MODE) or MODO_VOLUNTARIO
    if not user_id:
        return redirect("accounts:login")

    user = User.objects.filter(pk=user_id, is_active=True).first()
    if not user:
        return redirect("accounts:login")

    error = None
    info = None
    ip_cliente = _obtener_ip_cliente(request)

    if request.method == "POST":
        accion_form = (request.POST.get("accion") or "validar").strip()

        if accion_form == "enviar_codigo":
            ok, resultado = _enviar_codigo_recuperacion_mfa(user, motivo_bloqueo=False)
            if ok:
                info = f"Enviamos un código de 6 dígitos a {resultado} (válido por 10 minutos)."
            else:
                error = resultado
        else:
            codigo_ingresado = (request.POST.get("codigo_correo") or "").strip().replace(" ", "")
            valido, motivo = _validar_y_consumir_codigo_recuperacion_mfa(user.pk, codigo_ingresado)
            if valido:
                user.mfa_secreto_cifrado = ""
                user.mfa_habilitado = False
                user.save(update_fields=["mfa_secreto_cifrado", "mfa_habilitado"])
                request.session.pop(SESSION_SETUP_MFA_SECRET, None)
                _limpiar_intentos_fallidos_mfa(user.pk, ip_cliente)

                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.MFA_VERIFICADO,
                    modelo_afectado="Usuario",
                    objeto_id=user.pk,
                    detalle="MFA desbloqueado/restablecido mediante código enviado por correo; habilitado nuevo QR de un solo uso.",
                )
                return redirect("accounts:mfa_setup")
            error = motivo

    return render(
        request,
        "accounts/mfa_recuperar.html",
        {
            "error": error,
            "info": info,
            "correo_registrado": getattr(user, "email", "") or "",
            "modo_acceso": modo_acceso,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def perfil_gestion_view(request):
    if not _es_usuario_gestion(request.user):
        messages.error(request, "Esta sección es exclusiva para cuentas de administración o secretaría.")
        return redirect("volunteers:mi_portal")

    usuario = request.user
    valores_iniciales = {
        "nombre_titular": usuario.nombre_titular or usuario.get_full_name() or "",
        "rut": usuario.rut or "",
        "email": usuario.email or "",
        "telefono": usuario.telefono or "",
        "cargo_o_area": usuario.cargo_o_area or "",
        "reiniciar_mfa_para_nuevo_titular": False,
    }

    if request.method == "POST":
        form = PerfilCuentaGestionForm(request.POST, usuario=usuario)
        if form.is_valid():
            datos = form.cleaned_data
            cambio_rut_o_titular = (
                datos["rut"] != (usuario.rut or "")
                or datos["nombre_titular"] != (usuario.nombre_titular or "")
            )

            usuario.nombre_titular = datos["nombre_titular"]
            usuario.rut = datos["rut"]
            usuario.email = datos["email"]
            usuario.telefono = datos["telefono"]
            usuario.cargo_o_area = datos["cargo_o_area"]
            usuario.perfil_titular_configurado = True
            if cambio_rut_o_titular or not usuario.fecha_reasignacion_titular:
                usuario.fecha_reasignacion_titular = timezone.now()

            campos_update = [
                "nombre_titular",
                "rut",
                "email",
                "telefono_cifrado",
                "cargo_o_area",
                "perfil_titular_configurado",
                "fecha_reasignacion_titular",
                "fecha_actualizacion_perfil",
            ]

            nueva_clave = datos.get("nueva_password") or ""
            if nueva_clave:
                usuario.set_password(nueva_clave)
                campos_update.append("password")

            reiniciar_mfa = bool(datos.get("reiniciar_mfa_para_nuevo_titular"))
            if reiniciar_mfa:
                usuario.mfa_secreto_cifrado = ""
                usuario.mfa_habilitado = False
                campos_update.extend(["mfa_secreto_cifrado", "mfa_habilitado"])

            usuario.save(update_fields=list(dict.fromkeys(campos_update)))

            if nueva_clave:
                update_session_auth_hash(request, usuario)

            registrar_evento(
                request=request,
                accion="ACTUALIZACION_PERFIL_GESTION",
                modelo_afectado="Usuario",
                objeto_id=usuario.pk,
                detalle=(
                    f"Cuenta genérica '{usuario.username}' actualizada para titular "
                    f"'{usuario.nombre_titular}' (RUT {usuario.rut}). "
                    f"Cambio clave: {'sí' if nueva_clave else 'no'}. "
                    f"Reinicio MFA: {'sí' if reiniciar_mfa else 'no'}."
                ),
            )

            if reiniciar_mfa:
                logout(request)
                request.session[SESSION_PRE_MFA_USER_ID] = usuario.pk
                request.session[SESSION_LOGIN_MODE] = MODO_GESTION
                messages.info(
                    request,
                    "Datos actualizados y MFA reiniciado. Escanea el nuevo código QR por única vez.",
                )
                return redirect("accounts:mfa_setup")

            messages.success(
                request,
                "Datos del titular y configuración de la cuenta actualizados correctamente.",
            )
            return redirect("accounts:perfil_gestion")
    else:
        form = PerfilCuentaGestionForm(initial=valores_iniciales, usuario=usuario)

    return render(
        request,
        "accounts/perfil_gestion.html",
        {
            "form": form,
            "usuario_cuenta": usuario,
        },
    )


@login_required
@require_http_methods(["POST"])
def solicitar_baja_datos_view(request):
    usuario = request.user
    usuario.fecha_solicitud_baja = timezone.now()
    usuario.is_active = False
    usuario.save(update_fields=["fecha_solicitud_baja", "is_active"])

    registrar_evento(
        request=request,
        accion="SOLICITUD_BAJA_LEY_21719",
        modelo_afectado="Usuario",
        objeto_id=usuario.pk,
        detalle="Usuario solicitó supresión/baja de cuenta (plazo legal 30 días).",
    )
    logout(request)
    messages.info(
        request,
        "Tu solicitud de baja de cuenta fue registrada (Ley 21.719). Tus datos serán anonimizados en un máximo de 30 días.",
    )
    return redirect("accounts:login")


@require_http_methods(["POST"])
def logout_view(request):
    logout(request)
    return redirect("accounts:login")