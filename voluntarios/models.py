from django.db import models

class Voluntario(models.Model):
    ESTADOS_DOC = [
        ('PENDIENTE', 'Pendiente de revisión'),
        ('APROBADO', 'Aprobado'),
        ('RECHAZADO', 'Rechazado'),
    ]

    rut = models.CharField(max_length=12, unique=True)
    nombre_completo = models.CharField(max_length=150)
    correo = models.EmailField()
    telefono = models.CharField(max_length=20)
    especialidad = models.CharField(max_length=100)
    estado_documentos = models.CharField(max_length=15, choices=ESTADOS_DOC, default='PENDIENTE')
    fecha_registro = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.nombre_completo} ({self.rut})"