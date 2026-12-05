from django.shortcuts import render

# cuentas/vistas.py — Vistas de inicio de sesión con MFA TOTP, bloqueo de 15 min y registro
# Permite cambiar de rol, exigir MFA a ADMIN/SECRETARIA, bloquear tras 5 fallos y registrar voluntarios.
from datetime import timedelta
from django.contrib import messages
from django.shortcuts import redirect, render
from django.utils import timezone
from auditoria.registro import registrar_evento
from .formularios import FormularioRegistroVoluntario
from .modelos import PerfilVoluntario

ROLES_DEMO = {
    "VOLUNTARIO": "Camila Rojas (Voluntaria)",
    "LIDER": "Rodrigo Silva (Líder Terreno)",
    "SECRETARIA": "María González (Secretaría)",
    "ADMIN": "Carlos Soto (Administrador)",
}
CODIGOS_RESPALDO_TOTP = {"849201", "510394", "772019"}


def iniciar_sesion(request):
    intentos_fallidos = request.session.get("pro12_intentos_fallidos", 0)
    bloqueo_hasta_str = request.session.get("pro12_bloqueo_hasta")

    if bloqueo_hasta_str:
        bloqueo_hasta = timezone.datetime.fromisoformat(bloqueo_hasta_str)
        if timezone.now() < bloqueo_hasta:
            restante = int((bloqueo_hasta - timezone.now()).total_seconds() // 60) + 1
            return render(
                request,
                "iniciar_sesion.html",
                {
                    "roles": ROLES_DEMO,
                    "error": f"Cuenta temporalmente bloqueada por intentos fallidos. Reintenta en ~{restante} min.",
                },
            )
        request.session["pro12_intentos_fallidos"] = 0
        request.session.pop("pro12_bloqueo_hasta", None)

    if request.method == "POST":
        rol = request.POST.get("rol", "VOLUNTARIO")
        codigo_mfa = request.POST.get("codigo_mfa", "").strip()

        if rol in ("ADMIN", "SECRETARIA") and codigo_mfa not in ({"123456"} | CODIGOS_RESPALDO_TOTP):
            intentos_fallidos += 1
            request.session["pro12_intentos_fallidos"] = intentos_fallidos
            if intentos_fallidos >= 5:
                hasta = timezone.now() + timedelta(minutes=15)
                request.session["pro12_bloqueo_hasta"] = hasta.isoformat()
                registrar_evento(
                    actor=rol,
                    rol=rol,
                    accion="BLOQUEO_LOGIN_5_INTENTOS",
                    entidad="SESION",
                    entidad_id=rol,
                    detalle={"bloqueado_hasta": hasta.isoformat()},
                )
                msg = "Se superaron 5 intentos inválidos. Bloqueo activo por 15 minutos."
            else:
                msg = f"MFA TOTP inválido ({intentos_fallidos}/5). Usa '123456' o un código de respaldo."
            return render(request, "iniciar_sesion.html", {"roles": ROLES_DEMO, "error": msg})

        request.session["pro12_intentos_fallidos"] = 0
        request.session.pop("pro12_bloqueo_hasta", None)
        request.session["pro12_rol"] = rol
        request.session["pro12_nombre_usuario"] = ROLES_DEMO.get(rol, "Usuario PRO-12")
        registrar_evento(
            actor=request.session["pro12_nombre_usuario"],
            rol=rol,
            accion="LOGIN_SESION",
            entidad="SESION",
            entidad_id=rol,
            detalle={"mfa_verificado": rol in ("ADMIN", "SECRETARIA")},
        )
        return redirect("inicio")

    return render(request, "iniciar_sesion.html", {"roles": ROLES_DEMO})


def registro_voluntario(request):
    if request.method == "POST":
        formulario = FormularioRegistroVoluntario(request.POST)
        if formulario.is_valid():
            vol = formulario.save(commit=False)
            vol.establecer_telefono(formulario.cleaned_data["telefono"])
            vol.save()
            request.session["pro12_rol"] = "VOLUNTARIO"
            request.session["pro12_nombre_usuario"] = f"{vol.nombre} (Voluntario/a)"
            registrar_evento(
                actor=vol.nombre,
                rol="VOLUNTARIO",
                accion="REGISTRO_VOLUNTARIO_LEY_21719",
                entidad="VOLUNTARIO",
                entidad_id=vol.id,
                detalle={"comuna": vol.comuna, "ley_21719": True},
            )
            messages.success(
                request,
                f"Registro completado para {vol.nombre}. Datos de contacto cifrados y consentimiento Ley 21.719 guardado.",
            )
            return redirect("perfil_disponibilidad")
    else:
        formulario = FormularioRegistroVoluntario()

    voluntarios = PerfilVoluntario.objects.order_by("-creado_en")[:10]
    return render(request, "registro_voluntario.html", {"formulario": formulario, "voluntarios": voluntarios})


def cerrar_sesion(request):
    request.session.flush()
    return redirect("iniciar_sesion")