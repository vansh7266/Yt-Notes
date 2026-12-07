# Yt-Notes

Paste a YouTube link, get detailed, well-structured Markdown study notes you can copy or download into your own notebook.

---

## Install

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

---

## Usage

Start the app:

```bash
ytnotes serve
```

Your browser will open automatically at `http://127.0.0.1:8765`.

1. **First time:** Enter your name and email on the page to request access.
2. **Approval:** If approval is required, wait for confirmation and click **Refresh Status**.
3. **Generate notes:** Paste any YouTube link (standard, `youtu.be`, Shorts, or embed) and click **Generate Notes**.
4. **Save:** Copy the formatted notes or click **Download `.md`**.

*(Optional)* If you were given a new invite token directly, save it manually with:
```bash
ytnotes setup
ytnotes serve
```

---

## Update to the Latest Version

### In-app (1 click)
When a newer version is released, an **Update Available** banner appears at the top of the page. Click **Update Now**, then restart `ytnotes serve` (`Ctrl+C`, then run `ytnotes serve`).

### From the terminal
```bash
pipx install --force git+https://github.com/vansh7266/Yt-Notes.git
```

---

## Troubleshooting

- **"YouTube is blocking requests":** Turn off any VPN or try again later.
- **"Captions are turned off":** The video does not have a transcript/captions available.
- **"Could not reach the notes server":** The server may be waking up from idle; wait 30–60 seconds and retry.
- **Daily limit reached:** Try again tomorrow (limits reset daily at midnight IST).
