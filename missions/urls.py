"""
Rutas del módulo 'missions' de PRO-12.
"""

from django.urls import path

from missions import views

app_name = "missions"

urlpatterns = [
    path("", views.lista_operativos_view, name="lista"),
    path("nuevo/", views.crear_operativo_view, name="crear"),
    path("<int:pk>/", views.detalle_operativo_view, name="detalle"),
    path("<int:pk>/convocar-filtro/", views.convocar_por_filtro_view, name="convocar_filtro"),
    path("asignaciones/<int:asignacion_id>/estado/", views.actualizar_asignacion_view, name="actualizar_asignacion"),
]