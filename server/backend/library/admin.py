from django.contrib import admin

from .models import Collection, Document, Item, ItemCollection, ItemFile, Source


class ItemFileInline(admin.TabularInline):
    model = ItemFile
    extra = 0
    raw_id_fields = ['document']
    fields = ['key', 'filename', 'sha256', 'size', 'document']


@admin.register(Document)
class DocumentAdmin(admin.ModelAdmin):
    list_display = ['title', 'year', 'sha256', 'page_count', 'size', 'ocr_state', 'created_at']
    list_filter = ['ocr_state', 'info_state', 'encrypted', 'display_source']
    search_fields = ['sha256', 'md5', 'title', 'authors', 'doi']
    readonly_fields = ['sha256', 'md5', 'size', 'page_count', 'encrypted', 'first_uploader', 'created_at']


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ['name', 'user', 'kind', 'external_id', 'last_snapshot_at']
    list_filter = ['kind']


@admin.register(Collection)
class CollectionAdmin(admin.ModelAdmin):
    list_display = ['name', 'source', 'key', 'parent']
    raw_id_fields = ['parent']


@admin.register(Item)
class ItemAdmin(admin.ModelAdmin):
    list_display = ['title', 'source', 'year', 'item_type', 'trashed', 'removed_at']
    list_filter = ['trashed', 'source__kind']
    search_fields = ['key', 'title', 'doi']
    inlines = [ItemFileInline]


admin.site.register(ItemCollection)
admin.site.site_header = 'PaperMeister Server'
