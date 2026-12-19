# Sfera & Rythmos Daily Spotify Playlists

Creates one Spotify playlist per `(station, Weekday|Weekend, play_date)` from the
late-night song SQL views:

- `sfera_late_night_songs`
- `rythmos_late_night_songs`

(Same views/queries as `queries/Query views.sql`.)

## Naming

| View value | Playlist type | Playlist name example |
| :--- | :--- | :--- |
| `is_weekend = 0` | Weekday | `Weekday_Rythmos_2026-12-17` |
| `is_weekend = 1` | Weekend | `Weekend_Sfera_2026-12-12` |

Format: `{Weekday|Weekend}_{Station}_{YYYY-MM-DD}` where the date is the row's
`play_date`. Tracks are deduplicated and kept in first-play (`play_time`) order.

Each playlist description is:
`Sfera and Rythmos Playlist (weekdays & weekends) | <Weekday|Weekend> <Station> <YYYY-MM-DD>`

### Folder limitation (important)

The Spotify Web API has **no folder support**. Playlists cannot be created
inside a folder via the API. This tool creates them directly in your Spotify
library with the exact names above and the folder label in the description.
In the **Spotify desktop app** you can select a playlist, open its `...` menu →
**Move to folder** / drag it into a desktop folder named
`Sfera and Rythmos Playlist (weekdays & weekends)` once; new playlists will
still be created at the library root by future runs.

## Track resolution

For each view row the resolver applies these steps in order and stops at the
first hit:

1. **View row `spotify_id`** — used directly when valid; placeholder values
   (`N/A`, `none`, `null`, empty/whitespace) are ignored.
2. **`tracks` lookup by `(artist, title)`** — case-insensitive lookup that
   returns the stored `spotify_id` when it is valid (also exposes the stored
   ISRCs for step 3).
3. **ISRC resolution** — only when steps 1–2 found no valid `spotify_id`:
   - The ISRC comes from the view row (`sp_isrc`, then `sh_isrc`, or a generic
     `isrc` column). The Sfera view has no ISRC columns, so for Sfera rows the
     `sh_isrc` / `sp_isrc` values are read from the `tracks` row matched by
     artist/title.
   - **DB cross-map (works in dry-run too):** any other `tracks` row with the
     same normalised ISRC (hyphens/spaces removed, uppercased) that has a valid
     `spotify_id` is reused.
   - **Spotify ISRC search (real runs only):** `search_track_by_isrc` queries
     `q=isrc:<12-char ISRC>`, `type=track`, `limit=1` (via
     `SpotipyPlaylistClient.search_track_by_isrc`). Results, including misses,
     are cached per ISRC so each ISRC is searched at most once per run.
4. **Artist/title Spotify search fallback** — `search_track`
   (`track:<title> artist:<artist>` then plain `"<artist> <title>"`), used only
   when no ISRC is available or the ISRC search misses, and only during real
   (non-dry-run) runs.

Rows that still cannot be resolved are listed as unresolved and skipped. A
playlist with zero resolved tracks is skipped and **not** marked processed.

## State & idempotency

Processed playlists are recorded in `spotify_playlists_state.json` (repo root,
gitignored; override with `--state PATH`):

```json
{
  "version": 1,
  "processed": {
    "Weekday_Rythmos_2026-12-17": {
      "playlist_id": "...",
      "station": "Rythmos",
      "playlist_type": "Weekday",
      "play_date": "2026-12-17",
      "track_count": 20,
      "status": "processed",
      "processed_at": "2026-12-18T08:00:00Z"
    }
  }
}
```

- State is saved atomically after **each** successful playlist (temp file +
  fsync + replace), so partial failures keep progress.
- Reruns skip entries with `status == "processed"`, so no duplicate playlists
  are created.
- If a playlist already exists in your Spotify account by exact name but is
  missing from state (e.g. previous crash), it is reused and its items are
  replaced rather than creating a duplicate.
- Failed playlists are not marked processed and are retried on the next run.
- A corrupt state file raises an error instead of silently duplicating
  playlists. Fix it or reset state (see below).

## First-time OAuth setup

`SPOTIFY.CLIENT_ID` and `SPOTIFY.CLIENT_SECRET` are already in
`config_secrets.json` (never commit that file; env vars `SPOTIFY_CLIENT_ID` /
`SPOTIFY_CLIENT_SECRET` also work).

1. In the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard)
   open your app → **Edit Settings** → **Redirect URIs** and add:

   ```
   http://127.0.0.1:8888/callback
   ```

   (Override with env `SPOTIFY_REDIRECT_URI` or `SPOTIFY.REDIRECT_URI` in
   `config_secrets.json`; the override must also be registered in the app.)

2. Run the first real sync (below). A browser opens asking you to authorize the
   scopes `playlist-modify-private playlist-modify-public playlist-read-private`.
3. The token is cached in `.spotify_token_cache` (repo root, gitignored) and
   refreshed automatically on later runs.

