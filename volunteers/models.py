"""
Modelos de dominio para el módulo 'volunteers' de PRO-12.
"""

import json
import re

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.crypto import cifrar_texto, descifrar_texto
from core.geo import CHOICES_COMUNAS

MAX_TAMANO_DOCUMENTO_BYTES = 5 * 1024 * 1024  # 5 MB

DIAS_SEMANA_ORDEN = [
    "Lunes",
    "Martes",
    "Miércoles",
    "Jueves",
    "Viernes",
    "Sábado",
    "Domingo",
]


def formatear_disponibilidad_legible(valor: str) -> str:
    """Convierte el JSON de planilla horaria (o texto antiguo) en un resumen legible."""
    texto = (valor or "").strip()
    if not texto:
        return "No especificada"

    try:
        data = json.loads(texto)
    except (ValueError, TypeError):
        return texto

    if not isinstance(data, dict):
        return texto

    partes = []
    for dia in DIAS_SEMANA_ORDEN:
        bloques = data.get(dia) or []
        if not bloques:
            continue
        rangos = []
        for b in bloques:
            inicio = (b.get("inicio") or "").strip()
            fin = (b.get("fin") or "").strip()
            if inicio and fin:
                rangos.append(f"{inicio} a {fin}")
            elif inicio:
                rangos.append(f"desde {inicio}")
            elif fin:
                rangos.append(f"hasta {fin}")
        if rangos:
            partes.append(f"{dia} ({', '.join(rangos)})")
        else:
            partes.append(dia)

    return " · ".join(partes) if partes else "Sin bloques horarios activos"


def normalizar_rut(rut: str) -> str:
    limpio = re.sub(r"[^0-9kK]", "", (rut or "")).upper()
    if len(limpio) < 2:
        return (rut or "").strip()
    cuerpo, dv = limpio[:-1], limpio[-1]
    cuerpo_formateado = f"{int(cuerpo):,}".replace(",", ".")
    return f"{cuerpo_formateado}-{dv}"


def validar_rut_chileno(rut: str) -> None:
    limpio = re.sub(r"[^0-9kK]", "", (rut or "")).upper()
    if len(limpio) < 2:
        raise ValidationError("El RUT ingresado no es válido.")

    cuerpo, dv = limpio[:-1], limpio[-1]
    if not cuerpo.isdigit():
        raise ValidationError("El cuerpo del RUT debe contener solo dígitos.")

    suma = 0
    multiplicador = 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplicador
        multiplicador = 2 if multiplicador == 7 else multiplicador + 1

    resto = suma % 11
    dv_calculado = "0" if resto == 0 else ("K" if resto == 1 else str(11 - resto))

    if dv != dv_calculado:
        raise ValidationError("El dígito verificador del RUT no corresponde.")


def validar_archivo_documento(archivo) -> None:
    if not archivo:
        return

    if archivo.size and archivo.size > MAX_TAMANO_DOCUMENTO_BYTES:
        raise ValidationError("El archivo supera el tamaño máximo permitido de 5 MB.")

    posicion_actual = archivo.tell() if hasattr(archivo, "tell") else None
    try:
        if hasattr(archivo, "seek"):
            archivo.seek(0)
        cabecera = archivo.read(16)
    finally:
        if hasattr(archivo, "seek") and posicion_actual is not None:
            archivo.seek(posicion_actual)

    if not cabecera:
        raise ValidationError("El archivo está vacío o no se pudo leer su cabecera.")

    es_pdf = cabecera.startswith(b"%PDF-")
    es_png = cabecera.startswith(b"\x89PNG\r\n\x1a\n")
    es_jpeg = cabecera.startswith(b"\xff\xd8\xff")

    if not (es_pdf or es_png or es_jpeg):
        raise ValidationError(
            "Formato de archivo no permitido o no coincide con su contenido real. "
            "Solo se admiten archivos PDF, PNG o JPEG válidos."
        )


def ruta_documento_voluntario(instance, filename: str) -> str:
    rut_limpio = re.sub(r"[^0-9kK]", "", (instance.voluntario.rut or "sin_rut")).upper()
    nombre_seguro = re.sub(r"[^A-Za-z0-9._-]", "_", filename or "documento.bin")
    return f"documentos_voluntarios/{rut_limpio}/{nombre_seguro}"


