"""
Comando de gestión para asegurar el rol ADMIN y la cuenta administradora inicial
en producción (Render) con MFA reseteado listo para vincular QR.
"""

import os
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from accounts.models import Rol
from core.validators import validar_rut_chileno

User = get_user_model()


class Command(BaseCommand):
    help = "Asegura el rol ADMIN y crea/resetea la cuenta administradora en producción."

    def handle(self, *args, **options):
        rut_admin_raw = os.getenv("ADMIN_INIT_RUT", "18846939-6").strip()
        password_admin = os.getenv("ADMIN_INIT_PASSWORD", "Pro12Admin2026!").strip()
        email_admin = os.getenv("ADMIN_INIT_EMAIL", "admin@pro12.cl").strip().lower()

        rut_admin = validar_rut_chileno(rut_admin_raw)

        rol_admin, _ = Rol.objects.get_or_create(
            codigo="ADMIN",
            defaults={
                "nombre": "Administrador",
                "descripcion": "Administrador general del sistema PRO-12.",
                "mfa_obligatorio": True,
                "activo": True,
            },
        )
        if not rol_admin.mfa_obligatorio:
            rol_admin.mfa_obligatorio = True
            rol_admin.save(update_fields=["mfa_obligatorio"])

        usuario = (
            User.objects.filter(rut__iexact=rut_admin).first()
            or User.objects.filter(username__iexact="admin_pro12").first()
        )

        if usuario is None:
            usuario = User(
                username="admin_pro12",
                rut=rut_admin,
                email=email_admin,
                first_name="Administración",
                last_name="PRO-12",
                rol=rol_admin,
                is_staff=True,
                is_superuser=True,
                is_active=True,
            )
            self.stdout.write(self.style.SUCCESS(f"Creando usuario ADMIN {rut_admin}..."))
        else:
            usuario.rut = rut_admin
            usuario.rol = rol_admin
            usuario.is_staff = True
            usuario.is_superuser = True
            usuario.is_active = True
            usuario.mfa_secreto_cifrado = ""
            usuario.mfa_habilitado = False
            self.stdout.write(self.style.WARNING(f"Reseteando clave y MFA de ADMIN {rut_admin}..."))

        usuario.set_password(password_admin)
        usuario.save()
        self.stdout.write(self.style.SUCCESS("Cuenta ADMIN lista para iniciar sesión y vincular MFA."))