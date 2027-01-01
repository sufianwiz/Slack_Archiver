# Slack Archiver

![Slack Archiver: your Slack messages, saved on your computer](docs/social-preview.png)

Save a private copy of your Slack messages on your own computer: every channel you're in, your direct
messages, thread replies, and attachments (photos, PDFs, files). You get:

- **An offline viewer** that looks like Slack and opens in any web browser. No internet or Slack login needed.
- **Search** across everything.
- **Updates**: run it again any time and it only fetches what's new.

No coding needed. Setup takes about 15 minutes the first time; after that, updating is one click.

> **Is this allowed?** It only saves what you can already see in Slack with your own account. Some
> companies have rules about exporting work data, so check your company's policy if you're not sure.
> If your workspace only lets admins install apps, you may need to ask an admin to approve the app in step 2.

---

## Contents

1. [Install Python (one time)](#1-install-python-one-time)
2. [Get your Slack token (one time)](#2-get-your-slack-token-one-time)
3. [Open Slack Archiver and make your first archive](#3-open-slack-archiver-and-make-your-first-archive)
4. [Open the offline viewer](#4-open-the-offline-viewer)
5. [Updating later](#5-updating-later)
6. [Keep your token private](#6-keep-your-token-private)
7. [Troubleshooting](#7-troubleshooting)
8. [For power users](#8-for-power-users)

---

## 1. Install Python (one time)

Slack Archiver runs on Python, a free program.

**On Windows you can skip this step** and use `Slack Archiver.exe`, which has everything built in.

### Windows

1. Go to **https://www.python.org/downloads/** and click the big yellow **Download Python** button.
2. Open the downloaded file.
3. **Important:** on the first screen, tick **"Add python.exe to PATH"** at the bottom. Then click **Install Now**.
4. When it says "Setup was successful", close it.

### Mac

1. Go to **https://www.python.org/downloads/** and click **Download Python**.
2. Open the downloaded `.pkg` file and click through the installer.
3. When it finishes, a Finder window may open; you can close it.

(Please use the python.org installer even if you already have Python from somewhere else; it includes
everything the app's window needs. Python 3.9 and 3.10 also work, but 3.11 or newer is safer: the app opens your
pictures with Pillow, and Pillow's latest security fixes need it.)

---

## 2. Get your Slack token (one time)

A *token* is a long password-like code that gives Slack Archiver, or any third-party app, permission to read your messages. You make one by creating a small private "app" in Slack. 

1. Open **https://api.slack.com/apps** in your browser and sign in to Slack if asked.
2. Click **Create New App** → **From a manifest**.
3. Pick your work **workspace** from the list and click **Next**.
4. You'll see a text box. Click the **YAML** tab, delete everything in the box, and paste in exactly this:

   ```yaml
   display_information:
     name: My Slack Archiver
   oauth_config:
     scopes:
       user:
         - channels:read
         - channels:history
         - groups:read
         - groups:history
         - im:read
         - im:history
         - mpim:read
         - mpim:history
         - users:read
         - files:read
   settings:
     org_deploy_enabled: false
     socket_mode_enabled: false
     token_rotation_enabled: false
   ```

5. Click **Next**, then **Create**.
6. In the left menu, click **OAuth & Permissions**.
7. Click **Install to Workspace** (it may say **Request to Install** if your company requires admin approval;
   in that case wait for the approval email, then come back here). Click **Allow**.
8. Back on the **OAuth & Permissions** page you'll now see **User OAuth Token**. It starts with `xoxp-`.
   Click **Copy**.

That's your token - be sure to keep it private.

<details>
<summary>Prefer to add the permissions by hand instead of pasting the manifest?</summary>

Choose **Create New App → From scratch**, name it, pick your workspace. Then go to **OAuth & Permissions**,
scroll to **Scopes → User Token Scopes** (not "Bot Token Scopes") and add each of these:

| Scope | What it lets the app read |
|---|---|
| `channels:read`, `channels:history` | Public channels and their messages |
| `groups:read`, `groups:history` | Private channels you're a member of |
| `im:read`, `im:history` | Your direct messages |
| `mpim:read`, `mpim:history` | Your group DMs |
| `users:read` | People's names and profile pictures |
| `files:read` | Attachments |

Then scroll up and click **Install to Workspace** → **Allow**, and copy the **User OAuth Token** (`xoxp-...`).
</details>

The app can only **read** — it can't post, delete or change anything in Slack, and it only sees what your own
account can see.

---

## 3. Open Slack Archiver and make your first archive

1. **Download Slack Archiver:** on this project's GitHub page, click the green **Code** button →
   **Download ZIP**. Open the downloaded ZIP and drag the folder inside it somewhere permanent, for example
   onto your **Desktop** (on Windows, use **Extract All** — don't run it from inside the ZIP).
2. Open it and double-click:
   - **Windows:** `Slack Archiver.exe` (no Python needed), or `Start Slack Archiver (Windows).bat` if you installed Python.
     (The first time, Windows may say it "protected your PC", because the program isn't signed. Click
     **More info** → **Run anyway**, or use the `.bat` file instead.)
   - **Mac:** `Start Slack Archiver (Mac).command`
     (The first time, Mac may say it "can't be opened". Right-click the file → **Open** → **Open**.
     See [Troubleshooting](#7-troubleshooting) if it says you don't have permission.)

   With the `.bat` or `.command` file, the **first time**, a black/white text window appears and installs a few things (about a minute; needs
   internet). After that, the Slack Archiver window opens. Later starts are quick.

3. In the Slack Archiver window:
   - **Box 1:** paste your token (click **Paste**, or click in the box and press Ctrl+V / ⌘V).
     Leave **Remember on this computer** ticked only if you are using your own PC. This saves you from retrieving your token
     again next time from **https://api.slack.com/apps**.
   - **Box 2:** click **Browse…** and choose (or create) a folder for your archive, for example
     `Documents\Slack Archive`. Everything goes into this folder.
   - **Options:** the defaults are fine. Untick **Download attachments** if you're short on disk space
     (you can tick it again later and the next update will download them).
4. Click **Start archive**.

The log at the bottom shows what's happening. The first archive can take anywhere from a few minutes to a few
hours on a big workspace, because Slack only lets apps download so fast. You can keep using your computer.
If you need to stop, click **Stop** (or just close the window); nothing is lost, and the next run continues from where it left off.

When it says **Finished**, your archive is ready to view!

---

## 4. Open the offline viewer

Click **Open viewer** in the Slack Archiver window. Or, in your archive folder, double-click
**`Open Slack Archive.html`**. It opens in your web browser.

What you can do in the viewer:
- Browse channels, DMs, and group DMs in the sidebar, just like Slack.
- Click "replies" to open a thread.
- Click photos to see them full size (arrow keys move between photos). Videos and audio play inline;
  PDFs and other files open from their cards.
- **Search** with the box at the top (shortcut: `/` or Ctrl+K). Try `from:alex`, `in:general`, or
  `"exact phrase"`.
- **Jump to** a date in any channel. Switch light/dark theme at the bottom of the sidebar.

The viewer works without internet. If you copy or move your archive (to a USB drive, a new computer…),
**move the whole archive folder together**.

---

## 5. Updating later

Double-click the Start file again. Your token and folder are already filled in, and the button now says
**Update archive**. Click it. Only new messages, new thread replies, and new attachments are downloaded, so
updates are usually quick. The viewer is rebuilt automatically.

Do this as often as you like: daily, weekly, or monthly.

A few things to know:
- **Edits** to old messages aren't picked up by a normal update, and neither are new **replies** to messages
  more than 30 days old. To refresh everything, tick **Re-download everything** (slow).
- **Deleted messages** stay in your archive if they were archived before being deleted.
- **One workspace per folder.** If you're in several Slack workspaces, make a token for each one and use a
  different archive folder for each. (The app refuses to mix two workspaces in one folder.)

### Getting a newer version of Slack Archiver

1. Close Slack Archiver, then download the new version as in
   [section 3](#3-open-slack-archiver-and-make-your-first-archive), step 1.
2. Use the new folder from now on. Don't copy the new files over the old ones: the app would keep using the older
   packages in the old folder's `.venv`.
3. Start it and click **Update archive**. Your archive folder is already filled in, and so is your token if you
   let the app remember it.

Once that works, you can delete the old folder, as long as your archive isn't inside it.

If you update with `git pull` instead, close Slack Archiver first. Windows doesn't let git replace a program that is
running, so the update would stop partway.

**If your archive is from before December 31, 2026:** earlier versions could miss replies to messages that had none
when they were archived, and could save an attachment incomplete if the connection dropped. The first update with
the new version fetches incomplete attachments again. To recover missed replies on messages more than 30 days old,
run it once with **Re-download everything** ticked.

---

## 6. Keep your token private

Your token works like a password to your Slack messages.

- **Never** send it to anyone, post it, or put it in a shared document.
- To share Slack Archiver with friends, just send them the link to this GitHub page. Your token is
  **not** stored in the app folder. (If you'd rather send the folder itself, delete the `.venv` folder
  inside before zipping it — it's big, specific to your computer, and gets recreated automatically.)
- If you tick **Remember on this computer**, the token is saved in a settings file in your user profile:
  - Windows: `%APPDATA%\SlackArchiver\settings.json`
  - Mac: `~/Library/Application Support/SlackArchiver/settings.json`

  Untick **Remember** and close the app to remove it, or delete that file.
- Your **archive folder** contains your messages, so treat it as private too. It never contains the token.
- **If your token ever leaks:** go to https://api.slack.com/apps → your app → **OAuth & Permissions** →
  **Revoke Tokens** (or delete the app under **Basic Information**). Then reinstall and copy a fresh token.

---

## 7. Troubleshooting

**"Python 3.9 or newer was not found"** (Windows)
Install Python from python.org (step 1) and make sure **"Add python.exe to PATH"** was ticked. If you forgot,
run the installer again, choose **Modify** → **Next**, tick **Add Python to environment variables**, and finish.
Then double-click the Start file again.

**Windows shows "Windows protected your PC"**
Click **More info** → **Run anyway**. (It appears for any downloaded `.bat` file.)

**Mac: "cannot be opened because it is from an unidentified developer"**
Right-click (or Control-click) the `.command` file → **Open** → **Open**. You only need to do this once.

**Mac: "you don't have the necessary access privileges" / nothing happens**
The file lost its "can run" permission while being copied or zipped. Open **Terminal** (press ⌘+Space, type
Terminal, press Return), type `chmod +x ` (with a space at the end), drag the `.command` file into the Terminal
window, and press Return. Then double-click it again.

**"Installing packages failed"**
Check your internet connection. Some networks may block Python downloads; try again on your home network.
If it keeps failing, delete the `.venv` folder inside `Slack_Archiver` and try again.

**"Slack doesn't recognise this token" (invalid_auth)**
The token was copied wrong. Copy it again from https://api.slack.com/apps → your app →
**OAuth & Permissions** → **User OAuth Token** (starts with `xoxp-`, not `xoxb-`). Use **Show** in the app to
check there are no extra spaces.

**"This token has been revoked" / "expired"**
The app was removed or reinstalled. Go to **OAuth & Permissions**, click **Reinstall to Workspace**, and copy
the new token. If it keeps expiring, make sure **token rotation** is off for the app (it should be off if you used the
manifest above).

**"The token is missing a permission (scope)" / "missing_scope"**
Go to **OAuth & Permissions** → **User Token Scopes**, add any of the 10 scopes from step 2 that are missing,
click **Reinstall to Workspace** at the top, then copy the new token and paste it into the app.

**"Slack returned a sign-in page instead of the file"**
Messages were saved, but attachments need the `files:read` scope. Add it as described above.

**"Slack sent a web page instead of the file"**
This is about that one attachment, not your token. Each update tries it again. If it keeps failing, check that the
file still opens in Slack.

**"Request to Install" / my company requires approval**
Your workspace admins must approve new apps. Click **Request to Install**, add a short note (for example
"read-only personal archive of my own messages"), and wait for approval. Some companies won't allow it; in
that case this tool can't be used there.

**Some conversations say "skipped"**
Usually ones you've left or no longer have access to. Everything else is still archived.

**Only the last 90 days of messages appear**
On Slack's free plan, older messages are hidden from apps as well as from you.

**It's very slow**
That's likely Slack's speed limit, not your computer. Leave it running; you can click Stop and continue later.

**The window doesn't open (Windows), or it opens and closes immediately**
Open the `Slack_Archiver` folder, click the address bar, type `cmd`, press Return, and run:

```
.venv\Scripts\python.exe slack_archiver_gui.py
```

Any error will appear in that window. If it says something about **tkinter** or **Tk**, re-run the python.org
installer, choose **Modify**, and make sure **tcl/tk and IDLE** is ticked.

**"This folder already holds an archive of a different workspace"**
Each workspace needs its own archive folder. Click **Browse…** and pick a new folder.

**Where's the log?**
Every run is also written to `Database/sync.log` inside your archive folder.

---

## 8. For power users

### What's in the archive folder

```
Your archive folder/
├── Open Slack Archive.html     double-click to open the viewer
├── Viewer/                     the offline viewer (rebuilt after each update)
└── Database/
    ├── slack_archive.db        SQLite database with every message, channel, and user
    ├── files/YYYY-MM/...       downloaded attachments
    └── sync.log                log of every run
```

### Command line

The window is a front end for `archiver.py`, which you can also run directly (use the app's own Python in
`.venv`, or install `requirements.txt` yourself):

```
python archiver.py sync   --out "D:\Slack Archive" --token xoxp-...
python archiver.py sync   --out FOLDER --no-files --no-dms --no-viewer
python archiver.py sync   --out FOLDER --full --thread-lookback-days 60
python archiver.py search --out FOLDER "budget meeting" --channel general --user alex --after 2025-01-01 --newest
python archiver.py search --out FOLDER "\"exact phrase\" OR other" --raw
python archiver.py stats  --out FOLDER
python archiver.py viewer --out FOLDER
```

`--token` can be left out if the window has saved one, or if the `SLACK_TOKEN` environment variable is set.
`--out` can be left out to use the folder last chosen in the window. Updates are incremental: each
conversation remembers the newest message already saved, and messages from the last 30 days
(`--thread-lookback-days`) are checked again for new replies. You can schedule `sync` with Task Scheduler or cron.

### Using the database directly

Open `Database/slack_archive.db` in any SQLite tool (for example [DB Browser for SQLite](https://sqlitebrowser.org/)).

| Table / view        | Contents |
|---------------------|----------|
| `messages_readable` | Easiest place to start: date, channel, author name, text |
| `messages`          | Every message, plus the full raw JSON from Slack in `raw_json` |
| `messages_fts`      | Full-text index over message text, attachment text, and file names |
| `files`             | One row per attachment per message; `local_path` is relative to `Database/`; `download_status` is `ok`, `skipped: <why>` or `error: <why>` |
| `channels`, `users` | Lookup tables |
| `sync_state`        | Per-conversation progress, and why any conversation was skipped |
| `meta`              | Workspace name, URL, and who it was archived as |

```sql
SELECT r.posted_at, r.channel, r.author, r.text
FROM messages_fts f JOIN messages_readable r ON r.id = f.rowid
WHERE messages_fts MATCH 'budget AND friday'
ORDER BY r.posted_at DESC;
```

### Files in this folder

| File | What it is |
|---|---|
| `Slack Archiver.exe` | The program for Windows, with everything built in. `build_exe.bat` rebuilds it after a change |
| `Start Slack Archiver (Windows).bat` / `(Mac).command` | Launchers: set up `.venv` on first run, then open the window |
| `slack_archiver_gui.py` | The window |
| `archiver.py` | Downloads from Slack into the database; command line |
| `viewer_builder.py` + `viewer_template/` | Builds the offline viewer |
| `app_settings.py` | Remembers token/folder in your user profile |
| `requirements.txt` | Python packages needed (`slack_sdk`, `Pillow`, `certifi`) |

---

## License

MIT — free to use, copy, modify and share. See [LICENSE](LICENSE).
