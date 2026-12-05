"""
Modelos de roles y usuarios para la aplicación 'accounts' del proyecto PRO-12.
Integra validación de RUT chileno y cifrado simétrico para datos sensibles.
"""

from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.crypto import cifrar_texto, descifrar_texto
from core.validators import validar_rut_chileno


class Rol(models.Model):
    """Define un rol funcional dentro del sistema PRO-12 y sus reglas de seguridad."""

    codigo = models.CharField(
        max_length=40,
        unique=True,
        help_text="Identificador interno del rol (ej. VOLUNTARIO, COORDINADOR, ADMIN).",
    )
    nombre = models.CharField(
        max_length=100,
        help_text="Nombre visible del rol.",
    )
    descripcion = models.TextField(
        blank=True,
        help_text="Alcance y responsabilidades del rol.",
    )
    mfa_obligatorio = models.BooleanField(
        default=False,
        help_text="Indica si este rol exige autenticación multifactor (MFA TOTP).",
    )
    activo = models.BooleanField(default=True)
    creado_en = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Rol"
        verbose_name_plural = "Roles"
        ordering = ["nombre"]

    def __str__(self) -> str:
        return f"{self.nombre} ({self.codigo})"


class Usuario(AbstractUser):
    """
    Modelo de usuario de PRO-12.
    Mantiene autenticación estándar de Django y suma RUT validado, rol,
    teléfono cifrado en base de datos y configuración base para MFA TOTP.
    """

    rut = models.CharField(
        max_length=12,
        unique=True,
        validators=[validar_rut_chileno],
        help_text="RUT chileno en formato 12345678-9.",
    )
    rol = models.ForeignKey(
        Rol,
        on_delete=models.PROTECT,
        related_name="usuarios",
        null=True,
        blank=True,
        help_text="Rol asignado al usuario dentro de la fundación.",
    )
    telefono_cifrado = models.TextField(
        blank=True,
        default="",
        help_text="Número de teléfono cifrado con Fernet (AES-128).",
    )
    mfa_secreto_cifrado = models.TextField(
        blank=True,
        default="",
        help_text="Secreto TOTP cifrado para autenticación en dos pasos.",
    )
    mfa_habilitado = models.BooleanField(
        default=False,
        help_text="Indica si el usuario ya activó MFA TOTP.",
    )
    fecha_actualizacion_perfil = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
        ordering = ["username"]

    @property
    def telefono(self) -> str:
        """Devuelve el teléfono en texto plano descifrado desde telefono_cifrado."""
        if not self.telefono_cifrado:
            return ""
        return descifrar_texto(self.telefono_cifrado) or ""

    @telefono.setter
    def telefono(self, valor: str | None) -> None:
        """Cifra el teléfono antes de guardarlo en telefono_cifrado."""
        if not valor:
            self.telefono_cifrado = ""
        else:
            self.telefono_cifrado = cifrar_texto(valor.strip()) or ""

    @property
    def requiere_mfa(self) -> bool:
        """Determina si el usuario requiere MFA por su rol o por ser staff/superuser."""
        if self.is_superuser or self.is_staff:
            return True
        if self.rol and self.rol.mfa_obligatorio:
            return True
        return False

    def clean(self) -> None:
        super().clean()
        if self.rut:
            self.rut = validar_rut_chileno(self.rut)

    def save(self, *args, **kwargs) -> None:
        if self.rut:
            self.rut = validar_rut_chileno(self.rut)
        self.fecha_actualizacion_perfil = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        nombre = self.get_full_name().strip() or self.username
        return f"{nombre} — RUT {self.rut}"