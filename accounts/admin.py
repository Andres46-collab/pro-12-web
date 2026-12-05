"""
Configuración del panel de administración de Django para 'accounts'.
Evita exponer campos cifrados en crudo (telefono_cifrado, mfa_secreto_cifrado).
"""

from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from accounts.models import Rol, Usuario


@admin.register(Rol)
class RolAdmin(admin.ModelAdmin):
    list_display = ("codigo", "nombre", "mfa_obligatorio", "activo")
    list_filter = ("mfa_obligatorio", "activo")
    search_fields = ("codigo", "nombre", "descripcion")
    ordering = ("codigo",)


@admin.register(Usuario)
class UsuarioAdmin(UserAdmin):
    list_display = (
        "username",
        "rut",
        "email",
        "rol",
        "mfa_habilitado",
        "is_active",
        "is_staff",
    )
    list_filter = ("rol", "mfa_habilitado", "is_active", "is_staff", "is_superuser")
    search_fields = ("username", "rut", "email", "first_name", "last_name")
    ordering = ("username",)
    readonly_fields = (
        "last_login",
        "date_joined",
        "fecha_actualizacion_perfil",
    )

    # Campos excluidos explícitamente para no mostrar ciphertext en el admin
    exclude = ("telefono_cifrado", "mfa_secreto_cifrado")

    fieldsets = (
        (None, {"fields": ("username", "password")}),
        (
            "Información personal y rol",
            {"fields": ("first_name", "last_name", "email", "rut", "rol")},
        ),
        (
            "Seguridad y MFA",
            {"fields": ("mfa_habilitado",)},
        ),
        (
            "Permisos y estado",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        (
            "Auditoría de cuenta",
            {
                "fields": (
                    "last_login",
                    "date_joined",
                    "fecha_actualizacion_perfil",
                )
            },
        ),
    )

    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "username",
                    "rut",
                    "email",
                    "rol",
                    "password1",
                    "password2",
                    "mfa_habilitado",
                    "is_active",
                    "is_staff",
                ),
            },
        ),
    )