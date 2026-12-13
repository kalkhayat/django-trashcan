from django.apps import apps
from django.contrib import admin
from django.contrib.contenttypes.admin import GenericTabularInline
from django.utils.html import format_html

from shop import models as m


def thumbnail(field):
    def show(self, obj):
        file = getattr(obj, field)
        if not file:
            return "—"
        return format_html('<img src="{}" style="height:40px">', file.url)

    show.short_description = field
    return show


class AttachmentInline(GenericTabularInline):
    model = m.Attachment
    extra = 0


class DetailInline(admin.StackedInline):
    model = m.ProductDetail


class ImageInline(admin.TabularInline):
    model = m.ProductImage
    extra = 0
    readonly_fields = ["width", "height", "preview"]
    preview = thumbnail("image")


class SupplyInline(admin.TabularInline):
    model = m.Supply
    extra = 0


class ReviewInline(admin.TabularInline):
    model = m.Review
    extra = 0


@admin.register(m.Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ["name", "slug", "logo_preview", "website"]
    prepopulated_fields = {"slug": ["name"]}
    inlines = [AttachmentInline]
    logo_preview = thumbnail("logo")


@admin.register(m.Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ["name", "parent"]


@admin.register(m.Product, m.FeaturedProduct)
class ProductAdmin(admin.ModelAdmin):
    list_display = ["name", "brand", "category", "warehouse", "price", "in_stock"]
    list_filter = ["brand", "category", "in_stock"]
    search_fields = ["name", "sku", "slug"]
    prepopulated_fields = {"slug": ["name"]}
    filter_horizontal = ["tags"]
    inlines = [DetailInline, ImageInline, SupplyInline, ReviewInline, AttachmentInline]


@admin.register(m.DigitalProduct)
class DigitalProductAdmin(ProductAdmin):
    list_display = ["name", "brand", "download", "licence_key"]


@admin.register(m.ProductImage)
class ProductImageAdmin(admin.ModelAdmin):
    list_display = ["__str__", "product", "position", "width", "height", "preview"]
    preview = thumbnail("image")


@admin.register(m.Banner)
class BannerAdmin(admin.ModelAdmin):
    list_display = ["title", "category", "preview"]
    preview = thumbnail("image")


@admin.register(m.Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ["user", "phone", "national_id", "preview"]
    preview = thumbnail("avatar")


class OrderLineInline(admin.TabularInline):
    model = m.OrderLine
    extra = 0
    readonly_fields = ["total"]


@admin.register(m.Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ["__str__", "customer", "status", "placed_at"]
    inlines = [OrderLineInline]


@admin.register(m.FieldZoo)
class FieldZooAdmin(admin.ModelAdmin):
    list_display = ["label", "integer", "decimal", "flag", "colour", "datetime", "generated"]
    readonly_fields = ["db_defaulted", "generated"]


class ArchiveNoteInline(admin.TabularInline):
    model = m.ArchiveNote
    extra = 0


@admin.register(m.ArchiveEntry)
class ArchiveEntryAdmin(admin.ModelAdmin):
    """Lives in the "archive" database (project/routers.py)."""

    inlines = [ArchiveNoteInline]


# Everything else, plainly.
for model in apps.get_app_config("shop").get_models():
    if not admin.site.is_registered(model):
        admin.site.register(model)
