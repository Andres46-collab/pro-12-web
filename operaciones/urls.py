from django.urls import path
from . import views

urlpatterns = [
    path('', views.panel_operaciones, name='panel_operaciones'),
]