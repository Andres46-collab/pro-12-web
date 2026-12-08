"""
Configuración del Django Admin para el módulo 'volunteers' de PRO-12.
"""

from django.contrib import admin

from volunteers.models import CategoriaDocumento, DocumentoVoluntario, Voluntario


@admin.register(CategoriaDocumento)
class CategoriaDocumentoAdmin(admin.ModelAdmin):
    list_display = ("nombre", "activa", "fecha_creacion")
    list_filter = ("activa",)
    search_fields = ("nombre",)


class DocumentoVoluntarioInline(admin.TabularInline):
    model = DocumentoVoluntario
    extra = 0
    fields = ("titulo", "tipo_documento", "estado", "fecha_vencimiento", "archivo")
    readonly_fields = ("fecha_subida",)


@admin.register(Voluntario)
class VoluntarioAdmin(admin.ModelAdmin):
    list_display = (
        "rut",
        "nombre_completo",
        "especialidad",
        "comuna",
        "estado",
        "disponible_para_convocatoria",
        "tiene_documentacion_vigente",
    )
    list_filter = ("estado", "disponible_para_convocatoria", "comuna")
    search_fields = ("rut", "nombres", "apellidos", "especialidad", "email")
    inlines = [DocumentoVoluntarioInline]


@admin.register(DocumentoVoluntario)
class DocumentoVoluntarioAdmin(admin.ModelAdmin):
    list_display = (
        "titulo",
        "voluntario",
        "tipo_documento",
        "estado",
        "fecha_vencimiento",
        "revisado_por",
    )
    list_filter = ("estado", "tipo_documento")
    search_fields = ("titulo", "voluntario__rut", "voluntario__nombres", "voluntario__apellidos")