"""
Modelos de dominio para el módulo 'field_ops' de PRO-12:
Registro de asistencia en terreno y cierre administrativo de operativos.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from missions.models import AsignacionOperativo, Operativo
from volunteers.models import Voluntario


class RegistroAsistencia(models.Model):
    """Registro de asistencia de un voluntario asignado a un operativo."""

    class EstadoAsistencia(models.TextChoices):
        PRESENTE = "PRESENTE", "Presente"
        AUSENTE = "AUSENTE", "Ausente"
        JUSTIFICADO = "JUSTIFICADO", "Justificado"

    operativo = models.ForeignKey(
        Operativo,
        on_delete=models.CASCADE,
        related_name="registros_asistencia",
    )
    asignacion = models.OneToOneField(
        AsignacionOperativo,
        on_delete=models.CASCADE,
        related_name="registro_asistencia",
    )
    voluntario = models.ForeignKey(
        Voluntario,
        on_delete=models.CASCADE,
        related_name="registros_asistencia",
    )
    estado = models.CharField(
        max_length=15,
        choices=EstadoAsistencia.choices,
        default=EstadoAsistencia.PRESENTE,
    )
    observacion = models.CharField(max_length=255, blank=True)
    registrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="asistencias_registradas",
    )
    fecha_registro = models.DateTimeField(default=timezone.now)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Registro de Asistencia"
        verbose_name_plural = "Registros de Asistencia"
        ordering = ["voluntario__fecha_ingreso", "voluntario__apellidos", "voluntario__nombres"]
        constraints = [
            models.UniqueConstraint(
                fields=["operativo", "voluntario"],
                name="unique_asistencia_voluntario_por_operativo",
            )
        ]

    def clean(self):
        super().clean()
        if self.asignacion_id and self.operativo_id and self.asignacion.operativo_id != self.operativo_id:
            raise ValidationError("La asignación indicada no pertenece a este operativo.")
        if self.asignacion_id and self.voluntario_id and self.asignacion.voluntario_id != self.voluntario_id:
            raise ValidationError("El voluntario no coincide con la asignación indicada.")

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.voluntario.nombre_completo} · {self.operativo.titulo} ({self.get_estado_display()})"


class CierreAdministrativoOperativo(models.Model):
    """Registro de cierre administrativo de un operativo."""

    class ResultadoCierre(models.TextChoices):
        FINALIZADO = "FINALIZADO", "Finalizado"
        CANCELADO = "CANCELADO", "Cancelado"

    operativo = models.OneToOneField(
        Operativo,
        on_delete=models.CASCADE,
        related_name="cierre_administrativo",
    )
    estado_cierre = models.CharField(
        max_length=15,
        choices=ResultadoCierre.choices,
        default=ResultadoCierre.FINALIZADO,
    )
    comentario_cierre = models.TextField()
    cerrado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="cierres_operativos",
    )
    fecha_cierre = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Cierre Administrativo de Operativo"
        verbose_name_plural = "Cierres Administrativos de Operativos"
        ordering = ["-fecha_cierre"]

    def __str__(self) -> str:
        return f"Cierre {self.operativo.titulo} ({self.get_estado_cierre_display()})"