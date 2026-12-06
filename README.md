# LocalFM

My personal music nexus.

## Local deployment

### Windows

```shell
scoop install postgresql

# initialise the DB data dir
d:\scoop\apps\postgresql\current\bin\initdb.exe -D D:\scoop\persist\postgresql\18.1\data -E 'UTF-8' --lc-collate='English_Ireland.UTF-8' --lc-ctype='English_Ireland.UTF-8'
```

### Fedora Linux

```shell
sudo dnf install postgresql-server just caddy
cargo binstall mprocs

/usr/lib/postgresql/17/bin/initdb -D ./deployment/local/pgdata -E 'UTF-8' --lc-collate='en_IE.UTF-8' --lc-ctype='en_IE.UTF-8'
```

### Debian Linux

```shell
sudo apt install postgresql-server

/usr/lib/postgresql/17/bin/initdb -D ./deployment/local/pgdata -E 'UTF-8' --lc-collate='en_IE.UTF-8' --lc-ctype='en_IE.UTF-8'
```

### Podman

```shell
podman build -t localfm .
podman run --rm -e LIBRARY_DIRECTORY=/Music -v ${HOME}/Music:/Music -it localfm 
```

## Commands

### Bootstrap

```shell
just run-command collectstatic
just gnu-run-all
just clean
```

### Import library

Ensure that `LIBRARY_DIRECTORY` is valid for the environment before running.

```shell
just run-command import_library
```

## Import scrobbles

All required credentials need to be injected via env vars beforehand.

The final argument is always the target: `database` to import locally, `listenbrainz`
to submit the scrobbles to the ListenBrainz API, or a file path/pattern to export the
combined scrobbles.

Earlier arguments are the source of the scrobbles: file glob patterns, or `lastfm`/`listenbrainz`.

Loading from Last.fm uses the `LASTFM_*` credentials. Loading from ListenBrainz
uses `LISTENBRAINZ_USERNAME`; the optional `LISTENBRAINZ_API_TOKEN` is sent when
available so private listens and submissions can be accessed.
Use `--start-datetime`, and `--end-datetime` to control the range that is fetched.

```shell
# import one export
just run-command import_scrobbles latest_scrobbles_20261128.json database

# import multiple exports (quoted glob is expanded by the command)
just run-command import_scrobbles 'latest_scrobbles_*.json' database

# combine multiple exports into one file instead of importing them
just run-command import_scrobbles latest_scrobbles_*.json combined_scrobbles.json

# fetch directly from Last.fm
just run-command import_scrobbles lastfm database

# fetch directly from ListenBrainz (defaults to the last 24 hours)
just run-command import_scrobbles listenbrainz database

# fetch a specific range from ListenBrainz
just run-command import_scrobbles listenbrainz database --start-datetime 2026-11-01T00:00:00Z --end-datetime 2026-11-30T23:59:59Z

# submit one export to ListenBrainz
just run-command import_scrobbles latest_scrobbles_20261128.json listenbrainz

# submit multiple exports to ListenBrainz in smaller batches
just run-command import_scrobbles 'latest_scrobbles_*.json' listenbrainz --listenbrainz-batch-size 500
```

## Blackbox Testing

LocalFM includes an end-to-end blackbox testing harness that tests the service externally over HTTP.

### How It Works

1. **Shared PostgreSQL DB Cluster**: A dedicated PostgreSQL container (`localfm-test-postgres`) runs in Podman on a dedicated port (`5533` by default) attached to a Podman network (`localfm-test-net`). The cluster container is shared across test runs and started automatically if not running.
2. **Clean Test Database**: For each test run, the harness dynamically creates a fresh, clean database (e.g., `localfm_test_<unique_id>`) on the shared PostgreSQL cluster.
3. **Dedicated Test Service**: A unique test service instance is launched specifically for the test run, pointed at the clean database with its own dynamic port and isolated music directory. The harness automatically runs migrations and waits for the HTTP endpoint to become healthy.
4. **Automatic Teardown**: Upon test run completion, the dedicated test service is cleanly shut down and the test database is dropped (`WITH (FORCE)`).

### Running Tests

The full test suite runs in parallel by default with `pytest-xdist` (`-n auto`).
Each worker gets its own isolated test databases and blackbox service instances, while
sharing a single PostgreSQL cluster container.

```shell
# Run the full suite in parallel (the default)
uv run pytest

# Run only the blackbox tests in parallel
just test-blackbox

# Run directly via pytest
uv run pytest tests/blackbox

# Choose a specific number of workers
uv run pytest -n 4

# Run serially (for debugging)
uv run pytest -n 0
```

### Shared Cluster Management

You can inspect or control the shared test PostgreSQL cluster container using Just or the CLI:

```shell
just test-cluster-status
just test-cluster-start
just test-cluster-stop
```

### Configuration

The harness can be configured via environment variables:

| Variable | Description | Default |
| --- | --- | --- |
| `LOCALFM_TEST_SERVICE_TYPE` | Service runner: `container`, `process`, or `auto` | `container` |
| `LOCALFM_TEST_DB_PORT` | Mapped host port for shared PostgreSQL container | `5533` |
| `LOCALFM_TEST_PG_CONTAINER` | Podman container name for PostgreSQL cluster | `localfm-test-postgres` |
| `LOCALFM_TEST_PG_IMAGE` | PostgreSQL container image | `docker.io/library/postgres:17-alpine` |
| `LOCALFM_TEST_NETWORK` | Podman network for test containers | `localfm-test-net` |

# TODO

Configure systemd service in homelab.
Make the daily library import use a date range based on last success.
Send notification (how?) when scrobbles fail to import to DB.
  Perhaps a section in the web UI?
Re-import library files on library file change.
Make the server reload on project file change - SIGHUP support?
Auto-fix MP3/AAC metadata when import fails
  Just re-save the metadata
  Or fork the metadata lib to correctly read the older metadata format
  Or force a re-save of the entire music library
