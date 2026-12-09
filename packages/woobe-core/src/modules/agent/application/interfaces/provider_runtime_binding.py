from __future__ import annotations

from dataclasses import dataclass, field
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ResolvedProviderBinding:
    """One Woobe-authorized provider route resolved for a single call.

    The credential value is memory-only and omitted from ``repr``. It is never
    serialized into Hermes' JSONL frames; the isolated runner injects it into
    the child environment for that one attempt.
    """

    provider: str
    model: str
    base_url: str | None
    credential_id: UUID
    api_key: str = field(repr=False)

    def __post_init__(self) -> None:
        if not self.provider.strip() or not self.model.strip():
            raise ValueError("Resolved provider binding identity must not be empty")
        if not isinstance(self.api_key, str) or not self.api_key:
            raise ValueError("Resolved provider binding requires a credential value")


__all__ = ["ResolvedProviderBinding"]
