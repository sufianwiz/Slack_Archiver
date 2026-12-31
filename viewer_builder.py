"""
Builds the offline Slack viewer from an archive folder's database.

Called automatically after each archive/update (unless turned off). To run it by hand:
    python archiver.py viewer --out FOLDER

Inside the archive folder it writes:
    Viewer/data/      message data the viewer loads (regenerated every run)
    Viewer/thumbs/    small copies of image attachments for fast scrolling (only new ones are made)
    Viewer/avatars/   profile pictures, saved locally so they work offline (only new ones are fetched)
    Open Slack Archive.html

Attachments are not copied: the viewer links to the originals in Database/files, so keep the
whole archive folder together if you move it.
"""

import hashlib
import html
import json
import logging
import os
import re
import shutil
import sqlite3
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import PIL
from PIL import Image, ImageOps

from archiver import SSL_CONTEXT, ArchiveError

TEMPLATE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "viewer_template")

log = logging.getLogger("slack_archiver")

THUMB_MAX = 720  # px; displayed at up to 360px so they stay sharp on high-DPI screens
WEB_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "image/bmp"}
# The only formats opened, whatever a file claims to be. Pillow goes by the contents, and a file made to look like a
# picture could otherwise reach decoders for rare formats that have had serious security holes.
IMAGE_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
# Shrinking a JPEG while decoding it is faster, but not safe with a crafted file before Pillow 13 (CVE-2026-112403).
FAST_JPEG = int(PIL.__version__.split(".")[0]) >= 13

# Keys kept from Slack's legacy "attachments" (link previews, shared messages, integrations)
ATTACHMENT_KEYS = ["color", "pretext", "author_name", "author_link", "title", "title_link", "text", "fields",
                   "footer", "ts", "fallback", "service_name", "from_url", "original_url", "is_msg_unfurl",
                   "is_share", "channel_name"]


# --------------------------------------------------------------------------- helpers

def viewer_url(path_under_db):
    """A path relative to Viewer\\index.html that points at a file inside Database\\."""
    return urllib.parse.quote("../Database/" + path_under_db.replace("\\", "/"))


def url_ext(url, default=".png"):
    ext = os.path.splitext(urllib.parse.urlparse(url).path)[1].lower()
    return ext if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp") else default


def fetch_all(jobs, label):
    """jobs: {url: dest_path}. Downloads the ones not on disk yet; failures fall back to initials in the viewer."""
    todo = {u: d for u, d in jobs.items() if u.startswith("https://") and not os.path.exists(d)}
    if not todo:
        return

    def fetch(item):
        url, dest = item
        try:
            with urllib.request.urlopen(url, timeout=20, context=SSL_CONTEXT) as resp, open(dest + ".part", "wb") as out:
                out.write(resp.read())
            os.replace(dest + ".part", dest)
            return True
        except Exception:
            return False

    with ThreadPoolExecutor(8) as pool:
        ok = sum(pool.map(fetch, todo.items()))
    log.info("  %s: fetched %d/%d new%s", label, ok, len(todo), "" if ok == len(todo) else " (missing ones show initials)")


def make_thumb(src, dest):
    with Image.open(src, formats=IMAGE_FORMATS) as im:
        if FAST_JPEG:
            im.draft("RGB", (THUMB_MAX, THUMB_MAX))
        im = ImageOps.exif_transpose(im)        # phone photos: respect rotation
        im.thumbnail((THUMB_MAX, THUMB_MAX))
        if im.mode not in ("RGB", "RGBA"):
            im = im.convert("RGBA" if ("A" in im.getbands() or im.mode == "P") else "RGB")
        im.save(dest + ".part", "WEBP", quality=80)
    os.replace(dest + ".part", dest)


def image_info(paths, file_id, local_path, mimetype):
    """Returns (display_src, width, height) for an image attachment, or None if it can't be shown as an image."""
    src = os.path.join(paths.db_dir, local_path)
    if not os.path.exists(src):
        return None
    try:
        if mimetype == "image/gif":  # keep animation: show the original
            with Image.open(src, formats=IMAGE_FORMATS) as im:
                return viewer_url(local_path), im.width, im.height
        thumb = os.path.join(paths.viewer_dir, "thumbs", f"{file_id}.webp")
        if not os.path.exists(thumb):
            make_thumb(src, thumb)
        with Image.open(thumb) as im:
            return f"thumbs/{file_id}.webp", im.width, im.height
    except Exception:
        return None


