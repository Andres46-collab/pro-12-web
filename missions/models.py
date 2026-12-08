"""
Modelos de dominio para el módulo 'missions' de PRO-12.
"""

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from core.geo import CHOICES_COMUNAS
from volunteers.models import Voluntario


class Operativo(models.Model):
    """Operativo o emergencia coordinada por PRO-12."""

    class TipoOperativo(models.TextChoices):
        EMERGENCIA = "EMERGENCIA", "Emergencia"
        PREVENTIVO = "PREVENTIVO", "Operativo Preventivo"
        APOYO_COMUNITARIO = "APOYO_COMUNITARIO", "Apoyo Comunitario"
        CAPACITACION = "CAPACITACION", "Capacitación / Simulacro"

    class EstadoOperativo(models.TextChoices):
        PLANIFICADO = "PLANIFICADO", "Planificado"
        EN_CURSO = "EN_CURSO", "En curso"
        FINALIZADO = "FINALIZADO", "Finalizado"
        CANCELADO = "CANCELADO", "Cancelado"

    titulo = models.CharField(max_length=160)
    tipo = models.CharField(
        max_length=25,
        choices=TipoOperativo.choices,
        default=TipoOperativo.EMERGENCIA,
    )
    comuna = models.CharField(max_length=100, choices=CHOICES_COMUNAS)
    direccion_o_sector = models.CharField(max_length=200, blank=True)
    radio_maximo_km = models.PositiveIntegerField(
        default=15,
        help_text="Rango máximo en kilómetros desde la comuna del operativo para filtrar convocatoria.",
    )
    fecha_inicio = models.DateTimeField()
    fecha_termino = models.DateTimeField(null=True, blank=True)
    cupo_voluntarios = models.PositiveIntegerField(default=10)
    estado = models.CharField(
        max_length=15,
        choices=EstadoOperativo.choices,
        default=EstadoOperativo.PLANIFICADO,
    )
    descripcion = models.TextField(blank=True)
    creado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="operativos_creados",
    )
    fecha_creacion = models.DateTimeField(auto_now_add=True)
    fecha_actualizacion = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Operativo"
        verbose_name_plural = "Operativos"
        ordering = ["-fecha_inicio"]

    def clean(self):
        super().clean()
        if self.fecha_termino and self.fecha_inicio and self.fecha_termino < self.fecha_inicio:
            raise ValidationError(
                {"fecha_termino": "La fecha de término no puede ser anterior a la fecha de inicio."}
            )
        if self.cupo_voluntarios < 1:
            raise ValidationError({"cupo_voluntarios": "El cupo debe ser de al menos 1 voluntario."})

    @property
    def cupos_ocupados(self) -> int:
        """
        En flujo FIFO de convocatoria, los cupos reservados corresponden a los
        voluntarios que confirmaron (CONFIRMADO) o asistieron (ASISTIO).
        """
        return self.asignaciones.filter(
            estado__in=[
                AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
                AsignacionOperativo.EstadoAsignacion.ASISTIO,
            ]
        ).count()

    @property
    def cupos_disponibles(self) -> int:
        return max(0, self.cupo_voluntarios - self.cupos_ocupados)

    def __str__(self) -> str:
        return f"{self.titulo} ({self.comuna} - {self.get_estado_display()})"


