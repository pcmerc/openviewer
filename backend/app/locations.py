"""Watched filesystem locations and their access lists.

Locations are defined by the deployment (a YAML file under configuration
management), not through the web UI, so that no user can point the service
at arbitrary server paths.

Example::

    locations:
      - id: icu
        name: ICU EEG
        path: /mnt/eeg/icu        # SMB, NFS or EFS mount
        groups: [eeg-icu]         # IdP/Cognito groups allowed to see these studies
        allow_comment_writeback: true
        timezone: America/Chicago # optional: the recorders' time zone (see OV_TIMEZONE)
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml

log = logging.getLogger("openviewer.locations")
_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


@dataclass(frozen=True)
class Location:
    id: str
    name: str
    path: str  # real, absolute path
    groups: frozenset[str] = field(default_factory=frozenset)
    allow_comment_writeback: bool = True
    # IANA zone of the recorders here, for times stored inside video files; "" = OV_TIMEZONE.
    timezone: str = ""

    def contains(self, candidate: str) -> bool:
        """True if *candidate* (after resolving symlinks) is inside this location."""
        real = os.path.realpath(candidate)
        try:
            return os.path.commonpath([real, self.path]) == self.path
        except ValueError:
            return False


class LocationError(ValueError):
    pass


def parse_locations(data: dict) -> dict[str, Location]:
    if not isinstance(data, dict) or not isinstance(data.get("locations"), list):
        raise LocationError("locations file must contain a 'locations' list")
    out: dict[str, Location] = {}
    for entry in data["locations"]:
        if not isinstance(entry, dict):
            raise LocationError("each location must be a mapping")
        loc_id = str(entry.get("id", ""))
        if not _ID_RE.match(loc_id):
            raise LocationError(f"invalid location id {loc_id!r}")
        if loc_id in out:
            raise LocationError(f"duplicate location id {loc_id!r}")
        path = entry.get("path")
        if not isinstance(path, str) or not os.path.isabs(path):
            raise LocationError(f"location {loc_id!r}: path must be absolute")
        groups = entry.get("groups") or []
        if not isinstance(groups, list) or not all(isinstance(g, str) and g for g in groups):
            raise LocationError(f"location {loc_id!r}: groups must be a list of names")
        tz = entry.get("timezone") or ""
        if not isinstance(tz, str):
            raise LocationError(f"location {loc_id!r}: timezone must be a zone name such as America/Chicago")
        try:
            ZoneInfo(tz) if tz else None
        except (ZoneInfoNotFoundError, ValueError, OSError):
            raise LocationError(f"location {loc_id!r}: unknown time zone {tz!r}") from None
        out[loc_id] = Location(
            id=loc_id,
            name=str(entry.get("name") or loc_id),
            path=os.path.realpath(path),
            groups=frozenset(groups),
            allow_comment_writeback=bool(entry.get("allow_comment_writeback", True)),
            timezone=tz,
        )
    return out


def load_locations(path: str) -> dict[str, Location]:
    with open(path, encoding="utf-8") as fh:
        out = parse_locations(yaml.safe_load(fh) or {})
    for a in out.values():
        for b in out.values():
            if a.id != b.id and a.contains(b.path):
                log.warning("location %s contains location %s: people with access to the first see the studies of both", a.id, b.id)
    return out
