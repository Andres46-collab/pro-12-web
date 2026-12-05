"""
Configuración del panel administrativo para 'volunteers'.
Excluye campos cifrados en crudo para proteger datos sensibles.
"""

from django.contrib import admin

from volunteers.models import DocumentoVoluntario, Voluntario


@admin.register(Voluntario)
class VoluntarioAdmin(admin.ModelAdmin):
    list_display = (
        "rut",
        "nombre_completo",
        "especialidad",
        "comuna",
        "estado",
        "fecha_ingreso",
    )
    list_filter = ("estado", "comuna", "especialidad")
    search_fields = ("rut", "nombres", "apellidos", "email", "especialidad")
    ordering = ("apellidos", "nombres")
    readonly_fields = ("fecha_actualizacion",)
    exclude = ("telefono_cifrado", "contacto_emergencia_cifrado")


@admin.register(DocumentoVoluntario)
class DocumentoVoluntarioAdmin(admin.ModelAdmin):
    list_display = (
        "titulo",
        "voluntario",
        "tipo_documento",
        "estado",
        "fecha_vencimiento",
        "fecha_subida",
    )
    list_filter = ("estado", "tipo_documento", "fecha_vencimiento")
    search_fields = ("titulo", "voluntario__rut", "voluntario__nombres", "voluntario__apellidos")
    ordering = ("-fecha_subida",)
    readonly_fields = ("fecha_subida",)