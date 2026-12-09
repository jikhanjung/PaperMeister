from django.contrib import admin
from django.urls import include, path

from assistant import mcp
from library import web

from .health import healthz
from .home import home

urlpatterns = [
    path('', home, name='home'),
    path('healthz', healthz, name='healthz'),
    path('sign-in', web.sign_in, name='sign-in'),
    path('sign-out', web.sign_out, name='sign-out'),
    path('api/v1/', include('library.urls')),
    path('mcp', mcp.endpoint, name='mcp'),
    path('', include('library.web_urls')),
    path('admin/', admin.site.urls),
]
