from django.conf import settings
from django.contrib import admin
from django.urls import include, path, re_path

from .media import serve_media

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("exams.urls")),
]

if not getattr(settings, "USE_S3", False):
    prefix = settings.MEDIA_URL.lstrip("/")
    urlpatterns += [
        re_path(rf"^{prefix}(?P<path>.*)$", serve_media, name="media"),
    ]
