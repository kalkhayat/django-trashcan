"""A small shop with every shape of data a delete can meet.

Relations, by what a delete of the target does to them:
    CASCADE      Product.brand, ProductImage.product, Review.product, Category.parent ...
    SET_NULL     Product.category, Wishlist.product, Review.author, SlugLink.product
    SET_DEFAULT  Banner.category (to the "Uncategorised" category)
    PROTECT      Product.warehouse: a warehouse with products cannot be deleted
    RESTRICT     OrderLine.product: only deleted with its order
    one-to-one   ProductDetail.product (its primary key), Customer.user
    many-to-many Product.tags (auto table), Product.suppliers (through Supply)
    generic      Attachment, to any model (object_id is text: Product has a UUID pk)
    to_field     SlugLink.product points to Product.slug
    inheritance  DigitalProduct(Product), multi-table; FeaturedProduct, a proxy
    DB_*         Folder / DbFile / DbShortcut, database-level on_delete (Django 6.1+)

FieldZoo holds one field of every built-in type. PageView is excluded from the trash.
"""

import datetime as dt
import uuid

from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models
from django.db.models.functions import Lower


class Attachment(models.Model):
    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.CharField(max_length=64)
    target = GenericForeignKey("content_type", "object_id")
    file = models.FileField(upload_to="attachments/")
    note = models.CharField(max_length=200, blank=True)

    def __str__(self):
        return self.note or self.file.name


class Timestamped(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Brand(Timestamped):
    name = models.CharField(max_length=100)
    slug = models.SlugField(unique=True)
    logo = models.ImageField(upload_to="brands/", blank=True)
    website = models.URLField(blank=True)
    attachments = GenericRelation(Attachment)

    def __str__(self):
        return self.name


class Category(models.Model):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey(
        "self", on_delete=models.CASCADE, null=True, blank=True, related_name="children"
    )

    class Meta:
        verbose_name_plural = "categories"
        constraints = [
            models.UniqueConstraint(Lower("name"), "parent", name="unique_category_name")
        ]

    def __str__(self):
        return self.name


def uncategorised():
    return Category.objects.get_or_create(name="Uncategorised", parent=None)[0].pk


class Tag(models.Model):
    name = models.CharField(max_length=50, unique=True)

    def __str__(self):
        return self.name


class Warehouse(models.Model):
    name = models.CharField(max_length=100)
    city = models.CharField(max_length=100, blank=True)

    def __str__(self):
        return self.name


class Supplier(models.Model):
    """A text primary key."""

    code = models.CharField(max_length=20, primary_key=True)
    name = models.CharField(max_length=100)

    def __str__(self):
        return f"{self.code} {self.name}"


class Product(Timestamped):
    """A UUID primary key."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    brand = models.ForeignKey(Brand, on_delete=models.CASCADE, related_name="products")
    category = models.ForeignKey(
        Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="products"
    )
    warehouse = models.ForeignKey(
        Warehouse, on_delete=models.PROTECT, null=True, blank=True, related_name="products"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    name = models.CharField(max_length=200)
    slug = models.SlugField(unique=True)
    sku = models.CharField(max_length=40, unique=True)
    price = models.DecimalField(max_digits=10, decimal_places=3)
    in_stock = models.BooleanField(default=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="products")
    suppliers = models.ManyToManyField(
        Supplier, through="Supply", blank=True, related_name="products"
    )
    attachments = GenericRelation(Attachment)

    def __str__(self):
        return self.name


class FeaturedProduct(Product):
    class Meta:
        proxy = True


class DigitalProduct(Product):
    """Multi-table inheritance: deleting it deletes its Product row too."""

    download = models.FileField(upload_to="downloads/")
    licence_key = models.CharField(max_length=64)  # EXCLUDE_FIELDS: never in the trash

    def __str__(self):
        return f"{self.name} (digital)"


class ProductDetail(models.Model):
    """One-to-one, and its primary key."""

    product = models.OneToOneField(
        Product, on_delete=models.CASCADE, primary_key=True, related_name="detail"
    )
    description = models.TextField(blank=True)
    weight_kg = models.FloatField(null=True, blank=True)
    specs = models.JSONField(default=dict, blank=True)

    def __str__(self):
        return f"Detail of {self.product}"


class ProductImage(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="images")
    image = models.ImageField(upload_to="products/", width_field="width", height_field="height")
    width = models.PositiveIntegerField(null=True, editable=False)
    height = models.PositiveIntegerField(null=True, editable=False)
    alt = models.CharField(max_length=200, blank=True)
    position = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["position"]
        unique_together = [("product", "position")]

    def __str__(self):
        return self.alt or self.image.name


class Supply(models.Model):
    product = models.ForeignKey(Product, on_delete=models.CASCADE)
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE)
    cost = models.DecimalField(max_digits=10, decimal_places=3)
    since = models.DateField(default=dt.date.today)

    class Meta:
        verbose_name_plural = "supplies"
        unique_together = [("product", "supplier")]

    def __str__(self):
        return f"{self.supplier} → {self.product}"


class Review(models.Model):
    class Rating(models.IntegerChoices):
        AWFUL = 1
        POOR = 2
        FAIR = 3
        GOOD = 4
        GREAT = 5

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="reviews")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    rating = models.PositiveSmallIntegerField(choices=Rating.choices)
    body = models.TextField()

    def __str__(self):
        return f"{self.get_rating_display()} for {self.product}"


class Wishlist(models.Model):
    """Unlinked, not deleted, when its product goes: restore links it again."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True, blank=True)
    added_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.user}: {self.product or '(gone)'}"


