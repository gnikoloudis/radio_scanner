"""CLI: create daily Spotify playlists for Sfera and Rythmos late-night songs.

Reads the ``sfera_late_night_songs`` and ``rythmos_late_night_songs`` SQL views
(see ``queries/Query views.sql``) from the local SQLite database and creates /
updates one playlist per ``(station, Weekday|Weekend, play_date)``:

    Weekday_Rythmos_2026-12-17
    Weekend_Sfera_2026-12-12

``is_weekend = 1`` rows go to ``Weekend_*`` playlists; ``is_weekend = 0`` rows
go to ``Weekday_*`` playlists. Playlists that were already processed are
recorded in ``spotify_playlists_state.json`` so reruns skip them.

When a row has no ``spotify_id``, the resolver tries the track's ISRC first
(``sp_isrc`` / ``sh_isrc`` from the view or ``tracks``, then a DB cross-map,
then a Spotify ``isrc:<ISRC>`` search) before falling back to an artist/title
search.

Folder limitation
-----------------
The Spotify Web API has no folder support. Playlists are created directly in
your Spotify library with the exact names above and a description containing
"Sfera and Rythmos Playlist (weekdays & weekends)". In the Spotify desktop app
you can drag them into a folder with that name.

First-time OAuth setup
----------------------
1. Credentials ``SPOTIFY.CLIENT_ID`` / ``SPOTIFY.CLIENT_SECRET`` are read from
   ``config_secrets.json`` (or env vars ``SPOTIFY_CLIENT_ID`` /
   ``SPOTIFY_CLIENT_SECRET``).

2. Register a Redirect URI in the Spotify Developer Dashboard app that owns
   those credentials. This tool expects
   ``http://127.0.0.1:8888/callback`` by default. Override it with
   ``--redirect-uri URI`` for a single run, the env var
   ``SPOTIFY_REDIRECT_URI``, or ``SPOTIFY.REDIRECT_URI`` in
   ``config_secrets.json``.

   - If your app already registers ``http://127.0.0.1:8080/callback``, either
     pass ``--redirect-uri http://127.0.0.1:8080/callback`` (or set the env /
     config value), or add ``http://127.0.0.1:8888/callback`` to the app's
     Redirect URIs and use the default.
   - The redirect URI must belong to the same app as CLIENT_ID / CLIENT_SECRET,
     otherwise the authorize page rejects it and no callback ever arrives
     (this looks like "stuck at authentication").

3. Run ``python run_spotify_playlists.py --dry-run`` first to preview, then
   ``python run_spotify_playlists.py``. The first real run opens a browser to
   authorize; the token is cached in ``.spotify_token_cache`` (gitignored).

Browserless (manual) login
--------------------------
If no browser is available, or the browser flow hangs waiting for the local
callback server, use ``--no-browser`` (or set ``SPOTIFY_OPEN_BROWSER=false``):

1. The tool prints the authorization URL and waits.
2. Open that URL in any browser and approve access.
3. Copy the *complete* redirected URL from the address bar - the page itself
   may fail to load, but the URL still contains ``?code=...`` - and paste it
   into the terminal prompt.

The token is then cached in ``.spotify_token_cache``, so later runs do not
prompt. Delete that file to force re-authorization.

Examples
--------
    python run_spotify_playlists.py --dry-run
    python run_spotify_playlists.py
    python run_spotify_playlists.py --date 2026-12-17 --station Rythmos
    python run_spotify_playlists.py --force
    python run_spotify_playlists.py --no-browser
    python run_spotify_playlists.py --no-browser --redirect-uri http://127.0.0.1:8080/callback
"""

from __future__ import annotations

import argparse
import logging
import sqlite3
import sys
from pathlib import Path

from src.spotify_playlists import generator as _playlist_generator
from src.spotify_playlists.generator import (
    DEFAULT_STATE_PATH,
    STATION_VIEWS,
    SpotipyPlaylistClient,
    TrackResolver,
    build_spotify_client,
    load_playlist_specs,
    resolve_default_db_path,
    run_playlist_sync,
)

# The OAuth flow can run lazily at the first Spotify API call, so auth failures
# may surface as EOFError (no stdin to paste the redirected URL), OSError, or a
# spotipy ``SpotifyException`` (e.g. a rejected redirect URI) rather than
# RuntimeError. Catch them all for a friendly error instead of a traceback.
_AUTH_ERROR_TYPES: tuple[type[BaseException], ...] = (
    RuntimeError,
    ValueError,
    sqlite3.Error,
    EOFError,
    OSError,
)
_spotify_exc = getattr(_playlist_generator, "SpotifyException", None)
if isinstance(_spotify_exc, type) and _spotify_exc is not Exception:
    _AUTH_ERROR_TYPES += (_spotify_exc,)

