from django.contrib import admin
from .models import Emergencia, AsignacionCupo

@admin.register(Emergencia)
class EmergenciaAdmin(admin.ModelAdmin):
    list_display = ('titulo', 'ubicacion', 'cupos_totales', 'activa', 'fecha_creacion')

@admin.register(AsignacionCupo)
class AsignacionCupoAdmin(admin.ModelAdmin):
    list_display = ('emergencia', 'voluntario', 'estado', 'fecha_postulacion')