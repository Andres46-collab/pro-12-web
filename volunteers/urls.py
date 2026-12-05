"""
Rutas del módulo 'volunteers' de PRO-12.
"""
"""
Rutas del módulo 'volunteers' de PRO-12.
"""

from django.urls import path

from volunteers import views

app_name = "volunteers"

urlpatterns = [
    path("", views.lista_voluntarios_view, name="lista"),
    path("nuevo/", views.crear_voluntario_view, name="crear"),
    path("<int:pk>/", views.detalle_voluntario_view, name="detalle"),
    path("<int:pk>/editar/", views.editar_voluntario_view, name="editar"),
    path("<int:pk>/documentos/subir/", views.subir_documento_view, name="subir_documento"),
    path("documentos/<int:doc_id>/revisar/", views.revisar_documento_view, name="revisar_documento"),
    path("documentos/<int:doc_id>/descargar/", views.descargar_documento_view, name="descargar_documento"),
]