_AUTH_HINT = (
    "HINT: If this is an authentication error, check that the redirect URI is "
    "registered in your Spotify app (use --redirect-uri or SPOTIFY_REDIRECT_URI), "
    "try --no-browser to paste the redirected URL manually, or delete "
    ".spotify_token_cache to re-authorize."
)


def _looks_like_auth_error(exc: BaseException) -> bool:
    """True when ``exc`` is likely an OAuth problem (worth the auth hint).

    ``ValueError`` / ``sqlite3.Error`` are ordinary data/database errors and a
    ``RuntimeError`` here means a missing SQL view or missing credentials (both
    already print a clear message), so none of those get the auth hint.
    """
    return not isinstance(exc, (ValueError, sqlite3.Error, RuntimeError))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Create daily Spotify playlists for Sfera and Rythmos late-night songs."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview planned playlists without calling Spotify or writing state.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Reprocess playlists even if they are already marked processed.",
    )
    parser.add_argument(
        "--db",
        default=None,
        help=(
            "SQLite database path (default: DATABASE.SQLITE_DB_PATH or "
            "radio_analytics.db in the repo root)."
        ),
    )
    parser.add_argument(
        "--state",
        default=None,
        help=f"State file path (default: {DEFAULT_STATE_PATH}).",
    )
    parser.add_argument(
        "--date",
        default=None,
        metavar="YYYY-MM-DD",
        help="Only process playlists for this play_date.",
    )
    parser.add_argument(
        "--station",
        choices=[station for station, _view in STATION_VIEWS],
        default=None,
        help="Only process playlists for this station.",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help=(
            "Do not open a browser during Spotify login; print the "
            "authorization URL and prompt for the redirected URL to paste."
        ),
    )
    parser.add_argument(
        "--redirect-uri",
        default=None,
        metavar="URI",
        help=(
            "Override the OAuth redirect URI for this run (e.g. "
            "http://127.0.0.1:8080/callback). Must be registered in your "
            "Spotify app."
        ),
    )
    parser.add_argument(
        "--no-search",
        action="store_true",
        help=(
            "Skip Spotify search and ISRC-search fallbacks; resolve tracks "
            "only from the SQLite database."
        ),
    )
    return parser


def _open_db_readonly(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    # Avoid UnicodeEncodeError on Windows consoles/pipes with narrow code pages.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(errors="replace")
            except Exception:
                pass

    db_path = Path(args.db) if args.db else resolve_default_db_path()
    state_path = Path(args.state) if args.state else DEFAULT_STATE_PATH

    if not db_path.is_absolute():
        db_path = Path.cwd() / db_path
    db_path = db_path.resolve()

    if not db_path.exists():
        print(f"ERROR: SQLite database not found: {db_path}", file=sys.stderr)
        return 1

    conn: sqlite3.Connection | None = None
    try:
        conn = _open_db_readonly(db_path)

        if args.dry_run:
            resolver = TrackResolver(conn=conn)
            specs = load_playlist_specs(conn, resolver=resolver)
            summary = run_playlist_sync(
                specs=specs,
                state_path=state_path,
                dry_run=True,
                force=args.force,
                date_filter=args.date,
                station_filter=args.station,
            )
            return summary.exit_code

        try:
            client: SpotipyPlaylistClient = build_spotify_client(
                open_browser=False if args.no_browser else None,
                redirect_uri=args.redirect_uri,
            )
        except RuntimeError:
            # build_spotify_client already printed a clear error message.
            return 1

        resolver = TrackResolver(
            conn=conn,
            search_fn=None if args.no_search else client.search_track,
            isrc_search_fn=None if args.no_search else client.search_track_by_isrc,
        )
        specs = load_playlist_specs(conn, resolver=resolver)
        summary = run_playlist_sync(
            spotify_client=client,
            specs=specs,
            state_path=state_path,
            dry_run=False,
            force=args.force,
            date_filter=args.date,
            station_filter=args.station,
        )
        return summary.exit_code
    except _AUTH_ERROR_TYPES as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        if _looks_like_auth_error(exc):
            print(_AUTH_HINT, file=sys.stderr)
        return 1
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    sys.exit(main())