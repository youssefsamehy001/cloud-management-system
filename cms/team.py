"""The project team shown in the interface (members, student IDs, supervisor).

Stored as ``<data_dir>/team.json`` so the names survive restarts.
"""

from __future__ import annotations

import hmac
import json
import os

from .validators import ValidationError

# Password required to change the team. Kept in the code on purpose (course
# project requirement); change it here if needed.
TEAM_PASSWORD = "12345"


class PasswordError(Exception):
    """The team password is missing or wrong."""


def check_password(password) -> None:
    if not hmac.compare_digest(str(password or "").encode(), TEAM_PASSWORD.encode()):
        raise PasswordError("Wrong password. Only the team can change these details.")

MAX_MEMBERS = 12
MAX_NAME = 60
MAX_ID = 20
DEFAULT = {
    "project": "Cloud Management System",
    "course": "Cloud Computing and Networking",
    "supervisor": "Dr. Mohamed ElGazzar",
    "members": [],
}


def _path(data_dir: str) -> str:
    return os.path.join(data_dir, "team.json")


def _text(value, field: str, limit: int, required: bool = False) -> str:
    text = " ".join(str(value or "").split())  # trim and collapse spaces
    if required and not text:
        raise ValidationError(f"{field} is required.")
    if len(text) > limit:
        raise ValidationError(f"{field} must be at most {limit} characters.")
    if any(ch in text for ch in "<>"):
        raise ValidationError(f"{field} cannot contain < or >.")
    return text


def clean(data: dict) -> dict:
    """Validate and normalise a team definition."""
    if not isinstance(data, dict):
        raise ValidationError("Team data must be an object.")
    members = data.get("members") or []
    if not isinstance(members, list):
        raise ValidationError("Members must be a list.")
    if len(members) > MAX_MEMBERS:
        raise ValidationError(f"A team can have at most {MAX_MEMBERS} members.")
    cleaned = []
    for i, m in enumerate(members, 1):
        if not isinstance(m, dict):
            raise ValidationError(f"Member {i} must have a name.")
        name = _text(m.get("name"), f"Member {i} name", MAX_NAME)
        sid = _text(m.get("student_id"), f"Member {i} ID", MAX_ID)
        if not name and not sid:
            continue  # ignore empty rows
        if not name:
            raise ValidationError(f"Member {i} has an ID but no name.")
        cleaned.append({"name": name, "student_id": sid})
    return {
        "project": _text(data.get("project"), "Project name", 80) or DEFAULT["project"],
        "course": _text(data.get("course"), "Course", 80),
        "supervisor": _text(data.get("supervisor"), "Supervisor", MAX_NAME),
        "members": cleaned,
    }


def load(data_dir: str) -> dict:
    try:
        with open(_path(data_dir), encoding="utf-8") as fh:
            return clean(json.load(fh))
    except (OSError, json.JSONDecodeError, ValidationError):
        return dict(DEFAULT, members=[])


def save(data_dir: str, data: dict) -> dict:
    team = clean(data)
    os.makedirs(data_dir, exist_ok=True)
    tmp = _path(data_dir) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(team, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, _path(data_dir))
    return team
