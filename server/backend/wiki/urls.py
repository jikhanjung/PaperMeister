from django.urls import path

from . import views

urlpatterns = [
    path('', views.index, name='wiki-index'),
    path('search', views.search, name='wiki-search'),
    path('kind/<str:directory>', views.kind, name='wiki-kind'),
    path('history/<path:page>', views.history, name='wiki-history'),
    path('change/<str:commit>', views.change, name='wiki-change'),
    path('p/<path:page>', views.page, name='wiki-page'),
]
