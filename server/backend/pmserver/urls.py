from django.contrib import admin
from django.urls import path

from .health import healthz
from .home import home

urlpatterns = [
    path('', home, name='home'),
    path('healthz', healthz, name='healthz'),
    path('admin/', admin.site.urls),
]
