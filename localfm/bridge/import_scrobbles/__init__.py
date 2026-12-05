"""Django management command for importing and exporting scrobbles."""

import logging
import os

from django.core.management import BaseCommand, CommandError

from .base import Scrobble, ScrobbleEncoder, save_scrobble
from .file import expand_scrobble_paths, load_from_file, save_scrobbles_to_file
from .lastfm import load_from_lastfm, load_lastfm_scrobbles
from .listenbrainz import (
    LISTENBRAINZ_API_URL,
    LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
    submit_scrobbles_to_listenbrainz,
)

__all__ = [
    "Command",
]

logger = logging.getLogger(__name__)


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument(
            "source",
            nargs="+",
            help=(
                "source(s) of the scrobbles to import: file paths, glob patterns, "
                "or 'lastfm'"
            ),
        )
        parser.add_argument(
            "target",
            help=(
                "target where the scrobbles will be saved: 'database', "
                "'listenbrainz', or an output file pattern"
            ),
        )
        parser.add_argument(
            "--log-level", default="INFO", help="Log level for the script"
        )
        parser.add_argument("--start-datetime", help="Start of the export date range")
        parser.add_argument("--end-datetime", help="End of the export date range")
        parser.add_argument(
            "--hour-delta",
            help="Number of hours between each chunk imported",
            default=24,
            type=int,
        )
        parser.add_argument(
            "--chunk-jitter",
            help="Number of approximate seconds between each chunk import",
            default=60,
            type=int,
        )
        parser.add_argument(
            "--lastfm-api-key",
            default=os.environ.get("LASTFM_API_KEY"),
            help="API key for Last.fm",
        )
        parser.add_argument(
            "--lastfm-api-secret",
            default=os.environ.get("LASTFM_API_SECRET"),
            help="API secret for Last.fm",
        )
        parser.add_argument(
            "--lastfm-username",
            default=os.environ.get("LASTFM_USERNAME"),
            help="Username for Last.fm",
        )
        parser.add_argument(
            "--lastfm-password",
            default=os.environ.get("LASTFM_PASSWORD"),
            help="Password for Last.fm",
        )
        parser.add_argument(
            "--listenbrainz-api-token",
            "--listenbrainz-token",
            dest="listenbrainz_api_token",
            default=os.environ.get("LISTENBRAINZ_API_TOKEN"),
            help="API token for ListenBrainz",
        )
        parser.add_argument(
            "--listenbrainz-api-url",
            "--listenbrainz-url",
            dest="listenbrainz_api_url",
            default=os.environ.get("LISTENBRAINZ_API_URL", LISTENBRAINZ_API_URL),
            help="Base URL for the ListenBrainz API",
        )
        parser.add_argument(
            "--listenbrainz-batch-size",
            "--listenbrainz-chunk-size",
            "--batch-size",
            dest="listenbrainz_batch_size",
            default=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
            type=int,
            help="Maximum number of listens submitted per ListenBrainz request",
        )
        parser.add_argument(
            "--listenbrainz-timeout",
            default=30,
            type=int,
            help="Timeout in seconds for each ListenBrainz request",
        )
        parser.add_argument(
            "--failed-scrobbles-file",
            default="failed_scrobbles_{dated}.json",
            help="File for storing failed scrobble imports, if they exist.",
        )

    def handle(
        self,
        source,
        target,
        failed_scrobbles_file="failed_scrobbles_{dated}.json",
        log_level=logging.INFO,
        listenbrainz_api_token=None,
        listenbrainz_api_url=LISTENBRAINZ_API_URL,
        listenbrainz_batch_size=LISTENBRAINZ_MAX_LISTENS_PER_REQUEST,
        listenbrainz_timeout=30,
        *args,
        **import_kwargs,
    ):
        logging.basicConfig(level=log_level)
        if source == ["lastfm"]:
            scrobbles = load_from_lastfm(**import_kwargs)
        elif "lastfm" in source:
            raise CommandError(
                "'lastfm' cannot be combined with scrobble files or glob patterns"
            )
        else:
            scrobble_files = expand_scrobble_paths(source)
            logger.info(
                "Importing scrobbles from %d file(s): %s",
                len(scrobble_files),
                scrobble_files,
            )
            scrobbles = []
            for scrobble_file in scrobble_files:
                scrobbles.extend(load_from_file(scrobble_file, **import_kwargs))

        if target == "database":
            failed_scrobbles = []
            for scrobble in scrobbles:
                if not save_scrobble(scrobble):
                    failed_scrobbles.append(scrobble)
            if failed_scrobbles:
                save_scrobbles_to_file(failed_scrobbles_file, failed_scrobbles)
        elif target.lower() == "listenbrainz":
            failed_scrobbles = submit_scrobbles_to_listenbrainz(
                scrobbles,
                api_token=listenbrainz_api_token,
                api_url=listenbrainz_api_url,
                batch_size=listenbrainz_batch_size,
                chunk_jitter=import_kwargs.get("chunk_jitter", 60),
                timeout=listenbrainz_timeout,
            )
            if failed_scrobbles:
                save_scrobbles_to_file(failed_scrobbles_file, failed_scrobbles)
        else:
            save_scrobbles_to_file(target, scrobbles)
