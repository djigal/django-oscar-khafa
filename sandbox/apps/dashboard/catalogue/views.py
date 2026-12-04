import logging
import re
import uuid

from django.contrib import messages
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.generic import FormView

from oscar.core.loading import get_class

ProductImportForm = get_class("dashboard.catalogue.forms", "ProductImportForm")
ProductCsvImporter = get_class("dashboard.catalogue.importers", "ProductCsvImporter")

TOKEN_RE = re.compile(r"^[0-9a-f]{32}$")

logger = logging.getLogger(__name__)


class ProductImportView(FormView):
    """Import products from a CSV file in the format of the export, in two
    steps: the file sent is checked (a run rolled back) and its preview shown;
    "Confirm the import" then runs it for good, in one transaction.

    Between the two steps the file waits in the cache, shared by the gunicorn
    workers, for an hour, under a random token tied to the user."""

    template_name = "oscar/dashboard/catalogue/product_import.html"
    form_class = ProductImportForm
    cache_timeout = 3600

    @staticmethod
    def cache_key(token):
        return f"dashboard:product-import:{token}"

    def importer(self):
        return ProductCsvImporter(
            can_create_categories=self.request.user.has_perm("catalogue.add_category")
        )

    def post(self, request, *args, **kwargs):
        if "token" in request.POST:
            return self.confirm(request.POST["token"])
        return super().post(request, *args, **kwargs)

    def form_valid(self, form):
        upload = form.cleaned_data["file"]
        content = upload.read()
        report = self.importer().run(content, dry_run=True)
        token = None
        if report.is_valid:
            token = uuid.uuid4().hex
            key = self.cache_key(token)
            cache.set(
                key,
                {"user": self.request.user.pk, "name": upload.name, "content": content},
                self.cache_timeout,
            )
            # cache.set() does not say when it refuses a value (memcached's
            # 1 MB limit, a full disk): no token, rather than one that expires
            # at once
            if cache.get(key) is None:
                token = None
                report.error(
                    0,
                    "",
                    _(
                        "The file could not be kept until the confirmation: "
                        "try again, or send a smaller file."
                    ),
                )
        return self.render_to_response(
            self.get_context_data(
                form=form, report=report, token=token, filename=upload.name
            )
        )

    def confirm(self, token):
        key = self.cache_key(token)
        pending = cache.get(key) if TOKEN_RE.match(token) else None
        if pending is not None and pending["user"] != self.request.user.pk:
            raise Http404
        # the token is taken before the import: of two confirmations at once
        # (double click, two tabs), only the one whose delete succeeds runs
        if pending is None or not cache.delete(key):
            messages.error(
                self.request,
                _("This import has expired: send the file again."),
            )
            return redirect("dashboard:catalogue-product-import")

        try:
            report = self.importer().run(pending["content"], dry_run=False)
        except Exception:  # pylint: disable=broad-exception-caught
            # run() rolled its transaction back: nothing was imported, and the
            # token is gone, so say it instead of a bare 500
            logger.exception("Product import failed")
            messages.error(
                self.request,
                _(
                    "An unexpected error stopped the import: nothing was "
                    "imported. Send the file again; if it fails again, tell "
                    "the site administrator."
                ),
            )
            return redirect("dashboard:catalogue-product-import")
        if not report.committed:
            # the database changed since the preview: the file has to be sent
            # again, after the corrections
            return self.render_to_response(
                self.get_context_data(
                    form=self.form_class(),  # not bound to the token-only POST
                    report=report,
                    filename=pending["name"],
                )
            )
        messages.success(
            self.request,
            _("Import done: %(created)d created, %(updated)d updated.")
            % {"created": report.created, "updated": report.updated},
        )
        return redirect(reverse("dashboard:catalogue-product-list"))
