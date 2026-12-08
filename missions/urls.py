"""
Rutas del módulo 'missions' de PRO-12.
"""

from django.urls import path

from missions import views

app_name = "missions"

urlpatterns = [
    path("", views.lista_operativos_view, name="lista"),
    path("solicitar-ayuda/", views.solicitar_ayuda_view, name="solicitar_ayuda"),
    path("solicitudes/<int:solicitud_id>/", views.detalle_solicitud_view, name="detalle_solicitud"),
    path("nuevo/", views.crear_operativo_view, name="crear"),
    path("<int:pk>/", views.detalle_operativo_view, name="detalle"),
    path("<int:pk>/editar/", views.editar_operativo_view, name="editar"),
    path("<int:pk>/convocar-filtro/", views.convocar_por_filtro_view, name="convocar_filtro"),
    path("asignaciones/<int:asignacion_id>/estado/", views.actualizar_asignacion_view, name="actualizar_asignacion"),
    path("asignaciones/<int:asignacion_id>/responder/", views.responder_convocatoria_view, name="responder_convocatoria"),
]