def file_kind(mimetype, filetype):
    mimetype = mimetype or ""
    if filetype == "email":
        return "email"
    if mimetype.startswith("video/"):
        return "video"
    if mimetype.startswith("audio/"):
        return "audio"
    return "file"


# --------------------------------------------------------------------------- build

def build(paths):
    """paths: archiver.ArchivePaths for the archive folder."""
    if not os.path.exists(paths.db):
        raise ArchiveError(f"No archive database in {paths.root} yet. Archive some messages first.")
    VIEWER_DIR = paths.viewer_dir
    DATA_DIR = os.path.join(VIEWER_DIR, "data")
    CHANNEL_DIR = os.path.join(DATA_DIR, "ch")
    THUMB_DIR = os.path.join(VIEWER_DIR, "thumbs")
    AVATAR_DIR = os.path.join(VIEWER_DIR, "avatars")
    EMAIL_DIR = os.path.join(VIEWER_DIR, "emails")
    for d in (CHANNEL_DIR, THUMB_DIR, AVATAR_DIR, EMAIL_DIR):
        os.makedirs(d, exist_ok=True)

    # The viewer's page, styles and scripts (refreshed every build so app updates reach old archives).
    shutil.copyfile(os.path.join(TEMPLATE_DIR, "index.html"), os.path.join(VIEWER_DIR, "index.html"))
    shutil.copytree(os.path.join(TEMPLATE_DIR, "assets"), os.path.join(VIEWER_DIR, "assets"), dirs_exist_ok=True)

    # Quoted, or a folder name containing #, ? or % would be cut short or misread.
    conn = sqlite3.connect("file:" + urllib.parse.quote(paths.db, safe="") + "?mode=ro", uri=True)
    try:
        _build(paths, conn, VIEWER_DIR, DATA_DIR, CHANNEL_DIR, THUMB_DIR, EMAIL_DIR)
    finally:
        conn.close()


