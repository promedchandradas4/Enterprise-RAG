"""Role-based access control.

Every chunk carries an `access_level`. Every user has a `role`, and each role has a clearance.
A user can only retrieve chunks whose level is at or below their clearance. The filter is
applied inside the vector query and the keyword search, so restricted text never reaches the LLM.
"""

from __future__ import annotations

from enum import IntEnum
from pathlib import Path


class AccessLevel(IntEnum):
    PUBLIC = 0
    INTERNAL = 1
    CONFIDENTIAL = 2
    RESTRICTED = 3

    @classmethod
    def parse(cls, value: str | int | AccessLevel) -> AccessLevel:
        if isinstance(value, AccessLevel):
            return value
        if isinstance(value, int):
            return cls(value)
        try:
            return cls[value.strip().upper()]
        except KeyError:
            raise ValueError(f"Unknown access level {value!r}; use one of {[m.name.lower() for m in cls]}") from None


ROLE_CLEARANCE: dict[str, AccessLevel] = {
    "guest": AccessLevel.PUBLIC,
    "employee": AccessLevel.INTERNAL,
    "manager": AccessLevel.CONFIDENTIAL,
    "hr": AccessLevel.RESTRICTED,
    "admin": AccessLevel.RESTRICTED,
    "super_admin": AccessLevel.RESTRICTED,
}

ROLES = list(ROLE_CLEARANCE)


def clearance_for(role: str) -> AccessLevel:
    """Unknown roles get the lowest clearance (fail closed)."""
    return ROLE_CLEARANCE.get((role or "").lower(), AccessLevel.PUBLIC)


def level_for_path(relative: Path, folder_access: dict[str, str], default: str) -> AccessLevel:
    """Access level of a file, decided by its first folder. `relative` is the file's path
    relative to the knowledge base root; files directly in the root get `default`."""
    top = relative.parts[0] if len(relative.parts) > 1 else ""
    return AccessLevel.parse(folder_access.get(top, default))


def chroma_filter(role: str) -> dict:
    """A Chroma `where` clause that keeps only chunks this role may see."""
    # Enumerate valid levels so corrupt negative metadata cannot become public.
    return {"access_level": {"$in": [int(level) for level in AccessLevel if level <= clearance_for(role)]}}


def allowed(chunk_level: int, role: str) -> bool:
    return (
        isinstance(chunk_level, int)
        and not isinstance(chunk_level, bool)
        and AccessLevel.PUBLIC <= chunk_level <= clearance_for(role)
    )
