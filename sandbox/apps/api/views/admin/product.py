"""
Overrides of oscarapi.views.admin.product, loaded through
OSCARAPI_OVERRIDE_MODULES (other classes come from oscarapi).
"""
from oscarapi.views.admin import product as core_views
from rest_framework.permissions import IsAdminUser


class CategoryBulkAdminApi(core_views.CategoryBulkAdminApi):
    """categories-bulk/ is routed by oscarapi outside its admin API and sets
    no permission, so the project's AllowAny default let anyone dump and
    rewrite the category tree (descriptions are rendered unescaped on the
    website). Staff only."""

    permission_classes = (IsAdminUser,)
