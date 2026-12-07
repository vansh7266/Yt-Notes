# Yt-Notes

Paste a YouTube link, get detailed, textbook-style Markdown study notes you can copy or download into your own notebook.

- Transcripts are fetched locally on the user's computer (`youtube-transcript-api`).
- Notes are generated through your hosted proxy (`proxy/`) using your Sarvam API key.
- Users register in the browser, wait for approval (or auto-approve), and you manage users, per-user rate limits, global caps, and token usage from your private `/admin` dashboard backed by Neon Postgres.

---

## For Users — Install & Run

### 1. Install `pipx` (one-time)

**macOS / Linux:**
```bash
python3 -m pip install --user pipx
python3 -m pipx ensurepath
```

**Windows (PowerShell):**
```powershell
py -m pip install --user pipx
py -m pipx ensurepath
```

Close and reopen your terminal, then install Yt-Notes:

```bash
pipx install git+https://github.com/vansh7266/Yt-Notes.git
```

### 2. Start the app

```bash
ytnotes serve
```

- **First time:** Enter your name and email on the registration card in the browser. Your token is saved automatically to `~/.ytnotes/config.json` (`0600` permissions).
- **Pending approval:** Click **Refresh Status** once the owner approves your account.
- **Manual token setup (optional):** If the owner reset your token and sent you a new one directly, run:
  ```bash
  ytnotes setup
  ytnotes serve
  ```

---

## Updating Yt-Notes

### Option A: One-click in-app update
Whenever a newer version is pushed to GitHub, Yt-Notes shows an **Update Available** banner at the top of the page. Click **Update Now**, wait for it to finish, then restart `ytnotes serve` (`Ctrl+C`, then `ytnotes serve`).

### Option B: Manual CLI upgrade
```bash
pipx install --force git+https://github.com/vansh7266/Yt-Notes.git
```

*(Note: for git-installed packages, `pipx install --force` is more reliable than `pipx upgrade ytnotes`.)*

---

## For the Owner — Setup & Deployment

### 1. Create a free Neon Postgres database
1. Sign up at [neon.tech](https://neon.tech) and create a project (pick a region close to your Render region).
2. Open **Connect**, make sure **Connection pooling** is **ON**, and copy the pooled `postgresql://...` connection string (`?sslmode=require`).
3. You do not need to create any tables manually — the proxy creates `users`, `usage_logs`, and `settings` on startup.

### 2. Deploy `proxy/` on Render (free web service)
- **Root Directory:** `proxy`
- **Build Command:** `pip install -r requirements.txt`
- **Start Command:** `uvicorn main:app --host 0.0.0.0 --port $PORT`
- **Environment Variables:**
  - `SARVAM_API_KEY` — your Sarvam API subscription key
  - `DATABASE_URL` — your Neon pooled Postgres connection string
  - `ADMIN_PASSWORD` — strong password for `/admin/login`
  - `SESSION_SECRET` — random secret (`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`)

### 3. Keep Render awake with UptimeRobot (free)
Set up an HTTP monitor pinging `https://<your-render-url>/health` every 5 minutes.

### 4. Point the client to your Render URL
Update `DEFAULT_PROXY_URL` in `ytnotes/config.py` to your `https://<your-render-url>`, bump `__version__` in `ytnotes/__init__.py` and `version` in `pyproject.toml`, commit, and push to GitHub. Existing users will automatically see the update notification.

### 5. Access your private Admin Dashboard
Open `https://<your-render-url>/admin` directly in your browser (it is never linked in the user client, and `/docs`, `/redoc`, and `/openapi.json` are disabled).

From `/admin`, you can:
- **Overview (`/admin`):** See total users, pending approvals (1-click Approve/Block), today's videos/tokens/failures, and the latest 20 runs.
- **Users (`/admin/users`):** Search and filter all users.
- **User Profile (`/admin/users/{id}`):** Inspect total input/output/total tokens, averages, and paginated video history; **Pause / Resume / Block / Delete** immediately; set a **custom per-user daily limit**; or **Reset token** (shown once).
- **Settings (`/admin/settings`):** Toggle **auto-approve** and edit **default daily limit**, **new-user daily limit**, and **global daily limit** without redeploying.
- **Export CSV (`/admin/export.csv`):** Download usage logs.

---

## Local Development & Testing

```bash
# Terminal 1: start the proxy (copy proxy/.env.example to proxy/.env first)
cd proxy
uvicorn main:app --env-file .env --reload --port 8000

# Terminal 2: start the local client pointing at the local proxy
YTNOTES_PROXY_URL=http://127.0.0.1:8000 ytnotes serve
```

Run the test suite:

```bash
pytest -v
```

---

## Troubleshooting

- **"YouTube is blocking requests":** Turn off any VPN or try again later.
- **"Captions are turned off":** The video has no transcript, so notes cannot be generated from it.
- **"Could not reach the notes server":** Render's free tier may be waking up from sleep; wait 30–60 seconds and retry.
