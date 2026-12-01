from oscar.apps.dashboard import apps


class DashboardConfig(apps.DashboardConfig):
    """Fork of the dashboard app, so that get_class("dashboard.<sub-app>....")
    finds the overrides in apps/dashboard/ (the class loader resolves every
    dashboard sub-app through the "dashboard" label). Only the modules present
    here are overridden; everything else falls back to Oscar."""

    name = "apps.dashboard"
