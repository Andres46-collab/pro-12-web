"""
Configuración del Django Admin para el módulo 'field_ops' de PRO-12.
"""

from django.contrib import admin

from field_ops.models import CierreAdministrativoOperativo, RegistroAsistencia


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


@admin.register(CierreAdministrativoOperativo)
class CierreAdministrativoOperativoAdmin(admin.ModelAdmin):
    list_display = (
        "operativo",
        "estado_cierre",
        "cerrado_por",
        "fecha_cierre",
    )
    list_filter = ("estado_cierre",)
    search_fields = ("operativo__titulo", "comentario_cierre")