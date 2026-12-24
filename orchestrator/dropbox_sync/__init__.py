"""Copies projects to the user's Dropbox. One way only, off by default.

Uses the Dropbox HTTP API v2. Never writes into a project. For users:
docs/dropbox-sync.md.

    auth.py      log-in (OAuth 2 with PKCE), token.json
    client.py    HTTP: retries, throttle, token refresh
    ignore.py    what to leave out
    scanner.py   walks a project
    hashing.py   the Dropbox content_hash
    state.py     state.db: what was sent, open uploads, runs, errors
    engine.py    config, the loop, one sync, status

Files, all in DROPBOX_SYNC_DIR (data/dropbox) and readable only by the user:
token.json (refresh token; one account for all projects), config.json, state.db.

WHERE IT GOES
/<project>/<path> inside the app's own folder, in Dropbox: Apps/<app>/<project>.
The app can't see anything else there.

CONFIG
SyncConfig in engine.py, changed with PUT /api/dropbox/config. No page of the app
shows it.
    interval_minutes       0       extra check every n minutes, up to 1440; 0 = off
    concurrency            4       uploads at the same time
    chunk_mb               8       multiple of 4, up to 144
    max_file_mb            2048    larger files are skipped
    max_files_per_project  300000  above that, the project isn't sent at all
    allowlist_mode         False   only send the endings in allowlist_exts
    prune                  False   delete in Dropbox what was deleted here
    bandwidth_kbps         0       0 = no limit
    paused                 False

WHAT IS LEFT OUT
Everything one of these matches: a top-level entry that isn't in
Project.dropbox_folders (None = all, "." = the files in the project's root),
DEFAULT_IGNORE_RULES, <project>/.tidier-syncignore, Project.dropbox_ignore,
max_file_mb. The rules are gitignore syntax (pathspec). Links aren't followed or
sent; pipes, sockets and devices are skipped. .env files are NOT left out.

WHEN
After an agent's Write, Edit or Bash: 90 s (300 s above 100,000 files). After the
end of a turn: 20 s. After an attachment: 5 s. After a start of the server: 15 s.
Several in a row share one check, the earliest wins. Turning it on, logging in and
"Sync now" start at once. Changes made outside the app wait for the next of these.

ONE SYNC
1. Scan, in a thread. If two paths differ only in case, the first one is sent and
   the others are reported: Dropbox can't tell them apart.
2. Same size and mtime as in state.db: unchanged. Otherwise compare the
   content_hash, so a file that was only touched isn't sent again.
3. Upload sessions, committed together with finish_batch. A files/upload per file
   would run into too_many_write_operations.
4. Every commit has the local content_hash, so Dropbox refuses a torn upload. Up
   to 150 MB a file is read in one go. A larger one is read while it is sent; if it
   changes meanwhile, it is left for the next run.
5. Open sessions are in state.db, and a restart goes on where it stopped. After 6
   days they start over (Dropbox drops them after 7).
6. With prune, delete_batch. What was in a folder that can't be read, or that is
   empty, like the mount point of a missing disk, stays (SkipStats.unseen).
429 and 5xx are tried again, after Retry-After if there is one. After a 401 the
token is refreshed once. If a file fails, the run is "partial" and error_sample has
the first reason.

Renaming a project moves its folder in Dropbox. Deleting a project, turning it off
and unlinking leave the files there.

LOG-IN
PKCE, so there is no app secret, and the app key isn't one either. link/start with
mode "auto" picks one of these. A log-in that was started is valid for 10 minutes.
  relay   The default. Dropbox only accepts registered return addresses, and every
          installation has another one. So it returns to a static page
          (DROPBOX_RELAY_URL), which sends the browser on to
          <origin>/api/dropbox/callback. The page keeps the origin in
          localStorage and never takes it from the address Dropbox calls.
  direct  With an own DROPBOX_APP_KEY and without DROPBOX_RELAY_URL. Dropbox returns
          to <origin>/api/dropbox/callback.
  code    "Use a code instead": the user copies a code. Needs no return address.
DELETE /api/dropbox/link revokes the token and deletes token.json.

AN OWN DROPBOX APP
1. dropbox.com/developers/apps: create an app, "Scoped access", "App folder".
2. Permissions: files.metadata.read, files.content.read, files.content.write,
   account_info.read. Submit.
3. Redirect URIs: https://<host>:8439/api/dropbox/callback, once for each address
   you open the app with.
4. DROPBOX_APP_KEY=<app key> in .env, then restart.

FOR THE MAINTAINER
The relay page is docs/oauth/dropbox/ in this repository. GitHub Pages serves docs/ of
the branch main, so its address is https://jianpengyao.github.io/tidier/oauth/dropbox/.
That address is a redirect URI of the project's Dropbox app, and installed copies have it
built in (DROPBOX_RELAY_URL in config.py). So the page has to stay where it is. Before the
repository or the account gets another name, register the new address with Dropbox.
Copies up to 1.1.1 have an address that Dropbox doesn't know. They link with a code.
Dropbox wants an app to apply for production status once it has 50 linked users.
"""
