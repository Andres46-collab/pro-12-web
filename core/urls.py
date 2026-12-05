"""
Rutas transversales del módulo 'core' de PRO-12.
"""

from django.urls import path

from core import views

app_name = "core"

urlpatterns = [
    path("auditoria/", views.auditoria_lista_view, name="auditoria"),
]