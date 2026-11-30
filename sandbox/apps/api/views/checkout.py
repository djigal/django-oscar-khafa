"""
Overrides of oscarapi.views.checkout, loaded through OSCARAPI_OVERRIDE_MODULES
(other classes, such as the order views, come from oscarapi).
"""
from rest_framework import views
from rest_framework.exceptions import NotFound


class CheckoutView(views.APIView):
    """oscarapi's checkout places orders without any payment. apps/api/urls.py
    shadows its checkout/ route with the Stripe checkout, but oscarapi also
    serves it under format suffixes (checkout.json, ...): orders are placed
    only once paid through Stripe, so this view answers 404 to everything."""

    authentication_classes = ()
    permission_classes = ()

    def initial(self, request, *args, **kwargs):
        raise NotFound()