class CategoriaDocumento(models.Model):
    """Categorías adicionales de tipo de documento administradas por el equipo gestor."""

    nombre = models.CharField(max_length=100, unique=True)
    activa = models.BooleanField(default=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Categoría de Documento"
        verbose_name_plural = "Categorías de Documentos"
        ordering = ["nombre"]

    def __str__(self) -> str:
        return self.nombre


class Voluntario(models.Model):
    """Ficha principal de un voluntario de PRO-12."""

    class Estado(models.TextChoices):
        ACTIVO = "ACTIVO", "Activo"
        INACTIVO = "INACTIVO", "Inactivo"
        SUSPENDIDO = "SUSPENDIDO", "Suspendido"

    usuario = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="perfil_voluntario",
        help_text="Cuenta de acceso asociada (opcional).",
    )
    rut = models.CharField(
        max_length=12,
        unique=True,
        validators=[validar_rut_chileno],
        help_text="RUT chileno (ej. 12.345.678-5).",
    )
    nombres = models.CharField(max_length=120)
    apellidos = models.CharField(max_length=120)
    email = models.EmailField(blank=True)
    comuna = models.CharField(max_length=100, choices=CHOICES_COMUNAS, blank=True)
    especialidad = models.CharField(
        max_length=120,
        blank=True,
        help_text="Ej. Rescate, Primeros auxilios, Logística, Comunicaciones.",
    )
    disponibilidad_horaria = models.TextField(
        blank=True,
        help_text="Planilla semanal JSON de días y bloques horarios disponibles.",
    )
    estado = models.CharField(
        max_length=15,
        choices=Estado.choices,
        default=Estado.ACTIVO,
    )
    disponible_para_convocatoria = models.BooleanField(
        default=True,
        help_text="Indica si el voluntario declaró disponibilidad actual para emergencias.",
    )

    telefono_cifrado = models.TextField(blank=True)
    contacto_emergencia_cifrado = models.TextField(blank=True)

    fecha_ingreso = models.DateField(default=timezone.localdate)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Voluntario"
        verbose_name_plural = "Voluntarios"
        ordering = ["apellidos", "nombres"]

    def clean(self):
        super().clean()
        if self.rut:
            self.rut = normalizar_rut(self.rut)
            validar_rut_chileno(self.rut)

    def save(self, *args, **kwargs):
        if self.rut:
            self.rut = normalizar_rut(self.rut)
        super().save(*args, **kwargs)

    @property
    def disponibilidad_legible(self) -> str:
        return formatear_disponibilidad_legible(self.disponibilidad_horaria)

    @property
    def telefono(self) -> str:
        if not self.telefono_cifrado:
            return ""
        return descifrar_texto(self.telefono_cifrado) or ""

    @telefono.setter
    def telefono(self, valor: str | None) -> None:
        texto = (valor or "").strip()
        self.telefono_cifrado = cifrar_texto(texto) if texto else ""

    @property
    def contacto_emergencia(self) -> str:
        if not self.contacto_emergencia_cifrado:
            return ""
        return descifrar_texto(self.contacto_emergencia_cifrado) or ""

    @contacto_emergencia.setter
    def contacto_emergencia(self, valor: str | None) -> None:
        texto = (valor or "").strip()
        self.contacto_emergencia_cifrado = cifrar_texto(texto) if texto else ""

    @property
    def nombre_completo(self) -> str:
        return f"{self.nombres} {self.apellidos}".strip()

    @property
    def tiene_documentacion_vigente(self) -> bool:
        hoy = timezone.localdate()
        return self.documentos.filter(
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        ).exclude(
            fecha_vencimiento__lt=hoy,
        ).exists()

    @property
    def esta_habilitado_convocatoria(self) -> bool:
        return (
            self.estado == self.Estado.ACTIVO
            and self.disponible_para_convocatoria
            and self.tiene_documentacion_vigente
        )

    def __str__(self) -> str:
        return f"{self.nombre_completo} ({self.rut})"


class DocumentoVoluntario(models.Model):
    class TipoDocumento(models.TextChoices):
        CERTIFICADO_RESCATE = "CERTIFICADO_RESCATE", "Certificado de Rescate"
        PRIMEROS_AUXILIOS = "PRIMEROS_AUXILIOS", "Primeros Auxilios"
        ANTECEDENTES = "ANTECEDENTES", "Certificado de Antecedentes"
        LICENCIA = "LICENCIA", "Licencia / Credencial Operativa"
        OTRO = "OTRO", "Otro Documento"

    class EstadoRevision(models.TextChoices):
        PENDIENTE = "PENDIENTE", "Pendiente de revisión"
        APROBADO = "APROBADO", "Aprobado"
        RECHAZADO = "RECHAZADO", "Rechazado"
        VENCIDO = "VENCIDO", "Vencido"

    voluntario = models.ForeignKey(
        Voluntario,
        on_delete=models.CASCADE,
        related_name="documentos",
    )
    tipo_documento = models.CharField(
        max_length=30,
        choices=TipoDocumento.choices,
        default=TipoDocumento.OTRO,
    )
    titulo = models.CharField(max_length=150)
    archivo = models.FileField(
        upload_to=ruta_documento_voluntario,
        validators=[validar_archivo_documento],
    )
    fecha_emision = models.DateField(null=True, blank=True)
    fecha_vencimiento = models.DateField(null=True, blank=True)
    estado = models.CharField(
        max_length=15,
        choices=EstadoRevision.choices,
        default=EstadoRevision.PENDIENTE,
    )
    observaciones = models.TextField(blank=True)
    revisado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="documentos_revisados",
    )
    fecha_revision = models.DateTimeField(null=True, blank=True)
    fecha_subida = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Documento de Voluntario"
        verbose_name_plural = "Documentos de Voluntarios"
        ordering = ["-fecha_subida"]

    def clean(self):
        super().clean()
        if self.fecha_emision and self.fecha_vencimiento:
            if self.fecha_vencimiento < self.fecha_emision:
                raise ValidationError(
                    {"fecha_vencimiento": "La fecha de vencimiento no puede ser anterior a la de emisión."}
                )

    @property
    def esta_vencido(self) -> bool:
        if not self.fecha_vencimiento:
            return False
        return self.fecha_vencimiento < timezone.localdate()

    @property
    def estado_efectivo(self) -> str:
        if self.estado == self.EstadoRevision.APROBADO and self.esta_vencido:
            return self.EstadoRevision.VENCIDO
        return self.estado

    @property
    def etiqueta_estado_efectivo(self) -> str:
        efectivo = self.estado_efectivo
        return dict(self.EstadoRevision.choices).get(efectivo, self.get_estado_display())

    def dias_para_vencer(self) -> int | None:
        if not self.fecha_vencimiento:
            return None
        return (self.fecha_vencimiento - timezone.localdate()).days

    def __str__(self) -> str:
        return f"{self.titulo} - {self.voluntario.rut} ({self.etiqueta_estado_efectivo})"