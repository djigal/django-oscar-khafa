from oscar.apps.dashboard.catalogue import mixins as core
from oscar.apps.dashboard.catalogue.mixins import *  # noqa: F401,F403 pylint: disable=wildcard-import,unused-wildcard-import
from oscar.core.loading import get_class

ExportProductsCsvAction = get_class(
    "dashboard.catalogue.bulk_actions", "ExportProductsCsvAction"
)


class ProductBulkActionMixin(core.ProductBulkActionMixin):
    """Oscar's product bulk actions plus the CSV export (one step: it answers
    the file instead of a confirmation page)."""

    actions = {"export_products_csv": ExportProductsCsvAction()}
