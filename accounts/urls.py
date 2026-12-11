from django.urls import path

from accounts import views

app_name = "accounts"

urlpatterns = [
    path("login/", views.login_view, name="login"),
    path("mfa/", views.mfa_verify_view, name="mfa_verify"),
    path("mfa/setup/", views.mfa_setup_view, name="mfa_setup"),
    path("mfa/recuperar/", views.mfa_recuperar_correo_view, name="mfa_recuperar"),
    path("perfil-gestion/", views.perfil_gestion_view, name="perfil_gestion"),
    path("baja-datos/", views.solicitar_baja_datos_view, name="solicitar_baja_datos"),
    path("logout/", views.logout_view, name="logout"),
]