"""
Overrides of oscarapi.serializers.basket, loaded through
OSCARAPI_OVERRIDE_MODULES (other classes come from oscarapi).
"""
from oscarapi.serializers import basket as core_serializers
from rest_framework import serializers


class BasketSerializer(core_serializers.BasketSerializer):
    """The owner and the status of a basket are not the client's to set:
    with them writable, PATCH baskets/<pk>/ could hand a basket (its lines
    and vouchers) to any user, or freeze it outside the checkout."""

    owner = serializers.HyperlinkedRelatedField(view_name="user-detail", read_only=True)

    class Meta(core_serializers.BasketSerializer.Meta):
        read_only_fields = ("status",)
