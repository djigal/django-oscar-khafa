from django.urls import path

from oscar.apps.dashboard.catalogue import apps
from oscar.core.loading import get_class


class CatalogueDashboardConfig(apps.CatalogueDashboardConfig):
    """Oscar's catalogue dashboard plus the CSV import of products. The label
    stays "catalogue_dashboard", which the dashboard app looks up."""

    name = "apps.dashboard.catalogue"
    product_import_view = None  # loaded in ready(), like Oscar's views

    def configure_permissions(self):
        super().configure_permissions()
        DashboardPermission = get_class("dashboard.permissions", "DashboardPermission")
        # staff only, unlike the rest of the product views: an import creates
        # categories and writes the stock of every partner
        self.permissions_map["catalogue-product-import"] = (
            DashboardPermission.staff
            + DashboardPermission.get(
                "catalogue", "view_product", "add_product", "change_product"
            )
        )

    def ready(self):
        super().ready()
        # "back in stock" emails put off during an import (alerts.py)
        get_class("dashboard.catalogue.alerts", "install")()
        self.product_import_view = get_class(
            "dashboard.catalogue.views", "ProductImportView"
        )

    def get_urls(self):
        urls = [
            path(
                "products/import/",
                self.product_import_view.as_view(),
                name="catalogue-product-import",
            ),
        ]
        return self.post_process_urls(urls) + super().get_urls()
