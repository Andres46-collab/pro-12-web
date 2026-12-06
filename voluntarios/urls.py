from django.urls import path
from . import views

urlpatterns = [
    path('', views.lista_voluntarios, name='lista_voluntarios'),
]