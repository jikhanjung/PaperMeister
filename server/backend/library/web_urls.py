from django.urls import path

from . import pages, users

urlpatterns = [
    path('library', pages.library, name='web-library'),
    path('search', pages.search_page, name='web-search'),
    path('upload', pages.upload, name='web-upload'),
    path('d/<str:sha256>', pages.document, name='web-document'),
    path('d/<str:sha256>/pdf', pages.document_pdf, name='web-pdf'),
    path('d/<str:sha256>/fig/<int:page>/<int:x0>/<int:y0>/<int:x1>/<int:y1>', pages.document_figure,
         name='web-figure'),
    path('status', pages.status, name='web-status'),
    path('users', users.users, name='web-users'),
    path('users/add', users.add, name='web-users-add'),
    path('users/<int:pk>', users.change, name='web-users-change'),
    path('status/pause', pages.status_pause, name='web-status-pause'),
    path('status/retry/<int:run_id>', pages.status_retry, name='web-status-retry'),
    path('robots.txt', pages.robots),
]
