"""
Modelos de roles y usuarios para la aplicación 'accounts' del proyecto PRO-12.
Integra validación de RUT chileno, cifrado simétrico Fernet (AES-128),
MFA TOTP por app autenticadora (QR de un solo escaneo), trazabilidad Ley 21.719
y soporte para cuentas genéricas reutilizables (administración y secretaría) con
actualización de datos del titular actual y cambio de contraseña.
"""

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from core.crypto import cifrar_texto, descifrar_texto
from core.validators import validar_rut_chileno


class Rol(models.Model):
    """Define un rol funcional dentro del sistema PRO-12 y sus reglas de seguridad."""

    codigo = models.CharField(
        max_length=40,
        unique=True,
        help_text="Identificador interno del rol (ej. VOLUNTARIO, SECRETARIA, COORDINADOR, ADMIN).",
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
    Permite cuentas reutilizables de gestión (administrador / secretaría) donde se
    conserva la cuenta y su configuración, pero se registra y actualiza el titular
    (nombre real, RUT, correo de recuperación, teléfono y datos de gestión) y su clave.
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
    nombre_titular = models.CharField(
        max_length=150,
        blank=True,
        default="",
        help_text="Nombre y apellido de la persona que ocupa actualmente la cuenta.",
    )
    cargo_o_area = models.CharField(
        max_length=120,
        blank=True,
        default="",
        help_text="Datos operativos o cargo actual (ej. Dirección Ejecutiva, Secretaría General).",
    )
    perfil_titular_configurado = models.BooleanField(
        default=False,
        help_text="Indica si el titular actual ya completó sus datos personales en la cuenta.",
    )
    fecha_reasignacion_titular = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Última fecha en que se actualizaron o reasignaron los datos del titular.",
    )
    telefono_cifrado = models.TextField(
        blank=True,
        default="",
        help_text="Número de teléfono cifrado con Fernet (AES-128).",
    )
    mfa_secreto_cifrado = models.TextField(
        blank=True,
        default="",
        help_text="Secreto TOTP cifrado para app autenticadora (QR de un solo escaneo).",
    )
    mfa_habilitado = models.BooleanField(
        default=False,
        help_text="Indica si el usuario ya completó la vinculación inicial de MFA por app.",
    )
    consentimiento_datos_aceptado = models.BooleanField(
        default=False,
        help_text="Consentimiento explícito Ley 21.719 para tratamiento de datos.",
    )
    fecha_consentimiento_datos = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Marca de tiempo en que el titular otorgó su consentimiento.",
    )
    fecha_solicitud_baja = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Fecha de solicitud de supresión/baja (plazo legal de 30 días).",
    )
    fecha_actualizacion_perfil = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Usuario"
        verbose_name_plural = "Usuarios"
        ordering = ["username"]

    @property
    def telefono(self) -> str:
        if not self.telefono_cifrado:
            return ""
        return descifrar_texto(self.telefono_cifrado) or ""

    @telefono.setter
    def telefono(self, valor: str | None) -> None:
        if not valor:
            self.telefono_cifrado = ""
        else:
            self.telefono_cifrado = cifrar_texto(valor.strip()) or ""

    @property
    def requiere_mfa(self) -> bool:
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
        if self.consentimiento_datos_aceptado and not self.fecha_consentimiento_datos:
            self.fecha_consentimiento_datos = timezone.now()
        self.fecha_actualizacion_perfil = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        etiqueta = self.nombre_titular.strip() or self.get_full_name().strip() or self.username
        return f"{etiqueta} ({self.username}) — RUT {self.rut}"