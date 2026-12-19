"""Models shared by every data source."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class Coverage(BaseModel):
    """What a collection run could and could not see.

    Every source records its coverage explicitly rather than silently dropping
    records it could not access.
    """

    source: str
    retrieved_at: datetime
    window_start: datetime
    window_end: datetime
    complete: bool = True
    notes: list[str] = Field(default_factory=list)
    counts: dict[str, int] = Field(default_factory=dict)

    def add(self, key: str, amount: int = 1) -> None:
        self.counts[key] = self.counts.get(key, 0) + amount

    def note(self, message: str) -> None:
        if message not in self.notes:
            self.notes.append(message)
