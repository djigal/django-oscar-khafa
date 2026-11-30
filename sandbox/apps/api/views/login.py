"""
Overrides of oscarapi.views.login, loaded through OSCARAPI_OVERRIDE_MODULES
(classes not defined here, such as UserDetail, come from oscarapi).
"""
from oscarapi.views import login as core_views
from rest_framework.throttling import ScopedRateThrottle


class LoginView(core_views.LoginView):
    """GET /api/login/: the signed-in user (OSCARAPI_EXPOSE_USER_DETAILS).

    oscarapi's POST opens a Django session from a username and password:
    the API being token-only, DRF checks no CSRF token, so another site could
    sign a visitor's browser into an account of its choice, and the password
    check escaped the ``login`` throttle. The app signs in with
    /api/auth/token/, so only GET is served."""

    http_method_names = ["get", "head", "options"]


class RegistrationView(core_views.RegistrationView):
    """POST /api/register/, throttled per client IP (``register`` rate) so
    accounts cannot be created in bulk"""

    throttle_classes = (ScopedRateThrottle,)
    throttle_scope = "register"