class SlugLink(models.Model):
    """Points to a product by slug, not by pk."""

    product = models.ForeignKey(
        Product, to_field="slug", on_delete=models.SET_NULL, null=True, blank=True
    )
    url = models.URLField()

    def __str__(self):
        return self.url


class Banner(models.Model):
    category = models.ForeignKey(Category, on_delete=models.SET_DEFAULT, default=uncategorised)
    title = models.CharField(max_length=100)
    image = models.ImageField(upload_to="banners/", blank=True)

    def __str__(self):
        return self.title


class Customer(models.Model):
    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    phone = models.CharField(max_length=20, blank=True)
    national_id = models.CharField(max_length=12, blank=True)  # EXCLUDE_FIELDS
    avatar = models.ImageField(upload_to="avatars/", blank=True)

    def __str__(self):
        return str(self.user)


class Order(models.Model):
    class Status(models.TextChoices):
        NEW = "new"
        PAID = "paid"
        SHIPPED = "shipped"

    customer = models.ForeignKey(Customer, on_delete=models.CASCADE, related_name="orders")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.NEW)
    placed_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Order {self.pk}"


class OrderLine(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name="lines")
    product = models.ForeignKey(Product, on_delete=models.RESTRICT, related_name="order_lines")
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=3)
    total = models.GeneratedField(
        expression=models.F("quantity") * models.F("unit_price"),
        output_field=models.DecimalField(max_digits=14, decimal_places=3),
        db_persist=True,
    )

    def __str__(self):
        return f"{self.quantity} x {self.product}"


class PageView(models.Model):
    """Excluded in settings: deleted for good, never trashed."""

    product = models.ForeignKey(Product, on_delete=models.CASCADE, related_name="views")
    seen_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"View of {self.product}"


class FieldZoo(models.Model):
    """One of each built-in field type, all nullable so a row of nothing is allowed."""

    class Colour(models.TextChoices):
        RED = "red"
        GREEN = "green"
        BLUE = "blue"

    label = models.CharField(max_length=100)
    big_int = models.BigIntegerField(null=True, blank=True)
    small_int = models.SmallIntegerField(null=True, blank=True)
    integer = models.IntegerField(null=True, blank=True)
    positive_big = models.PositiveBigIntegerField(null=True, blank=True)
    positive = models.PositiveIntegerField(null=True, blank=True)
    positive_small = models.PositiveSmallIntegerField(null=True, blank=True)
    floating = models.FloatField(null=True, blank=True)
    decimal = models.DecimalField(max_digits=20, decimal_places=10, null=True, blank=True)
    flag = models.BooleanField(null=True, blank=True)
    colour = models.CharField(max_length=10, choices=Colour.choices, blank=True)
    text = models.TextField(blank=True)
    slug = models.SlugField(blank=True)
    email = models.EmailField(blank=True)
    url = models.URLField(blank=True)
    ipv4 = models.GenericIPAddressField(protocol="IPv4", null=True, blank=True)
    ipv6 = models.GenericIPAddressField(protocol="IPv6", null=True, blank=True)
    uuid = models.UUIDField(null=True, blank=True)
    date = models.DateField(null=True, blank=True)
    time = models.TimeField(null=True, blank=True)
    datetime = models.DateTimeField(null=True, blank=True)
    duration = models.DurationField(null=True, blank=True)
    binary = models.BinaryField(null=True, blank=True, editable=True)
    json = models.JSONField(null=True, blank=True)
    file = models.FileField(upload_to="zoo/files/", blank=True)
    image = models.ImageField(upload_to="zoo/images/", blank=True)
    path = models.FilePathField(path=str(settings.MEDIA_ROOT), recursive=True, blank=True)
    db_defaulted = models.IntegerField(db_default=42)
    generated = models.GeneratedField(
        expression=Lower("label"), output_field=models.CharField(max_length=100), db_persist=True
    )

    class Meta:
        verbose_name = "field zoo row"

    def __str__(self):
        return self.label


class ArchiveEntry(models.Model):
    """Kept in the "archive" database by the seed: see project/settings.py."""

    title = models.CharField(max_length=100)
    archived_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name_plural = "archive entries"

    def __str__(self):
        return self.title


class ArchiveNote(models.Model):
    entry = models.ForeignKey(ArchiveEntry, on_delete=models.CASCADE, related_name="notes")
    body = models.TextField()

    def __str__(self):
        return self.body[:40]


if hasattr(models, "DB_CASCADE"):  # Django 6.1+
    # Django refuses to mix database and Python on_delete in one chain: a chain of its own.
    class Folder(models.Model):
        name = models.CharField(max_length=100)

        def __str__(self):
            return self.name

    class DbFile(models.Model):
        folder = models.ForeignKey(Folder, on_delete=models.DB_CASCADE, related_name="files")
        name = models.CharField(max_length=100)

        def __str__(self):
            return self.name

    class DbShortcut(models.Model):
        folder = models.ForeignKey(
            Folder, on_delete=models.DB_SET_NULL, null=True, related_name="shortcuts"
        )
        name = models.CharField(max_length=100)

        def __str__(self):
            return self.name
