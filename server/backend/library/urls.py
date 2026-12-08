from django.urls import path

from . import api

urlpatterns = [
    path('me', api.MeView.as_view(), name='api-me'),
    path('blobs/lookup', api.BlobLookupView.as_view(), name='api-blob-lookup'),
    path('blobs/<str:sha256>', api.BlobView.as_view(), name='api-blob'),
    path('uploads', api.UploadView.as_view(), name='api-uploads'),
    path('documents', api.DocumentListView.as_view(), name='api-documents'),
    path('documents/<str:sha256>', api.DocumentDetailView.as_view(), name='api-document'),
]
