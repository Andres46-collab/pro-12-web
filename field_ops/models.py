from django.db import models
from operaciones.models import AsignacionCupo

class RegistroAsistencia(models.Model):
    asignacion = models.OneToOneField(AsignacionCupo, on_delete=models.CASCADE, related_name='asistencia')
    presente = models.BooleanField(default=False)
    hora_checkin = models.DateTimeField(auto_now=True)
    observaciones = models.CharField(max_length=250, blank=True)

    def __str__(self):
        estado = "Presente" if self.presente else "Ausente"
        return f"{self.asignacion.voluntario.nombre_completo} - {estado}"