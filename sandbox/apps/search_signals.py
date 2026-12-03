"""Haystack's real time indexing, which an import can put off until its
transaction is committed.

A product import saves hundreds of objects and may be rolled back (its preview
always is): indexed one by one at each save, the rolled back products would
stay in the search index. Inside ``defer_indexing()`` the saves and deletes are
only noted, per thread (gunicorn runs threaded workers, so disconnecting the
signals would also stop the indexing of the other requests); ``flush()`` then
indexes them in one batch per model, after the commit.
"""

import copy
import threading
from contextlib import contextmanager

from haystack.exceptions import NotHandled
from haystack.signals import RealtimeSignalProcessor

_state = threading.local()


class DeferredChanges:
    def __init__(self):
        self.saved = {}  # model -> {pk, ...}
        self.deleted = {}  # model -> {pk: instance}

    def note_save(self, sender, instance):
        self.saved.setdefault(sender, set()).add(instance.pk)
        self.deleted.get(sender, {}).pop(instance.pk, None)

    def note_delete(self, sender, instance):
        # a copy: Django sets the pk of the deleted instance to None afterwards
        self.deleted.setdefault(sender, {})[instance.pk] = copy.copy(instance)
        self.saved.get(sender, set()).discard(instance.pk)


@contextmanager
def defer_indexing():
    """Note the index changes of this thread instead of making them; yields
    the ``DeferredChanges`` to give to ``flush()`` (or to drop)."""
    previous = getattr(_state, "changes", None)
    changes = _state.changes = DeferredChanges()
    try:
        yield changes
    finally:
        _state.changes = previous


class DeferrableSignalProcessor(RealtimeSignalProcessor):
    def handle_save(self, sender, instance, **kwargs):
        changes = getattr(_state, "changes", None)
        if changes is not None:
            changes.note_save(sender, instance)
            return
        super().handle_save(sender, instance, **kwargs)

    def handle_delete(self, sender, instance, **kwargs):
        changes = getattr(_state, "changes", None)
        if changes is not None:
            changes.note_delete(sender, instance)
            return
        super().handle_delete(sender, instance, **kwargs)

    def flush(self, changes):
        """Index what ``changes`` noted: the saved objects as they are in the
        database now, one backend update per model."""
        for sender, pks in changes.saved.items():
            pks = self.with_parents(sender, pks)
            for using, index in self._indexes(sender):
                objects = [
                    obj
                    for obj in sender._default_manager.filter(pk__in=pks)
                    if index.should_update(obj)
                ]
                if objects:
                    index.get_backend(using).update(index, objects)
        for sender, instances in changes.deleted.items():
            for instance in instances.values():
                super().handle_delete(sender, instance)

    @staticmethod
    def with_parents(sender, pks):
        """The parents of the saved variants too: a parent's index document
        holds what comes from its variants (price, stock), and an import may
        only save the variants."""
        if not any(field.name == "parent" for field in sender._meta.fields):
            return pks
        parents = sender._default_manager.filter(
            pk__in=pks, parent__isnull=False
        ).values_list("parent_id", flat=True)
        return set(pks) | set(parents)

    def _indexes(self, sender):
        for using in self.connection_router.for_write():
            try:
                yield using, self.connections[using].get_unified_index().get_index(
                    sender
                )
            except NotHandled:
                continue