class AsignacionOperativo(models.Model):
    """Asignación y convocatoria de un voluntario habilitado a un operativo."""

    class EstadoAsignacion(models.TextChoices):
        CONVOCADO = "CONVOCADO", "Convocado"
        CONFIRMADO = "CONFIRMADO", "Confirmado"
        ASISTIO = "ASISTIO", "Asistió"
        BAJA = "BAJA", "Rechazada / Baja"

    operativo = models.ForeignKey(
        Operativo,
        on_delete=models.CASCADE,
        related_name="asignaciones",
    )
    voluntario = models.ForeignKey(
        Voluntario,
        on_delete=models.CASCADE,
        related_name="asignaciones_operativos",
    )
    rol_en_operativo = models.CharField(
        max_length=100,
        blank=True,
        help_text="Ej. Comunicaciones, Primeros auxilios, Logística, Enlace.",
    )
    distancia_estimada_km = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
    )
    correo_convocatoria_enviado = models.BooleanField(default=False)
    estado = models.CharField(
        max_length=15,
        choices=EstadoAsignacion.choices,
        default=EstadoAsignacion.CONVOCADO,
    )
    observaciones = models.CharField(max_length=255, blank=True)
    asignado_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="asignaciones_realizadas",
    )
    fecha_asignacion = models.DateTimeField(default=timezone.now)
    fecha_respuesta = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Asignación a Operativo"
        verbose_name_plural = "Asignaciones a Operativos"
        ordering = ["fecha_asignacion", "distancia_estimada_km"]
        constraints = [
            models.UniqueConstraint(
                fields=["operativo", "voluntario"],
                name="unique_voluntario_por_operativo",
            )
        ]

    def clean(self):
        super().clean()
        reserva_cupo = self.estado in {
            self.EstadoAsignacion.CONFIRMADO,
            self.EstadoAsignacion.ASISTIO,
        }
        if self.voluntario_id and self.estado != self.EstadoAsignacion.BAJA:
            if self.voluntario.estado != Voluntario.Estado.ACTIVO:
                raise ValidationError(
                    {
                        "voluntario": (
                            f"El voluntario {self.voluntario.nombre_completo} está en estado "
                            f"{self.voluntario.get_estado_display()} y no puede participar."
                        )
                    }
                )
            if not self.voluntario.disponible_para_convocatoria:
                raise ValidationError(
                    {
                        "voluntario": (
                            f"El voluntario {self.voluntario.nombre_completo} no tiene disponibilidad declarada."
                        )
                    }
                )
            if not self.voluntario.tiene_documentacion_vigente:
                raise ValidationError(
                    {
                        "voluntario": (
                            f"El voluntario {self.voluntario.nombre_completo} no cuenta con "
                            "documentación aprobada y vigente (condición obligatoria de convocatoria)."
                        )
                    }
                )

        if self.operativo_id and reserva_cupo:
            qs_confirmados = self.operativo.asignaciones.filter(
                estado__in=[
                    self.EstadoAsignacion.CONFIRMADO,
                    self.EstadoAsignacion.ASISTIO,
                ]
            )
            if self.pk:
                qs_confirmados = qs_confirmados.exclude(pk=self.pk)
            if qs_confirmados.count() >= self.operativo.cupo_voluntarios:
                raise ValidationError(
                    {"operativo": "El operativo ya completó todos sus cupos disponibles por orden FIFO."}
                )

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self) -> str:
        return f"{self.voluntario.nombre_completo} -> {self.operativo.titulo} ({self.get_estado_display()})"


class SolicitudAyuda(models.Model):
    """Solicitud de ayuda comunitaria enviada desde el formulario público."""

    class EstadoSolicitud(models.TextChoices):
        NUEVA = "NUEVA", "Nueva"
        EN_REVISION = "EN_REVISION", "En revisión"
        ATENDIDA = "ATENDIDA", "Atendida"
        DESCARTADA = "DESCARTADA", "Descartada"

    nombre_solicitante = models.CharField(max_length=140)
    telefono = models.CharField(max_length=40)
    correo = models.EmailField(blank=True)
    comuna = models.CharField(max_length=100, choices=CHOICES_COMUNAS)
    direccion_o_sector = models.CharField(max_length=200)
    tipo_ayuda = models.CharField(max_length=120)
    detalle = models.TextField()
    estado = models.CharField(
        max_length=15,
        choices=EstadoSolicitud.choices,
        default=EstadoSolicitud.NUEVA,
    )
    motivo_respuesta = models.TextField(blank=True)
    respuesta_enviada = models.BooleanField(default=False)
    resuelta_por = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="solicitudes_resueltas",
    )
    fecha_resolucion = models.DateTimeField(null=True, blank=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Solicitud de Ayuda"
        verbose_name_plural = "Solicitudes de Ayuda"
        ordering = ["-fecha_creacion"]

    def __str__(self) -> str:
        return f"{self.nombre_solicitante} · {self.comuna} ({self.get_estado_display()})"