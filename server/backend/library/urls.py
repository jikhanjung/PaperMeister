from django.urls import path

from . import api

urlpatterns = [
    path('me', api.MeView.as_view(), name='api-me'),
    path('sync-client', api.SyncClientView.as_view(), name='api-sync-client'),
    path('sync-client/<str:version>/installer', api.SyncClientInstallerView.as_view(), name='api-sync-installer'),
    path('blobs/lookup', api.BlobLookupView.as_view(), name='api-blob-lookup'),
    path('blobs/<str:sha256>', api.BlobView.as_view(), name='api-blob'),
    path('uploads', api.UploadView.as_view(), name='api-uploads'),
    path('sources', api.SourceListView.as_view(), name='api-sources'),
    path('sources/<int:source_id>/snapshot', api.SnapshotView.as_view(), name='api-snapshot'),
    path('sources/<int:source_id>/status', api.SourceStatusView.as_view(), name='api-source-status'),
    path('collections', api.CollectionListView.as_view(), name='api-collections'),
    path('documents', api.DocumentListView.as_view(), name='api-documents'),
    path('search', api.SearchView.as_view(), name='api-search'),
    path('documents/<str:sha256>', api.DocumentDetailView.as_view(), name='api-document'),
    path('documents/<str:sha256>/references', api.DocumentReferencesView.as_view(), name='api-document-refs'),
    path('documents/<str:sha256>/figures', api.DocumentFiguresView.as_view(), name='api-document-figs'),
    path('documents/<str:sha256>/results', api.DocumentResultsView.as_view(), name='api-document-results'),
    path('results/wanted', api.ResultsWantedView.as_view(), name='api-results-wanted'),
]
