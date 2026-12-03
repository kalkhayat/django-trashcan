"""Models covering the shapes a delete can take. Listed in tests/settings.py: Post,
Payload, Restaurant, Category, Folder. Not listed: everything else."""

from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.db import models


class Label(models.Model):
    """Attached to anything through a generic relation: no foreign key to follow."""

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE)
    object_id = models.PositiveIntegerField()
    target = GenericForeignKey("content_type", "object_id")
    text = models.CharField(max_length=100)


class Author(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=100)


class Post(models.Model):
    author = models.ForeignKey(Author, on_delete=models.CASCADE, null=True, related_name="posts")
    title = models.CharField(max_length=100)
    slug = models.SlugField(null=True, blank=True, unique=True)
    tags = models.ManyToManyField(Tag, blank=True, related_name="posts")
    labels = GenericRelation(Label)

    def __str__(self):
        return self.title


class Comment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField()


class Note(models.Model):
    post = models.ForeignKey(Post, on_delete=models.SET_NULL, null=True, related_name="notes")
    author = models.ForeignKey(Author, on_delete=models.CASCADE, null=True, related_name="notes")


class Mention(models.Model):
    """Points to a post by slug, not by pk."""

    post = models.ForeignKey(
        Post, to_field="slug", on_delete=models.SET_NULL, null=True, related_name="mentions"
    )


def default_post():
    return Post.objects.get_or_create(title="Default", slug="default")[0].pk


class Pin(models.Model):
    post = models.ForeignKey(
        Post, on_delete=models.SET_DEFAULT, default=default_post, related_name="pins"
    )


class Payload(models.Model):
    """Every awkward value type; nothing points here, so Django may fast-delete it."""

    data = models.BinaryField(null=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    uid = models.UUIDField(null=True)
    meta = models.JSONField(null=True)
    happened_at = models.DateTimeField(null=True)


class Document(models.Model):
    """Its file must outlive the delete: django-cleanup is installed in the tests."""

    title = models.CharField(max_length=100)
    file = models.FileField(upload_to="docs/")

    def __str__(self):
        return self.title


class Place(models.Model):
    name = models.CharField(max_length=100)


class Restaurant(Place):
    serves_pizza = models.BooleanField(default=False)


class Category(models.Model):
    name = models.CharField(max_length=100)
    parent = models.ForeignKey("self", on_delete=models.CASCADE, null=True, related_name="children")

    def __str__(self):
        return self.name


if hasattr(models, "DB_CASCADE"):  # Django 6.1+
    # Django refuses to mix database and Python on_delete in one chain: a chain of its own.
    class Folder(models.Model):
        name = models.CharField(max_length=100)

        def __str__(self):
            return self.name

    class File(models.Model):
        folder = models.ForeignKey(Folder, on_delete=models.DB_CASCADE, related_name="files")
        name = models.CharField(max_length=100)

    class Shortcut(models.Model):
        folder = models.ForeignKey(
            Folder, on_delete=models.DB_SET_NULL, null=True, related_name="shortcuts"
        )
