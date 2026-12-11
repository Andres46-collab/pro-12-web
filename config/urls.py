from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("core.urls")),
    path("accounts/", include("accounts.urls")),
    path("missions/", include("missions.urls")),
    path("volunteers/", include("volunteers.urls")),
    path("field-ops/", include("field_ops.urls")),
]