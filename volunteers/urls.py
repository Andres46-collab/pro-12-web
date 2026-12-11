}"""
Rutas del módulo 'volunteers' de PRO-12.
"""

from django.urls import path

from volunteers import views

app_name = "volunteers"

urlpatterns = [
    path("", views.lista_voluntarios_view, name="lista"),
    path("nuevo/", views.crear_voluntario_view, name="crear"),
    path("inscribirse/", views.inscribirse_voluntario_view, name="inscribirse"),
    path("mi-portal/", views.mi_portal_voluntario_view, name="mi_portal"),
    path("mi-portal/cambiar-password/", views.cambiar_password_portal_view, name="portal_cambiar_password"),
    path("mi-portal/disponibilidad/", views.actualizar_disponibilidad_portal_view, name="portal_disponibilidad"),
    path("mi-portal/documentos/subir/", views.subir_documento_portal_view, name="portal_subir_documento"),
    path("mi-portal/documentos/<int:doc_id>/editar/", views.editar_documento_portal_view, name="portal_editar_documento"),
    path("mi-portal/documentos/<int:doc_id>/eliminar/", views.eliminar_documento_portal_view, name="portal_eliminar_documento"),
    path("<int:pk>/", views.detalle_voluntario_view, name="detalle"),
    path("<int:pk>/editar/", views.editar_voluntario_view, name="editar"),
    path("<int:pk>/restablecer-clave/", views.restablecer_clave_voluntario_view, name="restablecer_clave"),
    path("<int:pk>/disponibilidad/", views.actualizar_disponibilidad_view, name="actualizar_disponibilidad"),
    path("<int:pk>/eliminar/", views.eliminar_voluntario_admin_view, name="eliminar"),
    path("<int:pk>/documentos/subir/", views.subir_documento_view, name="subir_documento"),
    path("documentos/<int:doc_id>/revisar/", views.revisar_documento_view, name="revisar_documento"),
    path("documentos/<int:doc_id>/descargar/", views.descargar_documento_view, name="descargar_documento"),
]