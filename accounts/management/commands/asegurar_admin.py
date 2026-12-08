"""
Comando de gestión para asegurar el rol ADMIN y crear/resetear los superusuarios
'administrador' y 'secretaria' con contraseña ClaveSegura123! y MFA reseteado.
"""

import os
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand

from accounts.models import Rol
from core.validators import validar_rut_chileno

User = get_user_model()


class Command(BaseCommand):
    help = (
        "Asegura el rol ADMIN y crea/resetea los superusuarios 'administrador' y "
        "'secretaria' con clave ClaveSegura123! y MFA limpio."
    )

    def handle(self, *args, **options):
        password_comun = os.getenv("ADMIN_INIT_PASSWORD", "ClaveSegura123!").strip()

        cuentas_config = [
            {
                "username": os.getenv("ADMIN_USER_USERNAME", "administrador").strip(),
                "rut_raw": os.getenv("ADMIN_USER_RUT", "18846939-6").strip(),
                "email": os.getenv("ADMIN_USER_EMAIL", "administrador@pro12.cl").strip().lower(),
                "first_name": "Administrador",
                "last_name": "PRO-12",
            },
            {
                "username": os.getenv("SECRETARIA_USER_USERNAME", "secretaria").strip(),
                "rut_raw": os.getenv("SECRETARIA_USER_RUT", "12345678-5").strip(),
                "email": os.getenv("SECRETARIA_USER_EMAIL", "secretaria@pro12.cl").strip().lower(),
                "first_name": "Secretaría",
                "last_name": "PRO-12",
            },
        ]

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

        for cfg in cuentas_config:
            rut_validado = validar_rut_chileno(cfg["rut_raw"])
            uname = cfg["username"]

            # 1) Priorizar el usuario que ya tiene ese RUT para evitar llave duplicada
            usuario = User.objects.filter(rut__iexact=rut_validado).first()

            # 2) Si no existe por RUT, buscar por username
            if usuario is None:
                usuario = User.objects.filter(username__iexact=uname).first()

            if usuario is None:
                usuario = User(
                    username=uname,
                    rut=rut_validado,
                    email=cfg["email"],
                    first_name=cfg["first_name"],
                    last_name=cfg["last_name"],
                    rol=rol_admin,
                    is_staff=True,
                    is_superuser=True,
                    is_active=True,
                )
                accion = "Creado"
            else:
                # Solo cambia username si ningún otro usuario ya usa ese username
                if not User.objects.exclude(pk=usuario.pk).filter(username__iexact=uname).exists():
                    usuario.username = uname
                usuario.rut = rut_validado
                usuario.email = cfg["email"]
                usuario.first_name = cfg["first_name"]
                usuario.last_name = cfg["last_name"]
                usuario.rol = rol_admin
                usuario.is_staff = True
                usuario.is_superuser = True
                usuario.is_active = True
                usuario.mfa_secreto_cifrado = ""
                usuario.mfa_habilitado = False
                accion = "Actualizado"

            usuario.set_password(password_comun)
            usuario.save()
            self.stdout.write(
                self.style.SUCCESS(
                    f"{accion} superusuario '{usuario.username}' (RUT: {usuario.rut}) con clave '{password_comun}' y MFA reseteado."
                )
            )