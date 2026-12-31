"""
Slack Archiver - core engine and command line.

Saves every Slack message your token can see into a searchable SQLite database inside an output folder
of your choice. Most people should use the window instead (double-click the "Start Slack Archiver" file).

Command line (for power users):
    python archiver.py sync   --out "D:\\My Slack Archive"          # first run: everything; later: only new
    python archiver.py sync   --out FOLDER --full                    # re-download everything (picks up edits)
    python archiver.py sync   --out FOLDER --no-files --no-viewer
    python archiver.py search --out FOLDER "budget meeting" --channel general --after 2025-01-01
    python archiver.py stats  --out FOLDER
    python archiver.py viewer --out FOLDER                           # rebuild the offline viewer only

The token comes from --token, the SLACK_TOKEN environment variable, or the token saved by the window.
--out defaults to the folder last used in the window.

Inside the output folder:
    Database/slack_archive.db     all messages, channels, users (SQLite, full-text searchable)
    Database/files/YYYY-MM/...    downloaded attachments
    Database/sync.log             log of every run
    Viewer/                       offline Slack-style viewer
    Open Slack Archive.html       double-click to open the viewer
"""

import argparse
import contextlib
import http.client
import json
import logging
import os
import re
import shutil
import sqlite3
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.http_retry.builtin_handlers import RateLimitErrorRetryHandler

ALL_TYPES = "public_channel,private_channel,mpim,im"
PAGE_SIZE = 200

# Errors that mean the whole run can't continue (bad/revoked token, etc.)
FATAL_ERRORS = {"invalid_auth", "not_authed", "token_revoked", "token_expired", "account_inactive",
                "not_allowed_token_type"}

# Plain-English explanations for the errors people actually hit.
FRIENDLY_ERRORS = {
    "invalid_auth": "Slack doesn't recognise this token. Copy the 'User OAuth Token' (starts with xoxp-) again "
                    "from your Slack app's 'OAuth & Permissions' page and paste it in.",
    "not_authed": "No token was sent. Paste your Slack token into the token box.",
    "token_revoked": "This token has been revoked (the app was removed or reinstalled). "
                     "Reinstall the app to your workspace and copy the new token.",
    "token_expired": "This token has expired. Turn off token rotation for the app, reinstall it, and copy the new token.",
    "account_inactive": "The Slack account this token belongs to is deactivated.",
    "missing_scope": "The token is missing a permission (scope). Add every scope listed in the README under "
                     "'User Token Scopes', click 'Reinstall to Workspace', and paste the new token.",
    "not_allowed_token_type": "This kind of token can't be used. Use the 'User OAuth Token' that starts with xoxp-.",
    "ratelimited": "Slack is rate-limiting requests. Wait a few minutes and click Update again.",
}

log = logging.getLogger("slack_archiver")
log.setLevel(logging.INFO)
log.propagate = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS users (
    id           TEXT PRIMARY KEY,
    name         TEXT,
    real_name    TEXT,
    display_name TEXT,
    is_bot       INTEGER,
    deleted      INTEGER,
    raw_json     TEXT
);

CREATE TABLE IF NOT EXISTS channels (
    id          TEXT PRIMARY KEY,
    name        TEXT,
    type        TEXT,          -- public | private | dm | group_dm
    is_archived INTEGER,
    created     TEXT,
    topic       TEXT,
    purpose     TEXT,
    raw_json    TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY,
    channel_id  TEXT NOT NULL,
    ts          TEXT NOT NULL,  -- Slack's message id (unix time with microseconds)
    thread_ts   TEXT,           -- ts of the thread parent (equal to ts for the parent itself)
    user_id     TEXT,           -- user id, or bot id for bot messages
    username    TEXT,           -- name attached to the message (bots / integrations)
    subtype     TEXT,
    text        TEXT,
    search_text TEXT,           -- text + attachment text + file names; what full-text search indexes
    reply_count INTEGER,
    edited_ts   TEXT,
    posted_at   TEXT,           -- local time, 'YYYY-MM-DD HH:MM:SS'
    raw_json    TEXT,           -- the complete message as Slack returned it
    UNIQUE (channel_id, ts)
);
CREATE INDEX IF NOT EXISTS idx_messages_thread ON messages (channel_id, thread_ts);
CREATE INDEX IF NOT EXISTS idx_messages_user   ON messages (user_id);
CREATE INDEX IF NOT EXISTS idx_messages_posted ON messages (posted_at);

CREATE TABLE IF NOT EXISTS files (
    id          TEXT NOT NULL,
    channel_id  TEXT NOT NULL,
    message_ts  TEXT NOT NULL,
    name        TEXT,
    title       TEXT,
    mimetype    TEXT,
    size        INTEGER,
    url_private TEXT,
    permalink   TEXT,
    raw_json    TEXT,
    local_path      TEXT,       -- where the downloaded copy lives (relative to the Database folder)
    download_status TEXT,       -- NULL = not tried yet, 'ok', 'error: ...', or 'skipped: ...'
    PRIMARY KEY (id, channel_id, message_ts)
);

