"""
Rutas del módulo 'field_ops' de PRO-12.
"""

from django.urls import path

from field_ops import views

app_name = "field_ops"

urlpatterns = [
    path("operativos/<int:operativo_id>/asistencia/", views.pasar_asistencia_view, name="asistencia"),
    path("operativos/<int:operativo_id>/reporte-asistencia/", views.reporte_asistencia_view, name="reporte_asistencia"),
    path("operativos/<int:operativo_id>/cerrar/", views.cerrar_operativo_administrativo_view, name="cerrar_operativo"),
]