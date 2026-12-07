# Yt-Notes

Paste a YouTube link, get detailed study notes you can copy into your own notes.

## Install

```bash
python -m pip install --user pipx
python -m pipx ensurepath
```
Close and reopen your terminal, then:

```bash
pipx install git+https://github.com/vansh7266/Yt-Notes.git
ytnotes setup      # paste the invite token you were given
ytnotes serve      # opens the page in your browser
```

## Update

```bash
pipx upgrade ytnotes
# if that says nothing to upgrade:
pipx install --force git+https://github.com/vansh7266/Yt-Notes.git
```

## Troubleshooting

- "YouTube is blocking requests": wait a while, or turn off any VPN.
- "Captions are turned off": the video has no transcript, so it can't be used.