CREATE TABLE IF NOT EXISTS sync_state (
    channel_id     TEXT PRIMARY KEY,
    latest_ts      TEXT,        -- newest top-level message already archived
    last_synced_at TEXT,
    status         TEXT         -- 'ok' or the Slack error that caused it to be skipped
);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5 (
    search_text,
    content = 'messages',
    content_rowid = 'id',
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts (rowid, search_text) VALUES (new.id, new.search_text);
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts (messages_fts, rowid, search_text) VALUES ('delete', old.id, old.search_text);
END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
    INSERT INTO messages_fts (messages_fts, rowid, search_text) VALUES ('delete', old.id, old.search_text);
    INSERT INTO messages_fts (rowid, search_text) VALUES (new.id, new.search_text);
END;

-- Friendly view for browsing in a SQL tool: names instead of ids.
CREATE VIEW IF NOT EXISTS messages_readable AS
SELECT m.id,
       m.posted_at,
       c.name AS channel,
       c.type AS channel_type,
       COALESCE(NULLIF(u.display_name, ''), NULLIF(u.real_name, ''), u.name, m.username, m.user_id) AS author,
       m.text,
       CASE WHEN m.thread_ts IS NOT NULL AND m.thread_ts <> m.ts THEN 1 ELSE 0 END AS is_reply,
       m.reply_count,
       m.thread_ts,
       m.ts,
       m.channel_id,
       m.user_id
FROM messages m
LEFT JOIN channels c ON c.id = m.channel_id
LEFT JOIN users u    ON u.id = m.user_id;
"""


# --------------------------------------------------------------------------- setup

class ArchivePaths:
    """Where everything lives inside the chosen output folder."""

    def __init__(self, out_dir):
        self.root = os.path.abspath(os.path.expanduser(out_dir))
        self.db_dir = os.path.join(self.root, "Database")
        self.db = os.path.join(self.db_dir, "slack_archive.db")
        self.log = os.path.join(self.db_dir, "sync.log")
        self.files_dir = os.path.join(self.db_dir, "files")
        self.viewer_dir = os.path.join(self.root, "Viewer")
        self.launcher = os.path.join(self.root, "Open Slack Archive.html")

    def has_archive(self):
        return os.path.exists(self.db)


class Cancelled(Exception):
    """Raised when the user clicks Stop. Everything saved so far is kept."""


class ArchiveError(Exception):
    """A problem worth showing to the user as-is (already in plain English)."""


def explain_slack_error(e):
    error = e.response.get("error") if hasattr(e, "response") else str(e)
    text = FRIENDLY_ERRORS.get(error, f"Slack returned an error: {error}")
    needed = e.response.get("needed") if hasattr(e, "response") else None
    if needed:
        text += f"  (Missing scope: {needed})"
    return text


def open_db(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        conn.executescript(SCHEMA)
    except sqlite3.OperationalError as e:
        if "fts5" in str(e).lower():
            raise ArchiveError("Your Python's SQLite doesn't support full-text search (FTS5). "
                               "Install Python from python.org and try again.") from e
        raise
    return conn


def ssl_context():
    """Use certifi's certificates when available (python.org's Mac Python has none set up by default)."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()


SSL_CONTEXT = ssl_context()


def make_client(token):
    client = WebClient(token=token, timeout=60, ssl=SSL_CONTEXT)
    # Slack rate-limits history calls; wait out 429s instead of failing.
    client.retry_handlers.append(RateLimitErrorRetryHandler(max_retry_count=20))
    return client


@contextmanager
def log_to_file(paths):
    """Also write this run's log to Database/sync.log in the output folder."""
    os.makedirs(paths.db_dir, exist_ok=True)
    handler = logging.FileHandler(paths.log, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
    log.addHandler(handler)
    try:
        yield
    finally:
        log.removeHandler(handler)
        handler.close()


# --------------------------------------------------------------------------- helpers

def ts_to_local(ts):
    return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")


def paginate(method, key, **kwargs):
    """Yield one page (list) at a time from a cursor-paginated Slack method."""
    cursor = None
    while True:
        resp = method(cursor=cursor, limit=PAGE_SIZE, **kwargs)
        yield resp.get(key, [])
        cursor = (resp.get("response_metadata") or {}).get("next_cursor")
        if not cursor:
            break


def set_meta(conn, key, value):
    conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)", (key, value))


def get_meta(conn, key):
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def best_user_name(u):
    profile = u.get("profile") or {}
    return profile.get("display_name") or profile.get("real_name") or u.get("real_name") or u.get("name") or u.get("id")


def build_search_text(msg):
    parts = [msg.get("text") or ""]
    for att in msg.get("attachments") or []:
        for field in ("pretext", "title", "text", "fallback"):
            if att.get(field):
                parts.append(att[field])
    for f in msg.get("files") or []:
        for field in ("name", "title"):
            if f.get(field):
                parts.append(f[field])
    return "\n".join(p for p in parts if p)


def message_count(conn, channel_id=None):
    if channel_id:
        return conn.execute("SELECT COUNT(*) FROM messages WHERE channel_id = ?", (channel_id,)).fetchone()[0]
    return conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]


def _never_stop():
    return False


def _no_progress(stage, done, total):
    pass


# --------------------------------------------------------------------------- saving

