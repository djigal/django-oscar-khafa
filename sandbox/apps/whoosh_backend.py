"""Whoosh search backend whose deletions wait for the index lock.

Whoosh lets one writer at a time hold the index (a file lock). Haystack's
update() already waits for it (AsyncWriter), but remove() and clear(models)
take it at once: when another gunicorn worker is writing (a product saved in
the dashboard), Whoosh raises LockError, Haystack only logs it
(SILENTLY_FAIL), and a deleted product stays in the search results.

Here they wait up to LOCK_TIMEOUT seconds for the lock, like update(). The
bodies are those of django-haystack 3.4 (docker/prod/constraints.txt), with
the writer taken with a timeout.
"""

from haystack.backends.whoosh_backend import (
    DJANGO_CT,
    ID,
    WhooshEngine,
    WhooshSearchBackend,
)
from haystack.utils import get_identifier, get_model_ct

# seconds to wait for another writer; a write takes well under a second
LOCK_TIMEOUT = 10.0
LOCK_RETRY_DELAY = 0.1


class LockWaitingWhooshSearchBackend(WhooshSearchBackend):
    def delete_by_query(self, query):
        """Deletes the matching documents, waiting for the index lock."""
        writer = self.index.writer(timeout=LOCK_TIMEOUT, delay=LOCK_RETRY_DELAY)
        try:
            writer.delete_by_query(query)
        except Exception:
            writer.cancel()
            raise
        writer.commit()

    def remove(self, obj_or_string, commit=True):
        if not self.setup_complete:
            self.setup()

        self.index = self.index.refresh()
        whoosh_id = get_identifier(obj_or_string)

        try:
            self.delete_by_query(self.parser.parse('%s:"%s"' % (ID, whoosh_id)))
        except Exception:
            if not self.silently_fail:
                raise

            self.log.exception("Failed to remove document '%s' from Whoosh", whoosh_id)

    def clear(self, models=None, commit=True):
        if models is None:
            # deletes the whole index folder: no writer, nothing to wait for
            return super().clear(models=models, commit=commit)

        if not self.setup_complete:
            self.setup()

        self.index = self.index.refresh()
        assert isinstance(models, (list, tuple))
        models_to_delete = [
            "%s:%s" % (DJANGO_CT, get_model_ct(model)) for model in models
        ]

        try:
            self.delete_by_query(self.parser.parse(" OR ".join(models_to_delete)))
        except Exception:
            if not self.silently_fail:
                raise

            self.log.exception(
                "Failed to clear Whoosh index of models '%s'",
                ",".join(models_to_delete),
            )


class LockWaitingWhooshEngine(WhooshEngine):
    backend = LockWaitingWhooshSearchBackend
