"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""

# config/urls.py — Mapa de rutas URL del sistema PRO-12 (en español)
# Conecta cada dirección web con las vistas en español de cuentas, voluntarios, operaciones y terreno.
from django.contrib import admin
from django.urls import path
from cuentas import vistas as vistas_cuentas
from voluntarios import vistas as vistas_voluntarios
from operaciones import vistas as vistas_operaciones
from operaciones_terreno import vistas as vistas_terreno

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", vistas_operaciones.inicio, name="inicio"),
path("iniciar-sesion/", vistas_cuentas.iniciar_sesion, name="iniciar_sesion"),
path("cerrar-sesion/", vistas_cuentas.cerrar_sesion, name="cerrar_sesion"),
    path("registro/", vistas_cuentas.registro_voluntario, name="registro_voluntario"),
    path("solicitar-ayuda/", vistas_operaciones.solicitud_publica, name="solicitud_publica"),
    path("perfil/horarios/", vistas_voluntarios.perfil_disponibilidad, name="perfil_disponibilidad"),
    path("convocatorias/<int:op_id>/", vistas_operaciones.detalle_convocatoria, name="detalle_convocatoria"),
    path("coordinacion/ops/", vistas_operaciones.coordinacion_operaciones, name="coordinacion_operaciones"),
path("terreno/asist/<int:op_id>/", vistas_terreno.asistencia_terreno, name="asistencia_terreno"),
]