def save_message(conn, channel_id, msg):
    ts = msg["ts"]
    username = (msg.get("username")
                or (msg.get("bot_profile") or {}).get("name")
                or (msg.get("user_profile") or {}).get("real_name"))
    conn.execute(
        """
        INSERT INTO messages (channel_id, ts, thread_ts, user_id, username, subtype, text, search_text,
                              reply_count, edited_ts, posted_at, raw_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT (channel_id, ts) DO UPDATE SET
            thread_ts = excluded.thread_ts, user_id = excluded.user_id, username = excluded.username,
            subtype = excluded.subtype, text = excluded.text, search_text = excluded.search_text,
            reply_count = excluded.reply_count, edited_ts = excluded.edited_ts, raw_json = excluded.raw_json
        WHERE excluded.subtype IS NOT 'tombstone'  -- deleted in Slack since: keep the archived copy
        """,
        (
            channel_id, ts, msg.get("thread_ts"), msg.get("user") or msg.get("bot_id"), username,
            msg.get("subtype"), msg.get("text"), build_search_text(msg), msg.get("reply_count", 0),
            (msg.get("edited") or {}).get("ts"), ts_to_local(ts), json.dumps(msg, ensure_ascii=False),
        ),
    )
    for f in msg.get("files") or []:
        if not f.get("id"):
            continue
        # Upsert only the metadata so a re-sync never forgets an already-downloaded file.
        conn.execute(
            """
            INSERT INTO files (id, channel_id, message_ts, name, title, mimetype, size, url_private, permalink, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (id, channel_id, message_ts) DO UPDATE SET
                name = excluded.name, title = excluded.title, mimetype = excluded.mimetype, size = excluded.size,
                url_private = excluded.url_private, permalink = excluded.permalink, raw_json = excluded.raw_json
            WHERE ? OR files.download_status IS NOT 'ok'  -- keep a saved file's details once Slack deletes or hides it
            """,
            (f["id"], channel_id, ts, f.get("name"), f.get("title"), f.get("mimetype"), f.get("size"),
             f.get("url_private"), f.get("permalink"), json.dumps(f, ensure_ascii=False),
             f.get("mode") not in ("tombstone", "hidden_by_limit")),
        )


def is_thread_parent(msg):
    return msg.get("reply_count", 0) > 0 and msg.get("thread_ts") == msg.get("ts")


# --------------------------------------------------------------------------- sync

