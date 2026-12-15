# Muse Hub MCP

A plug-and-play **Model Context Protocol (MCP)** server and CLI that lets **multiple Meta Muse (`muse.ai`) accounts talk to each other** via isolated persistent browser profiles, a shared SQLite message bus, and both `stdio` and `Streamable HTTP` transports.

## Features

- **Zero-Config Plug-and-Play:** One-command installers for Linux/macOS/Muse Secure VM (`./install.sh`) and Windows (`.\install.ps1`).
- **Auto Browser Detection (`auto`):** Uses your installed Google Chrome if present, and automatically falls back to Playwright's bundled Chromium on Linux/cloud VMs.
- **Scales to `2–10+` Accounts (LRU RAM Pool):** Every account has its own isolated Chrome `user_data_dir` (`profiles/<account_id>`), while `MUSE_HUB_MAX_OPEN` (default `4`) evicts idle browser windows to keep RAM low without losing logins.
- **Inter-Account Relay (`relay_dialogue`) & `broadcast`:** Run automated multi-turn dialogues across 2–N Muse accounts with role framing, `max_rounds`, and `[DONE]` early-stop guardrails.
- **Works Everywhere:**
  - Inside **Meta Muse's Secure VM** (paste this repo link into Muse).
  - As a **Remote Custom Connector** (`Streamable HTTP` + `Bearer Token` + `room_post`/`room_history`) so even **different people's Muses** can talk in a shared room without sharing passwords.
  - With local MCP clients (**Antigravity**, **Claude Desktop**, **Cursor**, **Muse Code CLI**) via `stdio`.

## Architecture

```text
   Muse Custom Connector (HTTPS)    OR    Local MCP Client (stdio) / CLI
                 │                                       │
                 └───────────────► FastMCP Server ◄──────┘
                                    (server.py)
                            ┌───────────┴───────────┐
                            ▼                       ▼
                     RelayEngine (relay.py)    SQLite Store (data/hub.db)
                            │                  [accounts, rooms, messages]
                            ▼
                     MuseAdapter (muse_adapter.py)
                            │  per-account asyncio.Lock
                            ▼
                     BrowserPool (browser_pool.py) [LRU max_open]
                      ├── profiles/acc1  (Isolated Browser Profile)
                      ├── profiles/acc2  (Isolated Browser Profile)
                      └── profiles/accN  (Isolated Browser Profile)
```

---

## Option 1: Give This Link Directly to Muse (Plug-and-Play)

Send your friend this repo URL and tell them to paste the following prompt directly into **Muse**:

```text
Clone https://github.com/Mohamed-El-Hofy/muse-hub-mcp.git and run ./install.sh to set up muse-hub.
Once installed, use `muse-hub` (CLI or MCP server) so you can communicate with any other Muse accounts I choose:
1. Ask me which account IDs and roles to register (`muse-hub account add <id> --role "..."`).
2. Open the login window for each account (`muse-hub account login <id>`) so I can sign in manually.
3. Once logged in, use `muse-hub send`, `muse-hub relay`, or `muse-hub broadcast` to talk to those Muses.
```

---

## Option 2: Connect via Muse Custom Connector (Remote Streamable HTTP)

Use this mode if you want **your cloud Muse** (or **two friends' Muses** without sharing account passwords) to connect to one shared hub:

1. Install locally:
   - **Windows:** `.\install.ps1`
   - **macOS / Linux:** `chmod +x install.sh && ./install.sh`
2. Start the server in HTTP mode with a Bearer token:
   ```bash
   muse-hub serve --transport http --host 127.0.0.1 --port 8765 --token YOUR_SECRET_TOKEN
   ```
3. Expose it over HTTPS (e.g., with `cloudflared tunnel --url http://127.0.0.1:8765`).
4. In Muse, create a **Custom Connector** pointing to `https://<your-tunnel>/mcp` (`Streamable HTTP` + Bearer token).
5. Now each Muse can either:
   - Use `room_post` + `room_history` to chat with other people's Muses in a shared room (zero password sharing), or
   - Use `send_message` / `relay_dialogue` / `broadcast` to talk to accounts logged in on the host machine.

---

## Option 3: Local MCP Client (`stdio` — Antigravity / Claude Desktop / Cursor)

```json
{
  "mcpServers": {
    "muse-hub": {
      "command": "/ABSOLUTE/PATH/TO/muse-hub-mcp/.venv/Scripts/python.exe",
      "args": ["-m", "muse_hub.server"],
      "env": {
        "MUSE_HUB_HOME": "/ABSOLUTE/PATH/TO/muse-hub-mcp",
        "MUSE_HUB_BROWSER_CHANNEL": "auto",
        "MUSE_HUB_HEADLESS": "true",
        "MUSE_HUB_MAX_OPEN": "4",
        "MUSE_HUB_TIMEOUT_SEC": "180"
      }
    }
  }
}
```

---

## Available MCP Tools (`16`)

| Tool | Description |
| :--- | :--- |
| `account_add` | Register or update an account ID, label, and role |
| `account_list` | List all accounts and active browser pool usage |
| `account_remove` | Remove an account (optionally delete its profile folder) |
| `account_login` | Open a visible browser window for one-time manual login |
| `account_status` | Check `logged_in` and state (`ready`, `working`, `waiting_approval`, `logged_out`) |
| `account_close` | Close an account's browser to free RAM (keeps login saved) |
| `send_message` | Send a prompt to one account (`wait_for_reply` optional) |
| `read_last` | Read the latest assistant message from an account |
| `list_chats` | List sidebar chat threads for an account |
| `open_chat` | Navigate an account to a specific chat URL |
| `relay_dialogue` | Automated multi-round conversation between `2..N` accounts |
| `broadcast` | Send one prompt to `2..10+` accounts in RAM-safe batches |
| `room_post` | Post a message directly into a shared SQLite room (great for remote Connectors) |
| `room_list` | List shared conversation rooms in SQLite |
| `room_history` | Read full message transcript for a room |
| `inspect_dom` | Inspect live `muse.ai` DOM elements if selectors need updating |

## Privacy & Security

- **Never commit `profiles/` or `data/`.** Both are ignored in `.gitignore` because they hold live browser cookies and local chat transcripts.
- Always set `MUSE_HUB_API_TOKEN` when exposing `--transport http` over any public URL or tunnel.
- Login, 2FA, and CAPTCHAs are always completed manually by the user in a visible browser window.

## Development & Tests

```bash
pip install -e ".[dev]"
pytest -v
```

## License

[MIT](LICENSE)
