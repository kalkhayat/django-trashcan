"""Who sees which trash items.

Seeing the trash takes trashcan.view_trashitem; restoring, trashcan.restore_trashitem;
deleting for good, trashcan.delete_trashitem. On top of that, staff only see the items
whose root model they may delete themselves (say, blog.delete_post for a deleted post).
Superusers see everything, including items of models removed since.
"""

from django.apps import apps
from django.contrib.auth import get_permission_codename


def visible_labels(user):
    """The model labels whose items `user` may see, or None for all of them."""
    if not user.is_active:
        return set()
    if user.is_superuser:
        return None
    labels = set()
    for model in apps.get_models():
        meta = model._meta
        if user.has_perm(f"{meta.app_label}.{get_permission_codename('delete', meta)}"):
            labels.add(meta.concrete_model._meta.label_lower)
    return labels


def visible_items(user, queryset):
    labels = visible_labels(user)
    return queryset if labels is None else queryset.filter(model_label__in=labels)