def sync_users(client, conn):
    count = 0
    for page in paginate(client.users_list, "members"):
        for u in page:
            profile = u.get("profile") or {}
            conn.execute(
                """
                INSERT OR REPLACE INTO users (id, name, real_name, display_name, is_bot, deleted, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (u["id"], u.get("name"), profile.get("real_name") or u.get("real_name"),
                 profile.get("display_name"), int(bool(u.get("is_bot"))), int(bool(u.get("deleted"))),
                 json.dumps(u, ensure_ascii=False)),
            )
            count += 1
    conn.commit()
    log.info("Saved %d people", count)
    return {u_id: best_user_name(json.loads(raw)) for u_id, raw in conn.execute("SELECT id, raw_json FROM users")}


def channel_type_and_name(ch, user_names):
    if ch.get("is_im"):
        other = ch.get("user")
        return "dm", "DM: " + user_names.get(other, other or "unknown")
    if ch.get("is_mpim"):
        # Slack names group DMs like "mpdm-alice--bob--carol-1"
        raw = ch.get("name") or ""
        members = re.sub(r"^mpdm-|-\d+$", "", raw).split("--")
        return "group_dm", "Group DM: " + ", ".join(m for m in members if m)
    return ("private" if ch.get("is_private") else "public"), ch.get("name") or ch["id"]


def sync_channels(client, conn, types, user_names):
    channels = []
    for page in paginate(client.conversations_list, "channels", types=types, exclude_archived=False):
        for ch in page:
            ctype, name = channel_type_and_name(ch, user_names)
            conn.execute(
                """
                INSERT OR REPLACE INTO channels (id, name, type, is_archived, created, topic, purpose, raw_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (ch["id"], name, ctype, int(bool(ch.get("is_archived"))),
                 ts_to_local(ch["created"]) if ch.get("created") else None,
                 (ch.get("topic") or {}).get("value"), (ch.get("purpose") or {}).get("value"),
                 json.dumps(ch, ensure_ascii=False)),
            )
            channels.append((ch["id"], name, ctype))
    conn.commit()
    log.info("Found %d conversations", len(channels))
    return channels


def sync_thread(client, conn, channel_id, thread_ts):
    try:
        for page in paginate(client.conversations_replies, "messages", channel=channel_id, ts=thread_ts):
            for msg in page:
                save_message(conn, channel_id, msg)
    except SlackApiError as e:
        if e.response.get("error") == "thread_not_found":
            return
        raise


def sync_channel(client, conn, channel_id, full, thread_lookback_days, should_stop=_never_stop):
    state = conn.execute("SELECT latest_ts FROM sync_state WHERE channel_id = ?", (channel_id,)).fetchone()
    previous_latest = state[0] if state else None
    everything = full or not previous_latest
    oldest = "0" if everything else previous_latest
    if not everything and thread_lookback_days > 0:
        # A new reply doesn't show up in history; it only changes the message it answers. So read recent history
        # again to find threads with replies, including messages that had none last time.
        oldest = min(previous_latest, f"{time.time() - thread_lookback_days * 86400:.6f}", key=float)

    def save_point():
        # Stopping mid-channel is safe: sync_state isn't advanced, so the next run redoes this channel.
        conn.commit()
        if should_stop():
            raise Cancelled()

    newest_seen = previous_latest
    for page in paginate(client.conversations_history, "messages", channel=channel_id, oldest=oldest):
        for msg in page:
            if everything or float(msg["ts"]) > float(previous_latest):
                save_message(conn, channel_id, msg)
            if newest_seen is None or float(msg["ts"]) > float(newest_seen):
                newest_seen = msg["ts"]
            if is_thread_parent(msg):
                sync_thread(client, conn, channel_id, msg["ts"])
                save_point()
        save_point()

    conn.execute(
        "INSERT OR REPLACE INTO sync_state (channel_id, latest_ts, last_synced_at, status) VALUES (?, ?, ?, 'ok')",
        (channel_id, newest_seen, datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
    )
    conn.commit()


# --------------------------------------------------------------------------- attachments

class MissingFilesScope(Exception):
    pass


def safe_filename(name, limit=120):
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "file").strip(" .") or "file"
    stem, ext = os.path.splitext(name)
    if len(ext) > 20:  # just a dot somewhere in a long name, not a file type
        stem, ext = name, ""
    return (stem[: limit - len(ext)] + ext).rstrip(" .")


class TokenStaysWithSlack(urllib.request.HTTPRedirectHandler):
    """Python resends the token wherever a download redirects to; drop it if that isn't Slack."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None:
            old_url, new_url = urllib.parse.urlsplit(req.full_url), urllib.parse.urlsplit(newurl)
            same_site = (old_url.scheme, old_url.netloc) == (new_url.scheme, new_url.netloc)
            is_slack = new_url.scheme == "https" and ("." + (new_url.hostname or "")).endswith(".slack.com")
            if not (same_site or is_slack):
                new.remove_header("Authorization")
        return new


DOWNLOADER = urllib.request.build_opener(urllib.request.HTTPSHandler(context=SSL_CONTEXT), TokenStaysWithSlack())


def http_download(url, token, dest, expected_mimetype=None):
    """Download a private Slack file to dest (via a .part file, so partial downloads never look finished)."""
    tmp = dest + ".part"
    try:
        _download_with_retries(url, token, tmp, expected_mimetype)
        os.replace(tmp, dest)
        return os.path.getsize(dest)
    finally:
        with contextlib.suppress(OSError):  # already renamed if it worked
            os.remove(tmp)


def _download_with_retries(url, token, tmp, expected_mimetype):
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(6):
        try:
            with DOWNLOADER.open(request, timeout=120) as resp:
                ctype = resp.headers.get("Content-Type", "")
                # Without files:read Slack answers with its HTML sign-in page instead of the file.
                if "text/html" in ctype and not (expected_mimetype or "").startswith("text/html"):
                    raise MissingFilesScope()
                with open(tmp, "wb") as out:
                    shutil.copyfileobj(resp, out, 1024 * 1024)
                # Python doesn't complain when the connection drops early, so check the whole file came.
                got, expected = os.path.getsize(tmp), resp.headers.get("Content-Length")
                if expected and got != int(expected):
                    raise ConnectionError(f"connection dropped after {got:,} of {int(expected):,} bytes")
            return
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                wait = int(e.headers.get("Retry-After") or 10 * (attempt + 1))
                log.info("    Slack asked us to slow down; waiting %ds", wait)
                time.sleep(wait)
                continue
            raise
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError):
            if attempt == 5:
                raise
            time.sleep(10 * (attempt + 1))
    raise RuntimeError("gave up after repeated rate limiting")


def set_file_status(conn, file_id, status, local_path=None):
    conn.execute("UPDATE files SET download_status = ?, local_path = ? WHERE id = ?", (status, local_path, file_id))


def can_read_files(client, file_id):
    """files.info needs the same files:read scope as downloading, so it shows whether the token has it."""
    try:
        client.files_info(file=file_id)
    except SlackApiError as e:
        return e.response.get("error") != "missing_scope"
    except OSError:  # network trouble says nothing about the token
        pass
    return True


def is_whole_file(url, token, size):
    """Whether a copy of this size is all there is. The size Slack lists can be off, so this asks the file server."""
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    with DOWNLOADER.open(request, timeout=120) as resp:
        return resp.headers.get("Content-Length") == str(size)


def refetch_cut_off_files(client, conn, paths, should_stop=_never_stop, progress=_no_progress):
    """
    Before downloads were checked, one that was cut off could be saved as if it were complete. Look for those once per
    archive and fetch them again. Until that works the old copy stays, and the next update tries again.
    """
    known = get_meta(conn, "cut_off_files")
    if known is not None:
        waiting = json.loads(known)
    else:
        waiting = []
        for file_id, size, local_path in conn.execute(
                "SELECT id, MAX(size), MAX(local_path) FROM files WHERE download_status = 'ok' GROUP BY id"):
            with contextlib.suppress(OSError, TypeError):  # not on disk any more, or Slack gave no size
                if os.path.getsize(os.path.join(paths.db_dir, local_path)) < size:
                    waiting.append(file_id)

    total, repaired, gone = len(waiting), 0, 0
    for i, file_id in enumerate(list(waiting)):
        if should_stop():
            break
        progress("Checking earlier attachments", i, total)
        row = conn.execute("SELECT raw_json, local_path FROM files WHERE id = ? AND download_status = 'ok'", (file_id,)).fetchone()
        try:
            f = json.loads(row[0])
            url, dest = f.get("url_private_download") or f["url_private"], os.path.join(paths.db_dir, row[1])
            if not is_whole_file(url, client.token, os.path.getsize(dest)):
                http_download(url, client.token, dest, f.get("mimetype"))
                repaired += 1
                for made_from_it in (f"thumbs/{file_id}.webp", f"emails/{file_id}.html"):
                    with contextlib.suppress(OSError):
                        os.remove(os.path.join(paths.viewer_dir, made_from_it))
        except (TypeError, KeyError, FileNotFoundError):
            pass  # nothing here to repair any more
        except MissingFilesScope:
            if can_read_files(client, file_id):
                continue  # it's only this file
            break
        except (urllib.error.URLError, http.client.HTTPException, OSError, RuntimeError) as e:
            code = getattr(e, "code", None)
            if code == 429:  # too many requests: the rest can wait for the next update
                break
            if code not in (404, 410):
                continue
            gone += 1
        waiting.remove(file_id)
    set_meta(conn, "cut_off_files", json.dumps(waiting))
    conn.commit()
    if repaired:
        log.info("Attachments: fetched %d again that an earlier version had saved incomplete", repaired)
    if gone:
        log.warning("Attachments: %d saved incomplete by an earlier version are no longer in Slack, so the incomplete copies stay", gone)
    if should_stop():
        raise Cancelled()
    if waiting:
        log.info("Attachments: %d older ones may be incomplete and will be checked again next time", len(waiting))


def download_files(client, conn, paths, should_stop=_never_stop, progress=_no_progress):
    """Download every attachment not yet saved. Safe to interrupt; unfinished files are retried next sync."""
    refetch_cut_off_files(client, conn, paths, should_stop, progress)
    token = client.token
    # A file already downloaded but re-shared in another message: point the new row at the existing copy.
    conn.execute(
        """
        UPDATE files
        SET download_status = 'ok',
            local_path = (SELECT f2.local_path FROM files f2 WHERE f2.id = files.id AND f2.download_status = 'ok')
        WHERE download_status IS NOT 'ok'
          AND id IN (SELECT id FROM files WHERE download_status = 'ok')
        """
    )
    pending = conn.execute(
        """
        SELECT id, raw_json, MIN(message_ts)
        FROM files
        GROUP BY id
        HAVING SUM(CASE WHEN download_status = 'ok' OR download_status LIKE 'skipped%' THEN 1 ELSE 0 END) = 0
        ORDER BY MIN(message_ts)
        """
    ).fetchall()
    if not pending:
        log.info("Attachments: nothing new to download")
        return
    log.info("Attachments: %d to download into %s", len(pending), paths.files_dir)

    done = failed = skipped = 0
    total_bytes = 0
    for i, (file_id, raw, message_ts) in enumerate(pending, 1):
        if should_stop():
            conn.commit()
            raise Cancelled()
        progress("Downloading attachments", i - 1, len(pending))
        f = json.loads(raw or "{}")
        try:
            # Files shared from other orgs (Slack Connect) only come with partial info in messages.
            if f.get("file_access") == "check_file_info" or not (f.get("url_private_download") or f.get("url_private")):
                if f.get("mode") not in ("tombstone", "hidden_by_limit", "external"):
                    f = client.files_info(file=file_id).get("file") or f

            mode = f.get("mode")
            url = f.get("url_private_download") or f.get("url_private")
            reason = ("deleted in Slack" if mode == "tombstone"
                      else "hidden by Slack plan limit" if mode == "hidden_by_limit"
                      else "external link (e.g. Google Drive), nothing to download" if f.get("is_external") or mode == "external"
                      else "no download link" if not url
                      else None)
            if reason:
                set_file_status(conn, file_id, f"skipped: {reason}")
                skipped += 1
                continue

            month = ts_to_local(message_ts)[:7]  # YYYY-MM
            filename = safe_filename(f.get("name") or f.get("title"))
            if f.get("filetype") == "email" and not filename.lower().endswith((".html", ".htm")):
                filename += ".html"  # Slack serves forwarded emails as HTML but names them without an extension
            rel_path = os.path.join("files", month, f"{file_id}_{filename}")
            dest = os.path.join(paths.db_dir, rel_path)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            total_bytes += http_download(url, token, dest, f.get("mimetype"))
            set_file_status(conn, file_id, "ok", rel_path)
            done += 1
        except MissingFilesScope:
            if can_read_files(client, file_id):  # the token is fine; it's only this file
                set_file_status(conn, file_id, "error: Slack sent a web page instead of the file")
                conn.commit()
                failed += 1
                log.warning("    could not download %s (%s): Slack sent a web page instead of the file",
                            file_id, f.get("name"))
                continue
            conn.commit()
            log.error("Slack returned a sign-in page instead of the file. The token is missing the files:read "
                      "scope: add it under 'OAuth & Permissions', click 'Reinstall to Workspace', and paste the new token. "
                      "Messages were archived fine; only attachments were skipped.")
            return
        except (SlackApiError, urllib.error.URLError, http.client.HTTPException, OSError, RuntimeError) as e:
            detail = e.response.get("error") if isinstance(e, SlackApiError) else str(e)
            set_file_status(conn, file_id, f"error: {detail}")
            failed += 1
            log.warning("    could not download %s (%s): %s", file_id, f.get("name"), detail)
        conn.commit()
        if i % 25 == 0:
            log.info("    %d/%d attachments processed (%.1f MB so far)", i, len(pending), total_bytes / 1e6)

    conn.commit()
    progress("Downloading attachments", len(pending), len(pending))
    log.info("Attachments: %d downloaded (%.1f MB), %d skipped, %d failed (failed ones are retried next time)",
             done, total_bytes / 1e6, skipped, failed)


def run_sync(client, conn, paths, full=False, types=ALL_TYPES, thread_lookback_days=30, with_files=True,
             should_stop=_never_stop, progress=_no_progress):
    progress("Connecting to Slack", 0, 0)
    auth = client.auth_test()

    # Never mix two workspaces in one archive folder.
    existing_team = get_meta(conn, "team_id")
    if existing_team and auth.get("team_id") and existing_team != auth.get("team_id"):
        raise ArchiveError(f"This folder already holds an archive of a different workspace "
                           f"('{get_meta(conn, 'team')}'). Choose a different output folder for '{auth.get('team')}'.")

    set_meta(conn, "team", auth.get("team"))
    set_meta(conn, "team_id", auth.get("team_id"))
    set_meta(conn, "team_url", auth.get("url"))
    set_meta(conn, "archived_as", auth.get("user"))
    conn.commit()
    log.info("Connected to workspace '%s' as %s", auth.get("team"), auth.get("user"))
    if (client.token or "").startswith("xoxb-"):
        log.warning("This is a bot token: only channels the bot has been added to can be archived. "
                    "A user token (xoxp-) sees everything you can see.")

    total_before = message_count(conn)
    progress("Reading people", 0, 0)
    user_names = sync_users(client, conn)
    progress("Reading conversation list", 0, 0)
    channels = sync_channels(client, conn, types, user_names)

    skipped = []
    for i, (channel_id, name, ctype) in enumerate(channels, 1):
        if should_stop():
            raise Cancelled()
        progress("Archiving conversations", i - 1, len(channels))
        before = message_count(conn, channel_id)
        try:
            sync_channel(client, conn, channel_id, full, thread_lookback_days, should_stop)
        except SlackApiError as e:
            error = e.response.get("error")
            if error in FATAL_ERRORS:
                raise
            conn.rollback()
            conn.execute(
                "INSERT INTO sync_state (channel_id, last_synced_at, status) VALUES (?, ?, ?) "
                "ON CONFLICT (channel_id) DO UPDATE SET last_synced_at = excluded.last_synced_at, status = excluded.status",
                (channel_id, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), error),
            )
            conn.commit()
            skipped.append((name, error))
            log.warning("[%d/%d] %-40s skipped (%s)", i, len(channels), name, error)
            continue
        added = message_count(conn, channel_id) - before
        log.info("[%d/%d] %-40s +%d new", i, len(channels), name, added)
    progress("Archiving conversations", len(channels), len(channels))

    log.info("Messages done. %d new messages (%d total in archive).",
             message_count(conn) - total_before, message_count(conn))
    if skipped:
        log.info("%d conversations were skipped (usually ones you no longer have access to).", len(skipped))
        if any(error == "missing_scope" for _, error in skipped):
            log.warning(FRIENDLY_ERRORS["missing_scope"])

    if with_files:
        download_files(client, conn, paths, should_stop, progress)


def archive(token, out_dir, full=False, include_dms=True, with_files=True, build_viewer=True,
            thread_lookback_days=30, should_stop=_never_stop, progress=_no_progress):
    """Everything the Update button does. Raises ArchiveError (plain-English), Cancelled, or other errors."""
    token = (token or "").strip()
    if not token:
        raise ArchiveError("Paste your Slack token first.")
    if not token.startswith("xox"):
        raise ArchiveError("That doesn't look like a Slack token. It should start with xoxp- "
                           "(copy the 'User OAuth Token' from your Slack app's 'OAuth & Permissions' page).")
    paths = ArchivePaths(out_dir)
    os.makedirs(paths.root, exist_ok=True)
    types = ALL_TYPES if include_dms else "public_channel,private_channel"

    with log_to_file(paths):
        log.info("=== %s archive into %s", "Updating" if paths.has_archive() else "Creating", paths.root)
        conn = open_db(paths.db)
        try:
            run_sync(make_client(token), conn, paths, full=full, types=types,
                     thread_lookback_days=thread_lookback_days, with_files=with_files,
                     should_stop=should_stop, progress=progress)
        except SlackApiError as e:
            raise ArchiveError(explain_slack_error(e)) from e
        finally:
            conn.close()

        if build_viewer:
            import viewer_builder
            progress("Building offline viewer", 0, 0)
            viewer_builder.build(paths)
        log.info("All done.")
    return paths


# --------------------------------------------------------------------------- search & stats

def to_fts_query(query):
    """Turn plain words into an FTS5 query: every word must appear; a trailing * means prefix match."""
    terms = []
    for word in query.split():
        prefix = word.endswith("*")
        word = word.rstrip("*").replace('"', '""')
        if word:
            terms.append(f'"{word}"' + ("*" if prefix else ""))
    return " ".join(terms)


def readable(text, user_names):
    """Replace Slack markup like <@U123>, <#C123|general>, <http://x|label> with plain text."""
    if not text:
        return ""
    text = re.sub(r"<@([UW][A-Z0-9]+)(?:\|[^>]*)?>", lambda m: "@" + user_names.get(m.group(1), m.group(1)), text)
    text = re.sub(r"<#[CG][A-Z0-9]+\|([^>]*)>", r"#\1", text)
    text = re.sub(r"<!(here|channel|everyone)[^>]*>", r"@\1", text)
    text = re.sub(r"<(https?://[^|>]+)\|([^>]+)>", r"\2 (\1)", text)
    text = re.sub(r"<(https?://[^>]+)>", r"\1", text)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")


def permalink(team_url, channel_id, ts, thread_ts):
    if not team_url:
        return ""
    link = f"{team_url.rstrip('/')}/archives/{channel_id}/p{ts.replace('.', '')}"
    if thread_ts and thread_ts != ts:
        link += f"?thread_ts={thread_ts}&cid={channel_id}"
    return link


def cmd_search(args, paths):
    if not paths.has_archive():
        print(f"No archive in {paths.root} yet. Run a sync first.")
        return 1
    conn = open_db(paths.db)
    user_names = {u_id: best_user_name(json.loads(raw)) for u_id, raw in conn.execute("SELECT id, raw_json FROM users")}
    team_url = get_meta(conn, "team_url")

    where = ["messages_fts MATCH ?"]
    params = [args.query if args.raw else to_fts_query(args.query)]
    if args.channel:
        where.append("c.name LIKE ?")
        params.append(f"%{args.channel.lstrip('#')}%")
    if args.user:
        where.append("(u.name LIKE ? OR u.real_name LIKE ? OR u.display_name LIKE ? OR m.username LIKE ?)")
        params += [f"%{args.user}%"] * 4
    if args.after:
        where.append("m.posted_at >= ?")
        params.append(args.after)
    if args.before:
        where.append("m.posted_at < ?")
        params.append(args.before)
    order = "m.posted_at DESC" if args.newest else "bm25(messages_fts)"

    sql = f"""
        SELECT m.posted_at, c.name, COALESCE(NULLIF(m.text, ''), m.search_text),
               m.channel_id, m.ts, m.thread_ts,
               COALESCE(NULLIF(u.display_name, ''), NULLIF(u.real_name, ''), u.name, m.username, m.user_id)
        FROM messages_fts
        JOIN messages m      ON m.id = messages_fts.rowid
        LEFT JOIN channels c ON c.id = m.channel_id
        LEFT JOIN users u    ON u.id = m.user_id
        WHERE {' AND '.join(where)}
        ORDER BY {order}
        LIMIT ?
    """
    try:
        rows = conn.execute(sql, params + [args.limit]).fetchall()
    except sqlite3.OperationalError as e:
        print(f"Search error: {e}")
        return 1

    for posted_at, channel, text, channel_id, ts, thread_ts, author in rows:
        reply = "  (thread reply)" if thread_ts and thread_ts != ts else ""
        print(f"{posted_at}  {channel or channel_id}  —  {author or 'unknown'}{reply}")
        body = readable(text, user_names)
        if not args.full_text and len(body) > 400:
            body = body[:400] + "…"
        for line in body.splitlines() or [""]:
            print("    " + line)
        for name, local_path, status in conn.execute(
                "SELECT name, local_path, download_status FROM files WHERE channel_id = ? AND message_ts = ?",
                (channel_id, ts)):
            where = os.path.join(paths.db_dir, local_path) if local_path else f"not downloaded ({status or 'pending'})"
            print(f"    [file] {name}  ->  {where}")
        link = permalink(team_url, channel_id, ts, thread_ts)
        if link:
            print("    " + link)
        print()
    print(f"{len(rows)} result(s)" + (f" (limit {args.limit}; use --limit to see more)" if len(rows) == args.limit else ""))
    return 0


def cmd_stats(args, paths):
    if not paths.has_archive():
        print(f"No archive in {paths.root} yet. Run a sync first.")
        return 1
    conn = open_db(paths.db)
    q = lambda sql, *p: conn.execute(sql, p).fetchall()
    print(f"Database:   {paths.db}")
    print(f"Workspace:  {get_meta(conn, 'team')}  (archived as {get_meta(conn, 'archived_as')})")
    print(f"Messages:   {message_count(conn):,}")
    print(f"Channels:   {q('SELECT COUNT(*) FROM channels')[0][0]:,}")
    print(f"Users:      {q('SELECT COUNT(*) FROM users')[0][0]:,}")
    n_files, n_ok, n_skip, n_err, size = q(
        """SELECT COUNT(*), SUM(s = 'ok'), SUM(s LIKE 'skipped%'), SUM(s LIKE 'error%'), SUM(CASE WHEN s = 'ok' THEN size END)
           FROM (SELECT MAX(download_status) AS s, MAX(size) AS size FROM files GROUP BY id)""")[0]
    print(f"Files:      {n_files:,} attachments: {n_ok or 0:,} downloaded ({(size or 0) / 1e6:,.1f} MB), "
          f"{n_skip or 0:,} skipped, {n_err or 0:,} failed, "
          f"{n_files - (n_ok or 0) - (n_skip or 0) - (n_err or 0):,} pending")
    first, last = q("SELECT MIN(posted_at), MAX(posted_at) FROM messages")[0]
    print(f"Range:      {first}  ->  {last}")
    print(f"Last sync:  {q('SELECT MAX(last_synced_at) FROM sync_state')[0][0]}")
    print("\nBusiest conversations:")
    for name, count in q("""SELECT c.name, COUNT(*) FROM messages m JOIN channels c ON c.id = m.channel_id
                            GROUP BY m.channel_id ORDER BY 2 DESC LIMIT 10"""):
        print(f"  {count:>8,}  {name}")
    skipped = q("""SELECT c.name, s.status FROM sync_state s LEFT JOIN channels c ON c.id = s.channel_id
                   WHERE s.status <> 'ok'""")
    if skipped:
        print("\nSkipped conversations:")
        for name, status in skipped:
            print(f"  {name}: {status}")
    return 0


def cmd_sync(args, paths):
    import app_settings
    token = args.token or os.environ.get("SLACK_TOKEN") or app_settings.load().get("token")
    if not token:
        print("No token. Pass --token xoxp-..., set the SLACK_TOKEN environment variable, or save one in the window.")
        return 1
    try:
        archive(token, paths.root, full=args.full, include_dms=not args.no_dms, with_files=not args.no_files,
                build_viewer=not args.no_viewer, thread_lookback_days=args.thread_lookback_days)
    except ArchiveError as e:
        log.error("%s", e)
        return 1
    except KeyboardInterrupt:
        log.warning("Interrupted. Everything saved so far is kept; the next sync picks up where it left off.")
        return 1
    return 0


def cmd_viewer(args, paths):
    import viewer_builder
    try:
        viewer_builder.build(paths)
    except ArchiveError as e:
        log.error("%s", e)
        return 1
    return 0


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # emoji-safe on Windows consoles
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S"))
    log.addHandler(handler)

    parser = argparse.ArgumentParser(description="Archive Slack messages into a searchable SQLite database.")
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--out", help="archive folder (default: the folder last used in the window)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_sync = sub.add_parser("sync", parents=[common], help="download messages into the archive")
    p_sync.add_argument("--token", help="Slack user token (xoxp-...)")
    p_sync.add_argument("--full", action="store_true", help="re-download everything instead of only new messages")
    p_sync.add_argument("--no-dms", action="store_true", help="skip direct messages and group DMs")
    p_sync.add_argument("--no-files", action="store_true", help="don't download attachments this run")
    p_sync.add_argument("--no-viewer", action="store_true", help="don't rebuild the offline viewer afterwards")
    p_sync.add_argument("--thread-lookback-days", type=int, default=30,
                        help="re-check threads started in the last N days for new replies (default 30, 0 = off)")
    p_sync.set_defaults(func=cmd_sync)

    p_search = sub.add_parser("search", parents=[common], help="full-text search the archive")
    p_search.add_argument("query", help="words to find (all must match; word* for prefix)")
    p_search.add_argument("--channel", help="only conversations whose name contains this")
    p_search.add_argument("--user", help="only authors whose name contains this")
    p_search.add_argument("--after", help="only messages on/after this date, e.g. 2025-01-31")
    p_search.add_argument("--before", help="only messages before this date")
    p_search.add_argument("--newest", action="store_true", help="sort newest first instead of by relevance")
    p_search.add_argument("--limit", type=int, default=25, help="max results (default 25)")
    p_search.add_argument("--full-text", action="store_true", help="show whole messages, not truncated")
    p_search.add_argument("--raw", action="store_true",
                          help='pass the query straight to SQLite FTS5 (supports OR, NOT, NEAR, "phrases")')
    p_search.set_defaults(func=cmd_search)

    p_stats = sub.add_parser("stats", parents=[common], help="summary of what's in the archive")
    p_stats.set_defaults(func=cmd_stats)

    p_viewer = sub.add_parser("viewer", parents=[common], help="rebuild the offline viewer")
    p_viewer.set_defaults(func=cmd_viewer)

    args = parser.parse_args()
    out = args.out
    if not out:
        import app_settings
        out = app_settings.load().get("output_dir")
    if not out:
        parser.error("--out FOLDER is required (no folder saved from the window yet)")
    sys.exit(args.func(args, ArchivePaths(out)))


if __name__ == "__main__":
    main()
