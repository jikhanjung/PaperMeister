from django.urls import path

from . import downloads, items, pages, server_collections, users

urlpatterns = [
    path('library', pages.library, name='web-library'),
    path('search', pages.search_page, name='web-search'),
    path('upload', pages.upload, name='web-upload'),
    path('download', downloads.page, name='web-download'),
    path('download/sync.zip', downloads.sync_zip, name='web-download-sync'),
    path('download/windows/<str:name>', downloads.windows_file, name='web-download-windows'),
    path('d/<str:sha256>', pages.document, name='web-document'),
    path('d/<str:sha256>/pdf', pages.document_pdf, name='web-pdf'),
    path('d/<str:sha256>/fig/<int:page>/<int:x0>/<int:y0>/<int:x1>/<int:y1>', pages.document_figure,
         name='web-figure'),
    path('status', pages.status, name='web-status'),
    path('users', users.users, name='web-users'),
    path('items/<int:pk>/bibliography', items.bibliography, name='web-item-bibliography'),
    path('collections/new', server_collections.create, name='web-collection-new'),
    path('collections/add', server_collections.add, name='web-collection-add'),
    path('collections/<int:pk>/rename', server_collections.rename, name='web-collection-rename'),
    path('collections/<int:pk>/move', server_collections.move, name='web-collection-move'),
    path('collections/<int:pk>/delete', server_collections.delete, name='web-collection-delete'),
    path('collections/<int:pk>/remove', server_collections.remove, name='web-collection-remove'),
    path('collections/<int:pk>/copy', server_collections.copy, name='web-collection-copy'),
    path('collections/<int:pk>/private', pages.collection_private, name='web-collection-private'),
    path('users/add', users.add, name='web-users-add'),
    path('users/groups/add', users.group_add, name='web-groups-add'),
    path('users/groups/<int:pk>/delete', users.group_delete, name='web-groups-delete'),
    path('users/<int:pk>', users.change, name='web-users-change'),
    path('status/pause', pages.status_pause, name='web-status-pause'),
    path('status/retry/<int:run_id>', pages.status_retry, name='web-status-retry'),
    path('robots.txt', pages.robots),
]
