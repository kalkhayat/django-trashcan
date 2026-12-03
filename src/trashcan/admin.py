from collections import defaultdict

from django.apps import apps
from django.conf import settings
from django.contrib import admin, messages
from django.contrib.admin import helpers
from django.contrib.admin.utils import unquote
from django.core.exceptions import PermissionDenied
from django.db import DEFAULT_DB_ALIAS, router
from django.http import HttpResponseRedirect, QueryDict
from django.template.defaultfilters import truncatechars
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import formats, timezone
from django.utils.html import format_html, format_html_join
from django.utils.translation import gettext_lazy as _
from django.utils.translation import ngettext

from trashcan.models import TrashItem
from trashcan.permissions import visible_items
from trashcan.restoring import RestoreError

ROWS_SHOWN = 50  # per model, on an item's page


def _model(label):
    try:
        return apps.get_model(label)
    except LookupError:
        return None


def _model_name(label, plural=False):
    model = _model(label)
    if model is None:
        return label
    meta = model._meta
    return str(meta.verbose_name_plural if plural else meta.verbose_name).capitalize()


def _show(value):
    return "—" if value is None or value == "" else truncatechars(str(value), 60)


def _databases():
    """Database aliases that hold a trash."""
    return [alias for alias in settings.DATABASES if router.allow_migrate_model(alias, TrashItem)]


def _database(request):
    """The database whose trash the request is about: ?database=, kept by the admin in
    _changelist_filters on the pages it links to."""
    alias = request.GET.get("database")
    if alias is None:
        alias = QueryDict(request.GET.get("_changelist_filters", "")).get("database")
    return alias if alias in _databases() else DEFAULT_DB_ALIAS


class DatabaseFilter(admin.SimpleListFilter):
    """Shown only with several databases. TrashItemAdmin.get_queryset does the work."""

    title = _("database")
    parameter_name = "database"

    def lookups(self, request, model_admin):
        databases = _databases()
        return [(alias, alias) for alias in databases] if len(databases) > 1 else []

    def value(self):
        return super().value() or DEFAULT_DB_ALIAS

    def choices(self, changelist):
        for lookup, title in self.lookup_choices:
            yield {
                "selected": self.value() == lookup,
                "query_string": changelist.get_query_string({self.parameter_name: lookup}),
                "display": title,
            }

    def queryset(self, request, queryset):
        return queryset


class ModelFilter(admin.SimpleListFilter):
    title = _("model")
    parameter_name = "model"

    def lookups(self, request, model_admin):
        labels = (
            model_admin.get_queryset(request)
            .order_by("model_label")
            .values_list("model_label", flat=True)
            .distinct()
        )
        return [(label, _model_name(label)) for label in labels]

    def queryset(self, request, queryset):
        if self.value():
            return queryset.filter(model_label=self.value())
        return queryset


