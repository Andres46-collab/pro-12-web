"""
Configuración del Django Admin para el módulo 'field_ops' de PRO-12.
"""

from django.contrib import admin

from field_ops.models import RegistroAsistencia


@admin.register(RegistroAsistencia)
class RegistroAsistenciaAdmin(admin.ModelAdmin):
    list_display = (
        "operativo",
        "voluntario",
        "estado",
        "registrado_por",
        "fecha_registro",
    )
    list_filter = ("estado", "operativo")
    search_fields = (
        "voluntario__rut",
        "voluntario__nombres",
        "voluntario__apellidos",
        "operativo__titulo",
    )