"""Loading and saving scrobbles in LocalFM's JSON file format."""

import glob
import json
import os
from datetime import datetime

from django.core.management.base import CommandError

from .base import Scrobble, ScrobbleEncoder


def load_from_file(scrobbles_file, **kwargs) -> list[Scrobble]:
    scrobbles = []
    with open(scrobbles_file, "r", encoding="utf-8") as handle:
        raw_scrobbles = json.load(handle)
        for raw_scrobble in raw_scrobbles:
            raw_scrobble[3] = datetime.fromisoformat(raw_scrobble[3])
            scrobbles.append(Scrobble(*raw_scrobble))
    return scrobbles


def expand_scrobble_paths(patterns) -> list[str]:
    """Expand glob patterns into a de-duplicated, ordered list of file paths."""
    file_paths = []
    for pattern in patterns:
        matches = sorted(glob.glob(os.path.expanduser(pattern)))
        if not matches:
            raise CommandError(f"No scrobble files match {pattern!r}")
        file_paths.extend(matches)
    return list(dict.fromkeys(file_paths))


def save_scrobbles_to_file(file_path, scrobbles):
    output_file = file_path.format(dated=datetime.now().strftime("%Y%m%dT%H%M%S"))
    with open(output_file, "w", encoding="utf-8") as handle:
        json.dump(
            scrobbles, handle, cls=ScrobbleEncoder, ensure_ascii=False, indent="\t"
        )