@admin.register(TrashItem)
class TrashItemAdmin(admin.ModelAdmin):
    list_display = (
        "label",
        "model_display",
        "deleted_at",
        "deleted_by_display",
        "row_count",
        "expires_display",
    )
    list_filter = (DatabaseFilter, ModelFilter, "deleted_at", "deleted_by_name")
    search_fields = ("label", "object_id", "deleted_by_name")
    date_hierarchy = "deleted_at"
    actions = ("restore_selected", "restore_selected_with_parents")
    fields = (
        "label",
        "model_display",
        "object_id",
        "deleted_at",
        "deleted_by_display",
        "expires_display",
        "parent",
        "restore_report",
        "contents",
        "unlinked_rows",
    )
    readonly_fields = fields
    change_form_template = "admin/trashcan/trashitem/change_form.html"
    list_per_page = 50

    # --- permissions

    def get_queryset(self, request):
        queryset = super().get_queryset(request).using(_database(request))
        return visible_items(request.user, queryset)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False  # read only: restoring and deleting for good are actions

    def has_restore_permission(self, request, obj=None):
        return request.user.has_perm("trashcan.restore_trashitem")

    # --- columns and the item's page

    @admin.display(description=_("model"), ordering="model_label")
    def model_display(self, obj):
        return _model_name(obj.model_label)

    @admin.display(description=_("deleted by"), ordering="deleted_by_name")
    def deleted_by_display(self, obj):
        return obj.deleted_by_name or "—"

    @admin.display(description=_("deleted for good on"))
    def expires_display(self, obj):
        expires = obj.expires_at
        return (
            formats.date_format(timezone.localtime(expires), "DATE_FORMAT")
            if expires
            else _("never")
        )

    @admin.display(description=_("can it be restored?"))
    def restore_report(self, obj):
        report = obj.check_restore()
        problems = format_html_join("", "<li>{}</li>", ((p.message,) for p in report.problems))
        warnings = format_html_join("", "<li>{}</li>", ((w.message,) for w in report.warnings))
        if report.ok:
            verdict = format_html('<strong class="trashcan-ok">{}</strong>', _("Yes."))
        else:
            verdict = format_html('<strong class="trashcan-problem">{}</strong>', _("Not now:"))
        return format_html(
            "{}<ul>{}</ul>{}",
            verdict,
            problems,
            format_html("<p>{}</p><ul>{}</ul>", _("Warnings:"), warnings) if warnings else "",
        )

    @admin.display(description=_("contents"))
    def contents(self, obj):
        by_model = defaultdict(list)
        for row in obj.snapshot.get("rows", []):
            by_model[row["model"]].append(row)
        return format_html_join(
            "", "{}", ((self._table(label, rows),) for label, rows in by_model.items())
        )

    def _table(self, label, rows):
        model = _model(label)
        attnames = list(rows[0]["fields"])
        headers = ["id"]
        for attname in attnames:
            field = None
            if model is not None:
                field = next(
                    (f for f in model._meta.local_concrete_fields if f.attname == attname), None
                )
            headers.append(str(field.verbose_name) if field is not None else attname)
        body = format_html_join(
            "",
            "<tr>{}</tr>",
            (
                (
                    format_html_join(
                        "",
                        "<td>{}</td>",
                        (
                            (_show(v),)
                            for v in [row["pk"], *(row["fields"].get(a) for a in attnames)]
                        ),
                    ),
                )
                for row in rows[:ROWS_SHOWN]
            ),
        )
        more = len(rows) - ROWS_SHOWN
        return format_html(
            '<h3>{} ({})</h3><table class="trashcan-rows"><thead><tr>{}</tr></thead>'
            "<tbody>{}</tbody></table>{}",
            _model_name(label, plural=True),
            len(rows),
            format_html_join("", "<th>{}</th>", ((h,) for h in headers)),
            body,
            format_html("<p>{}</p>", _("… and %(count)d more.") % {"count": more})
            if more > 0
            else "",
        )

    @admin.display(description=_("linked again on restore"))
    def unlinked_rows(self, obj):
        unlinked = obj.snapshot.get("unlinked", [])
        if not unlinked:
            return "—"
        return format_html(
            "<ul>{}</ul>",
            format_html_join(
                "",
                "<li>{} {}: {} {} → {}</li>",
                (
                    (_model_name(u["model"]), u["pk"], u["field"], _show(u["set_to"]), u["was"])
                    for u in unlinked
                ),
            ),
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        extra_context = {
            **(extra_context or {}),
            "can_restore": self.has_restore_permission(request),
        }
        return super().change_view(request, object_id, form_url, extra_context)

    # --- restoring

    def get_urls(self):
        return [
            path(
                "<path:object_id>/restore/",
                self.admin_site.admin_view(self.restore_view),
                name="trashcan_trashitem_restore",
            ),
            *super().get_urls(),
        ]

    @admin.action(description=_("Restore selected items"), permissions=["restore"])
    def restore_selected(self, request, queryset):
        return self._restore(request, queryset, with_parents=False)

    @admin.action(
        description=_("Restore selected items, with the items they need"), permissions=["restore"]
    )
    def restore_selected_with_parents(self, request, queryset):
        return self._restore(request, queryset, with_parents=True)

    def _restore(self, request, queryset, with_parents, single=False):
        items = list(queryset)
        if request.method == "POST" and request.POST.get("post") == "yes":
            self._do_restore(request, items, with_parents)
            return None
        reports = [(item, item.check_restore(with_parents=with_parents)) for item in items]
        context = {
            **self.admin_site.each_context(request),
            "title": _("Restore from the trash"),
            "opts": self.model._meta,
            "reports": reports,
            "restorable": sum(1 for _item, report in reports if report.ok),
            "needs_parents": not with_parents
            and any(
                p.code == "parent_in_trash" for _item, report in reports for p in report.problems
            ),
            "with_parents": with_parents,
            "single": single,
            "action": request.POST.get("action", ""),
            "action_checkbox_name": helpers.ACTION_CHECKBOX_NAME,
        }
        return TemplateResponse(
            request, "admin/trashcan/trashitem/restore_confirmation.html", context
        )

    def _do_restore(self, request, items, with_parents):
        done, restored_pks = 0, set()
        for item in items:
            if item.pk in restored_pks:
                continue  # already back, as a parent of an earlier one
            try:
                result = item.restore(with_parents=with_parents)
            except RestoreError as error:
                self.message_user(
                    request,
                    _("“%(item)s” was not restored: %(reason)s") % {"item": item, "reason": error},
                    messages.ERROR,
                )
                continue
            done += len(result.items)
            restored_pks.update(i.pk for i in result.items)
            for warning in result.warnings:
                self.message_user(request, f"“{item}”: {warning.message}", messages.WARNING)
        if done:
            self.message_user(
                request,
                ngettext("%(count)d item restored.", "%(count)d items restored.", done)
                % {"count": done},
                messages.SUCCESS,
            )

    def restore_view(self, request, object_id):
        item = self.get_object(request, unquote(object_id))
        if item is None:
            return self._get_obj_does_not_exist_redirect(request, self.model._meta, object_id)
        if not self.has_restore_permission(request, item):
            raise PermissionDenied
        with_parents = request.POST.get("with_parents", request.GET.get("with_parents")) == "1"
        if request.method == "POST" and request.POST.get("post") == "yes":
            self._do_restore(request, [item], with_parents)
            changelist = reverse("admin:trashcan_trashitem_changelist")
            filters = request.GET.get("_changelist_filters")
            return HttpResponseRedirect(f"{changelist}?{filters}" if filters else changelist)
        return self._restore(request, [item], with_parents, single=True)
