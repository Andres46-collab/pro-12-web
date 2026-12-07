from django.contrib import admin
from .models import Voluntario


@admin.register(Voluntario)
class VoluntarioAdmin(admin.ModelAdmin):
    list_display = ('rut', 'nombre_completo', 'especialidad', 'estado_documentos', 'fecha_registro')
    list_filter = ('estado_documentos', 'especialidad')
    search_fields = ('rut', 'nombre_completo', 'correo')