from django.urls import path
from . import views

urlpatterns = [
    path('', views.control_terreno, name='control_terreno'),
]