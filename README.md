# gov-feed-home

A self-hosted browser homepage for indexing and reading U.S. government RSS feeds.
Runs entirely on localhost — no cloud services, no tracking, no ads.

---

## Files

| File | Purpose |
|---|---|
| `proxy.py` | Python HTTP server — serves the page, stores feeds, proxies RSS |
| `index.html` | The homepage, served by the proxy |
| `feeds.json` | Persistent feed list, created automatically on first run |

---

## How it works

```
Browser (http://127.0.0.1:8765)
    │
    ├── GET  /              → index.html
    ├── GET  /feeds         → feeds.json (your saved feed list)
    ├── POST /feeds         → add a feed, written to feeds.json
    ├── DELETE /feeds/<id>  → remove a feed, written to feeds.json
    └── GET  /fetch?url=    → proxy fetches upstream RSS, returns XML
```

The proxy binds to `127.0.0.1` only — it is not reachable from the network.
`feeds.json` is the single source of truth for your feed list. It survives browser
clears, browser switches, and reboots. RSS article content is ephemeral — fetched
live on demand, never stored.

---

## Installation

### 1. Create a low-privilege service account

```bash
sudo useradd \
  --system \
  --no-create-home \
  --shell /usr/sbin/nologin \
  --comment "RSS proxy service account" \
  rssbot

sudo passwd -l rssbot          # lock the account — no password login possible
```

### 2. Deploy files

```bash
sudo mkdir -p /opt/rssproxy
sudo cp proxy.py index.html feeds.json /opt/rssproxy/
sudo chown -R rssbot:rssbot /opt/rssproxy
sudo chmod 750 /opt/rssproxy
sudo chmod 755 /opt/rssproxy/proxy.py
```

### 3. Allow your user to start the proxy as rssbot (no password)

```bash
sudo visudo -f /etc/sudoers.d/rssproxy
```

Add this line, replacing `youruser` with your actual username:

```
youruser ALL=(rssbot) NOPASSWD: /usr/bin/python3 /opt/rssproxy/proxy.py
```

---

## Usage — session login (current setup)

The proxy starts automatically when you log in and stops when you log out.
Add this to your shell login file (`~/.bash_profile`, `~/.zprofile`, etc.):

```bash
if ! pgrep -u rssbot -f "proxy.py" > /dev/null 2>&1; then
    sudo -u rssbot python3 /opt/rssproxy/proxy.py >> /tmp/rssproxy.log 2>&1 &
    disown
fi
```

Set your browser homepage to:

```
http://127.0.0.1:8765
```

**Check the log:**
```bash
tail -f /tmp/rssproxy.log
```

**Stop the proxy manually:**
```bash
pkill -u rssbot -f proxy.py
```

---

## Usage — systemd (persistent, starts at boot)

Use this if you want the proxy running at all times, even before you log in,
or if you want it managed as a proper system service.

### Create the unit file

```bash
sudo nano /etc/systemd/system/rssproxy.service
```

```ini
[Unit]
Description=RSS CORS Proxy + Feed Store
After=network.target

[Service]
Type=simple
User=rssbot
Group=rssbot
WorkingDirectory=/opt/rssproxy
ExecStart=/usr/bin/python3 /opt/rssproxy/proxy.py
Restart=on-failure
RestartSec=5

# Hardening
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ReadWritePaths=/opt/rssproxy

[Install]
WantedBy=multi-user.target
```

### Enable and start

```bash
sudo systemctl daemon-reload
sudo systemctl enable rssproxy
sudo systemctl start rssproxy
```

### Manage the service

```bash
sudo systemctl status rssproxy     # check status
sudo systemctl restart rssproxy    # restart after config changes
sudo systemctl stop rssproxy       # stop
journalctl -u rssproxy -f          # follow logs
```

With systemd you can **remove** the login file entry — the service handles startup.
You can also remove the sudoers rule since systemd runs the service directly as `rssbot`.

---

## Managing feeds

Feeds are stored in `/opt/rssproxy/feeds.json`. You can manage them two ways:

**Via the UI** — use the Add / Remove controls in the homepage. Changes are written
to `feeds.json` immediately via the proxy API.

**Directly on disk** — edit the file as `rssbot` (or copy a new one in):

```bash
sudo -u rssbot nano /opt/rssproxy/feeds.json
```

No restart required — the proxy reads `feeds.json` on every request.

### Feed JSON format

```json
[
  {
    "id": "unique-id",
    "name": "Display Name",
    "url": "https://example.gov/feed.rss",
    "cat": "health"
  }
]
```

Valid categories: `health`, `science`, `law`, `environment`, `news`, `custom`

---

## Preview pane

On viewports ≥ 1024px wide, clicking an article opens a split-pane preview on the
right side. The preview renders the feed item's HTML content in a sandboxed iframe
with JavaScript fully disabled. External scripts, embeds, frames, and tracking
pixels are blocked via Content Security Policy. Article images load normally.

On narrower viewports, clicking an article opens it in a new tab instead.
Close the preview with the ✕ button to return to full-width single-column layout.

---

## Removing the service account

```bash
sudo systemctl stop rssproxy          # if using systemd
sudo systemctl disable rssproxy
sudo rm /etc/systemd/system/rssproxy.service
sudo rm /etc/sudoers.d/rssproxy
sudo userdel rssbot
sudo rm -rf /opt/rssproxy
```