def _build(paths, conn, VIEWER_DIR, DATA_DIR, CHANNEL_DIR, THUMB_DIR, EMAIL_DIR):
    meta = dict(conn.execute("SELECT key, value FROM meta"))
    log.info("Building offline viewer for '%s'", meta.get("team"))

    # ---- users
    users, avatar_jobs, user_by_handle = {}, {}, {}
    for uid, raw in conn.execute("SELECT id, raw_json FROM users"):
        u = json.loads(raw)
        p = u.get("profile") or {}
        entry = {"n": p.get("display_name") or p.get("real_name") or u.get("name") or uid,
                 "r": p.get("real_name") or u.get("real_name") or "",
                 "t": p.get("title") or ""}
        if u.get("is_bot") or uid == "USLACKBOT":
            entry["b"] = 1
        if u.get("deleted"):
            entry["d"] = 1
        img = p.get("image_72") or p.get("image_48")
        if img:
            key = p.get("avatar_hash") or hashlib.md5(img.encode()).hexdigest()[:10]
            entry["a"] = f"avatars/{uid}_{key}{url_ext(img, '.jpg')}"
            avatar_jobs[img] = os.path.join(VIEWER_DIR, entry["a"])
        users[uid] = entry
        user_by_handle[u.get("name")] = uid
    me = user_by_handle.get(meta.get("archived_as"))

    # ---- attachments: local copies, thumbnails, dimensions
    files = {}
    # A file shared in several messages has a row for each; MAX picks the downloaded one, else one with a reason.
    rows = [(fid, json.loads(raw), lp, st) for fid, raw, lp, st, _ in conn.execute(
        """SELECT id, raw_json, local_path, download_status,
                  MAX(CASE WHEN download_status = 'ok' THEN 2 WHEN download_status IS NOT NULL THEN 1 ELSE 0 END)
           FROM files GROUP BY id""")]
    images = [(fid, lp, f.get("mimetype")) for fid, f, lp, st in rows
              if st == "ok" and lp and f.get("mimetype") in WEB_IMAGE_TYPES]
    new_thumbs = sum(1 for fid, _, mt in images if mt != "image/gif" and not os.path.exists(os.path.join(THUMB_DIR, f"{fid}.webp")))
    if new_thumbs:
        log.info("  making %d image thumbnails (the first build can take a few minutes)...", new_thumbs)
    with ThreadPoolExecutor(min(8, os.cpu_count() or 4)) as pool:
        img_info = dict(zip([fid for fid, _, _ in images], pool.map(lambda a: image_info(paths, *a), images)))

    for fid, f, local_path, status in rows:
        rec = {"i": fid, "n": f.get("title") or f.get("name") or "file", "s": f.get("size"),
               "m": f.get("mimetype"), "pt": f.get("pretty_type")}
        if status == "ok" and local_path:
            rec["p"] = viewer_url(local_path)
            info = img_info.get(fid)
            if info:
                rec["k"], rec["th"], rec["w"], rec["h"] = "image", info[0], info[1], info[2]
            else:
                rec["k"] = file_kind(f.get("mimetype"), f.get("filetype"))
        else:
            rec["k"] = "missing"
            rec["st"] = (status or "not downloaded").replace("skipped: ", "").replace("error: ", "download failed: ")
            if f.get("is_external") and (f.get("url_private") or "").startswith("http"):
                rec["x"] = f["url_private"]
        if f.get("filetype") == "email":
            sender = (f.get("from") or [{}])[0]
            preview = html.unescape(re.sub(r"<[^>]+>", " ", f.get("preview") or ""))
            rec["em"] = {"s": f.get("subject") or rec["n"], "f": sender.get("name") or sender.get("address") or "",
                         "pv": re.sub(r"\s+", " ", preview).strip()[:300]}
            # Slack saves emails without an extension; give the viewer a .html copy so browsers display it.
            if rec.get("p") and not local_path.lower().endswith((".html", ".htm")):
                copy = os.path.join(EMAIL_DIR, f"{fid}.html")
                if not os.path.exists(copy):
                    shutil.copyfile(os.path.join(paths.db_dir, local_path), copy)
                rec["p"] = f"emails/{fid}.html"
        files[fid] = rec
    log.info("  %d attachments (%d shown as images)", len(files), sum(1 for r in files.values() if r["k"] == "image"))

    # ---- channels + messages
    bot_icon_jobs = {}

    def icon_path(url):
        path = f"avatars/b_{hashlib.md5(url.encode()).hexdigest()[:12]}{url_ext(url)}"
        bot_icon_jobs[url] = os.path.join(VIEWER_DIR, path)
        return path

    def make_record(m):
        rec = {"ts": m["ts"]}
        uid = m.get("user")
        if uid:
            rec["u"] = uid
            if uid not in users and m.get("user_profile"):  # people from other orgs (Slack Connect)
                p = m["user_profile"]
                users[uid] = {"n": p.get("display_name") or p.get("real_name") or uid, "r": p.get("real_name") or "", "t": ""}
                if p.get("image_72"):
                    users[uid]["a"] = icon_path(p["image_72"])
        if m.get("subtype") == "bot_message" or not uid:
            bp = m.get("bot_profile") or {}
            icons = m.get("icons") or bp.get("icons") or {}
            rec["bn"] = m.get("username") or bp.get("name") or "App"
            if icons.get("emoji"):
                rec["bi"] = "e:" + icons["emoji"].strip(":")
            else:
                url = icons.get("image_72") or icons.get("image_48") or icons.get("image_36")
                if url:
                    rec["bi"] = icon_path(url)
        if m.get("bot_id") or (uid and users.get(uid, {}).get("b")):
            rec["app"] = 1
        if m.get("text"):
            rec["t"] = m["text"]
        if m.get("subtype"):
            rec["st"] = m["subtype"]
        if m.get("edited"):
            rec["e"] = 1
        if m.get("files"):
            rec["f"] = [files.get(f.get("id")) or {"i": f.get("id"), "n": f.get("name") or "file", "k": "missing",
                                                    "st": "deleted in Slack" if f.get("mode") == "tombstone" else "not downloaded"}
                        for f in m["files"]]
        if m.get("attachments"):
            rec["a"] = [{k: a[k] for k in ATTACHMENT_KEYS if a.get(k)} for a in m["attachments"]]
        blocks = m.get("blocks") or []
        if blocks and not any(b.get("type") == "rich_text" for b in blocks):
            rec["b"] = compact_blocks(blocks)
        if m.get("reactions"):
            rec["x"] = [[r["name"], r.get("count", len(r.get("users", []))), r.get("users", [])] for r in m["reactions"]]
        if m.get("reply_count"):
            rec["rc"] = m["reply_count"]
            rec["ru"] = m.get("reply_users") or []
        return rec

    channels = []
    total = 0
    for cid, name, ctype, archived, topic, purpose, raw in conn.execute(
            "SELECT id, name, type, is_archived, topic, purpose, raw_json FROM channels"):
        msgs = conn.execute("SELECT ts, thread_ts, raw_json FROM messages WHERE channel_id = ? ORDER BY CAST(ts AS REAL)",
                            (cid,)).fetchall()
        if not msgs:
            continue
        top, replies = [], defaultdict(list)
        for ts, thread_ts, raw_msg in msgs:
            m = json.loads(raw_msg)
            rec = make_record(m)
            if thread_ts and thread_ts != ts:
                replies[thread_ts].append(rec)
                if m.get("subtype") == "thread_broadcast":
                    top.append(dict(rec, bc=thread_ts))
            else:
                top.append(rec)
        parents = {r["ts"] for r in top if "bc" not in r}
        for r in top:
            if r["ts"] in replies and "bc" not in r:
                r["r"] = replies[r["ts"]]
        for thread_ts, reps in replies.items():  # replies whose parent is gone: keep them visible
            if thread_ts not in parents:
                top = [r for r in top if r.get("bc") != thread_ts]  # or one also sent to the channel would show twice
                top.extend(dict(r, op=1) for r in reps)
        top.sort(key=lambda r: float(r["ts"]))

        with open(os.path.join(CHANNEL_DIR, f"{cid}.js"), "w", encoding="utf-8") as out:
            out.write(f"SA.loaded({json.dumps(cid)},")
            json.dump(top, out, ensure_ascii=False, separators=(",", ":"))
            out.write(");\n")

        ch_raw = json.loads(raw)
        entry = {"id": cid, "name": name, "type": ctype, "count": len(msgs),
                 "first": float(msgs[0][0]), "last": float(msgs[-1][0])}
        if archived:
            entry["archived"] = 1
        if topic:
            entry["topic"] = topic
        if purpose:
            entry["purpose"] = purpose
        if ctype == "dm":
            entry["du"] = ch_raw.get("user")
        if ctype == "group_dm":
            handles = (ch_raw.get("name") or "").removeprefix("mpdm-").rsplit("-", 1)[0].split("--")
            entry["mu"] = [user_by_handle.get(h, h) for h in handles if user_by_handle.get(h) != me]
        channels.append(entry)
        total += len(msgs)
    log.info("  %s messages in %d conversations", f"{total:,}", len(channels))

    fetch_all({**avatar_jobs, **bot_icon_jobs}, "profile pictures and app icons")

    # Drop avatar paths that never downloaded so the viewer shows initials right away.
    for u in users.values():
        if u.get("a") and not os.path.exists(os.path.join(VIEWER_DIR, u["a"])):
            del u["a"]

    site_meta = {"team": meta.get("team"), "teamUrl": meta.get("team_url"), "me": me,
                 "built": datetime.now().strftime("%Y-%m-%d %H:%M"), "users": users, "channels": channels}
    with open(os.path.join(DATA_DIR, "meta.js"), "w", encoding="utf-8") as out:
        out.write("window.SA_META = ")
        json.dump(site_meta, out, ensure_ascii=False, separators=(",", ":"))
        out.write(";\n")

    # Drop data files for conversations that no longer exist
    keep = {f"{c['id']}.js" for c in channels}
    for name in os.listdir(CHANNEL_DIR):
        if name not in keep:
            os.remove(os.path.join(CHANNEL_DIR, name))

    with open(paths.launcher, "w", encoding="utf-8") as out:
        out.write('<!doctype html><meta charset="utf-8"><title>Slack Archive</title>'
                  '<meta http-equiv="refresh" content="0; url=Viewer/index.html">'
                  '<a href="Viewer/index.html">Open the Slack archive</a>\n')
    log.info("Viewer ready. Open: %s", paths.launcher)


def compact_blocks(blocks):
    """Keep the readable parts of Block Kit layouts used by apps and workflows."""
    out = []
    for b in blocks:
        t = b.get("type")
        text = (b.get("text") or {}).get("text") if isinstance(b.get("text"), dict) else None
        if t == "header" and text:
            out.append({"y": "h", "t": text})
        elif t == "section":
            fields = [f.get("text") for f in b.get("fields") or [] if f.get("text")]
            if text or fields:
                out.append({"y": "s", "t": text or "", "f": fields})
        elif t == "context":
            parts = [e.get("text") or e.get("alt_text") or "" for e in b.get("elements") or []]
            if any(parts):
                out.append({"y": "c", "t": [p for p in parts if p]})
        elif t == "divider":
            out.append({"y": "d"})
        elif t == "actions":
            labels = [(e.get("text") or {}).get("text") for e in b.get("elements") or [] if isinstance(e.get("text"), dict)]
            if labels:
                out.append({"y": "a", "t": labels})
    return out

