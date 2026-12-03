"""Models covering the shapes a delete can take. Listed in tests/settings.py: Post,
Payload, Restaurant, Category. Not listed: Author, Comment, Tag, Note, Place."""

from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=100)

    def __str__(self):
        return self.name


class Tag(models.Model):
    name = models.CharField(max_length=100)


class Post(models.Model):
    author = models.ForeignKey(Author, on_delete=models.CASCADE, null=True, related_name="posts")
    title = models.CharField(max_length=100)
    tags = models.ManyToManyField(Tag, blank=True, related_name="posts")

    def __str__(self):
        return self.title


class Comment(models.Model):
    post = models.ForeignKey(Post, on_delete=models.CASCADE, related_name="comments")
    body = models.TextField()


class Note(models.Model):
    post = models.ForeignKey(Post, on_delete=models.SET_NULL, null=True, related_name="notes")


class Payload(models.Model):
    """Every awkward value type; nothing points here, so Django may fast-delete it."""

    data = models.BinaryField(null=True)
    amount = models.DecimalField(max_digits=10, decimal_places=2, null=True)
    uid = models.UUIDField(null=True)
    meta = models.JSONField(null=True)
    happened_at = models.DateTimeField(null=True)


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
