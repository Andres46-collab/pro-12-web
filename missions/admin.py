"""
Configuración del panel administrativo para 'missions'.
"""

from django.contrib import admin

from missions.models import AsignacionOperativo, Operativo


class AsignacionOperativoInline(admin.TabularInline):
    model = AsignacionOperativo
    extra = 0


@admin.register(Operativo)
class OperativoAdmin(admin.ModelAdmin):
    list_display = (
        "titulo",
        "tipo",
        "comuna",
        "fecha_inicio",
        "cupo_voluntarios",
        "estado",
    )
    list_filter = ("tipo", "estado", "comuna")
    search_fields = ("titulo", "comuna", "direccion_o_sector")
    ordering = ("-fecha_inicio",)
    inlines = [AsignacionOperativoInline]


@admin.register(AsignacionOperativo)
class AsignacionOperativoAdmin(admin.ModelAdmin):
    list_display = (
        "voluntario",
        "operativo",
        "rol_en_operativo",
        "estado",
        "fecha_asignacion",
    )
    list_filter = ("estado", "operativo__estado")
    search_fields = ("voluntario__rut", "voluntario__nombres", "voluntario__apellidos", "operativo__titulo")
    ordering = ("-fecha_asignacion",)