If your app already registers a different redirect URI (e.g.
`http://127.0.0.1:8080/callback`), either register
`http://127.0.0.1:8888/callback` in the app and use the default, or override it
per run with `--redirect-uri http://127.0.0.1:8080/callback` (or set env
`SPOTIFY_REDIRECT_URI`, or `"REDIRECT_URI"` under `"SPOTIFY"` in
`config_secrets.json`). The override must belong to the same Spotify app as
`CLIENT_ID` / `CLIENT_SECRET` (exact match), otherwise the authorize page
rejects it and no callback arrives. The URI is a loopback callback used by
Spotipy's temporary local listener during the browser flow (the port must be
free at login time).

For a browserless login, use `--no-browser` (see
[Browserless / manual login](#browserless--manual-login)).

## Browserless / manual login

Use `--no-browser` (or env `SPOTIFY_OPEN_BROWSER=false`; in the JSON config
`"OPEN_BROWSER": "false"` must be a truthy string because falsy JSON values are
skipped). No browser is opened and no local callback server is started.

1. The tool prints the authorization URL.
2. Open that URL in any browser and approve the scopes.
3. Copy the *complete* redirected URL from the address bar (the page itself may
   fail to load, but the URL contains `?code=...`) and paste it at the terminal
   prompt.

The token is then cached in `.spotify_token_cache`; later runs do not prompt.
Delete that file to re-authorize.

```powershell
python run_spotify_playlists.py --no-browser
python run_spotify_playlists.py --no-browser --redirect-uri http://127.0.0.1:8080/callback
```

## Commands

Run from the repository root:

```powershell
# Preview only (no Spotify client, no OAuth, no state written)
python run_spotify_playlists.py --dry-run

# Create/update all unprocessed daily playlists
python run_spotify_playlists.py

# Only one play_date or station
python run_spotify_playlists.py --date 2026-12-17
python run_spotify_playlists.py --station Rythmos --date 2026-12-17

# Reprocess even already-processed playlists (replaces their items)
python run_spotify_playlists.py --force

# Browserless manual login (paste the redirected URL when prompted)
python run_spotify_playlists.py --no-browser
python run_spotify_playlists.py --no-browser --redirect-uri http://127.0.0.1:8080/callback

# Override DB or state path
python run_spotify_playlists.py --db D:\path\to\radio_analytics.db --state .\state.json
```

The database is opened read-only (`mode=ro`). Exit code is `0` on success and
`1` if any playlist failed (failures are logged and remaining playlists still
run).

## Scheduling (daily after the late-night window)

The late-night window is roughly 22:00/23:00–23:59 local time, so schedule the
sync after midnight (e.g. 01:00 or later) or any time once logs are complete.

**Windows Task Scheduler** (daily at 01:30):

```powershell
$action = New-ScheduledTaskAction -Execute "python" `
  -Argument "run_spotify_playlists.py" `
  -WorkingDirectory "D:\Python_Projects\Radio_Scanner"
$trigger = New-ScheduledTaskTrigger -Daily -At 01:30
Register-ScheduledTask -TaskName "Radio Scanner Spotify Playlists" `
  -Action $action -Trigger $trigger
```

**cron** (Linux, daily at 01:30):

```cron
30 1 * * * cd /path/to/Radio_Scanner && /path/to/python run_spotify_playlists.py >> logs/spotify_playlists.log 2>&1
```

Idempotent state makes extra/overlapping runs safe: already processed playlists
are skipped.

## Reset state

To reprocess history, remove the state file (and optionally `--force` if you
want existing playlists overwritten):

```powershell
Remove-Item spotify_playlists_state.json
python run_spotify_playlists.py
```

Deleting the state file alone is safe: existing playlists with matching names
are reused and their tracks replaced (no duplicates). `--force` does the same
for playlists already recorded in state.

To re-authorize Spotify, delete `.spotify_token_cache` and run again.

## Troubleshooting

| Symptom | Likely cause | Fix |
| :--- | :--- | :--- |
| Stuck at authentication / no callback | Redirect URI not registered, or not registered on the same Spotify app as the credentials | Register `http://127.0.0.1:8888/callback` in your app, or pass `--redirect-uri` / set `SPOTIFY_REDIRECT_URI` to an already-registered URI of the same app |
| Browser opens but nothing happens | Callback port blocked or already in use | Use `--no-browser`, or point `--redirect-uri` at another registered redirect port |
| No browser or display available | Cannot open a browser | Use `--no-browser` and paste the complete redirected URL (contains `?code=...`) |
| Prompt never appears / `EOFError` | No stdin available (e.g. scheduled task) | Run once interactively to cache the token in `.spotify_token_cache` |
| "Spotify credentials missing" | `CLIENT_ID` / `CLIENT_SECRET` not set | Set `SPOTIFY.CLIENT_ID` / `SPOTIFY.CLIENT_SECRET` in `config_secrets.json`, or env `SPOTIFY_CLIENT_ID` / `SPOTIFY_CLIENT_SECRET` |
| Need to re-authorize | Cached token stale or revoked | Delete `.spotify_token_cache` |
| Corrupt state / duplicate playlists | Broken or stale state file | Fix or remove `spotify_playlists_state.json` (see [Reset state](#reset-state)) |
