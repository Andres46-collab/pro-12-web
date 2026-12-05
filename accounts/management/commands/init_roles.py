"""
Comando de gestión para poblar los roles base de PRO-12 de forma idempotente.
Uso: python manage.py init_roles
"""

from django.core.management.base import BaseCommand

from accounts.models import Rol

ROLES_INICIALES = [
    {
        "codigo": "ADMIN",
        "nombre": "Administrador",
        "descripcion": "Acceso completo de administración, configuración de seguridad y auditoría.",
        "mfa_obligatorio": True,
        "activo": True,
    },
    {
        "codigo": "COORDINADOR",
        "nombre": "Coordinador Operativo",
        "descripcion": "Gestión de voluntarios, validación documental y coordinación de operativos.",
        "mfa_obligatorio": True,
        "activo": True,
    },
    {
        "codigo": "VOLUNTARIO",
        "nombre": "Voluntario",
        "descripcion": "Acceso a perfil personal, postulaciones y consulta de certificados propios.",
        "mfa_obligatorio": False,
        "activo": True,
    },
]


class Command(BaseCommand):
    help = "Crea o actualiza los roles iniciales del sistema PRO-12 (ADMIN, COORDINADOR, VOLUNTARIO)."

    def handle(self, *args, **options):
        for datos in ROLES_INICIALES:
            rol, creado = Rol.objects.update_or_create(
                codigo=datos["codigo"],
                defaults={
                    "nombre": datos["nombre"],
                    "descripcion": datos["descripcion"],
                    "mfa_obligatorio": datos["mfa_obligatorio"],
                    "activo": datos["activo"],
                },
            )
            estado = "CREADO" if creado else "ACTUALIZADO"
            self.stdout.write(
                self.style.SUCCESS(
                    f"[{estado}] {rol.codigo} - {rol.nombre} (MFA obligatorio: {rol.mfa_obligatorio})"
                )
            )