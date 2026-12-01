from __future__ import annotations

from qdrant_client.models import FieldCondition, Filter, MatchAny

from src.schemas import ROLE_ACCESS_MAP, AccessLevel, DocumentChunk, UserRole


def allowed_access_levels(user_role: UserRole) -> list[AccessLevel]:
    """Return the deterministic list of permitted access levels for a user role."""
    if user_role not in ROLE_ACCESS_MAP:
        raise ValueError(f"Unknown user_role '{user_role}' — failing closed.")
    return list(ROLE_ACCESS_MAP[user_role])


def build_qdrant_rbac_filter(user_role: UserRole) -> Filter:
    """Build a deterministic Qdrant payload filter restricting access_level by user_role."""
    return Filter(
        must=[
            FieldCondition(
                key="access_level",
                match=MatchAny(any=allowed_access_levels(user_role)),
            )
        ]
    )


def filter_chunks_for_role(
    chunks: list[DocumentChunk],
    user_role: UserRole,
) -> list[DocumentChunk]:
    """Filter document chunks by access_level BEFORE BM25 scoring and RRF fusion."""
    allowed = set(allowed_access_levels(user_role))
    return [chunk for chunk in chunks if chunk.access_level in allowed]
