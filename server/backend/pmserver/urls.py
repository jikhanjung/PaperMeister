from django.contrib import admin
from django.urls import include, path
from django.views.i18n import set_language

from assistant import chat, mcp
from library import web

from . import admin_gate
from .health import healthz
from .home import home

urlpatterns = [
    path('', home, name='home'),
    path('healthz', healthz, name='healthz'),
    path('lang', set_language, name='set-language'),
    path('sign-in', web.sign_in, name='sign-in'),
    path('sign-out', web.sign_out, name='sign-out'),
    path('admin-unlock', admin_gate.unlock, name='admin-unlock'),
    path('admin-lock', admin_gate.lock, name='admin-lock'),
    path('api/v1/', include('library.urls')),
    path('mcp', mcp.endpoint, name='mcp'),
    path('ask', chat.page, name='ask'),
    path('ask/send', chat.send, name='ask-send'),
    path('ask/turn/<int:pk>', chat.turn_status, name='ask-turn'),
    path('ask/turn/<int:pk>/cancel', chat.cancel, name='ask-cancel'),
    path('ask/c/<int:pk>/delete', chat.delete, name='ask-delete'),
    path('ask/turn/<int:pk>/undo', chat.undo, name='ask-undo'),
    path('wiki/chat', chat.wiki_page, name='wiki-chat'),
    path('wiki/', include('wiki.urls')),
    path('', include('library.web_urls')),
    path('admin/', admin.site.urls),
]
