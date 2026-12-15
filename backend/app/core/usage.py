"""Per-user daily usage interface. The implementation lives in app.db."""

from typing import Protocol
from uuid import UUID


class UsageRepository(Protocol):
    def consume_query(self, user_id: UUID, limit: int) -> bool:
        """Atomically count one question for today; False (nothing counted) if at ``limit``.

        Raises ValueError if ``limit`` < 1, RepositoryUnavailableError if the DB fails.
        """
        ...
