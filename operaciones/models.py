from django.db import models
from voluntarios.models import Voluntario

class Emergencia(models.Model):
    titulo = models.CharField(max_length=150)
    ubicacion = models.CharField(max_length=200)
    descripcion = models.TextField()
    cupos_totales = models.PositiveIntegerField(default=10)
    activa = models.BooleanField(default=True)
    fecha_creacion = models.DateTimeField(auto_now_add=True)

    def cupos_ocupados(self):
        return self.asignaciones.filter(estado='ASIGNADO').count()

    def cupos_disponibles(self):
        return max(0, self.cupos_totales - self.cupos_ocupados())

    def __str__(self):
        return f"{self.titulo} - {self.ubicacion}"

class AsignacionCupo(models.Model):
    ESTADOS = [
        ('ASIGNADO', 'Cupo Asignado (FIFO)'),
        ('ESPERA', 'Lista de Espera'),
    ]

    emergencia = models.ForeignKey(Emergencia, on_delete=models.CASCADE, related_name='asignaciones')
    voluntario = models.ForeignKey(Voluntario, on_delete=models.CASCADE)
    estado = models.CharField(max_length=15, choices=ESTADOS, default='ASIGNADO')
    fecha_postulacion = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['fecha_postulacion']
        unique_together = ('emergencia', 'voluntario')

    def __str__(self):
        return f"{self.voluntario.nombre_completo} -> {self.emergencia.titulo} ({self.estado})"