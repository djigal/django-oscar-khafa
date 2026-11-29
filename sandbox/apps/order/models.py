"""Khafa order models: the order status drives the status of its lines.

- ``Order.set_status`` runs in one transaction (lines, order, status change
  record) and moves the lines through ``Line.set_status``, so that
  ``order_line_status_changed`` is sent for each of them.
- A line may only move to the status its order cascades to
  (``OSCAR_ORDER_STATUS_CASCADE``): staff cannot put a line ahead of its order
  from the dashboard, nor change the lines of an order whose status has no
  cascade (``Complete``) or that they already match.
"""

from django.db import transaction
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

from oscar.apps.order import exceptions
from oscar.apps.order.abstract_models import AbstractLine, AbstractOrder
from oscar.apps.order.signals import order_status_changed

# Labels shown to people (the stored status stays the English key, used by the
# pipelines and read by the mobile app)
STATUS_LABELS = {
    "Pending": pgettext_lazy("order status", "Pending"),
    "Being processed": pgettext_lazy("order status", "Being processed"),
    "Shipped": pgettext_lazy("order status", "Shipped"),
    "Received": pgettext_lazy("order status", "Received"),
    "Cancelled": pgettext_lazy("order status", "Cancelled"),
    "Complete": pgettext_lazy("order status", "Complete"),
}


def status_label(status):
    return STATUS_LABELS.get(status, status)


class Order(AbstractOrder):
    @property
    def status_label(self):
        return status_label(self.status)

    def set_status(self, new_status):
        if new_status == self.status:
            return

        old_status = self.status
        if new_status not in self.available_statuses():
            raise exceptions.InvalidOrderStatus(
                _(
                    "'%(new_status)s' is not a valid status for order %(number)s"
                    " (current status: '%(status)s')"
                )
                % {
                    "new_status": new_status,
                    "number": self.number,
                    "status": self.status,
                }
            )

        with transaction.atomic():
            self.status = new_status
            self.save()
            new_line_status = self.cascade.get(new_status)
            if new_line_status:
                for line in self.lines.all():
                    # the lines see this instance (line.order is self)
                    if new_line_status in line.available_statuses():
                        line.set_status(new_line_status)
            order_status_changed.send(
                sender=self,
                order=self,
                old_status=old_status,
                new_status=new_status,
            )
            self._create_order_status_change(old_status, new_status)

    set_status.alters_data = True


class Line(AbstractLine):
    @property
    def status_label(self):
        return status_label(self.status)

    def available_statuses(self):
        target = self.order.cascade.get(self.order.status)
        if target and target in self.pipeline.get(self.status, ()):
            return (target,)
        return ()


# pylint: disable=wildcard-import, unused-wildcard-import, wrong-import-position
from oscar.apps.order.models import *  # noqa: E402,F401,F403
