# Muse Relay MCP

A lightweight, cloud-hosted **Remote Relay MCP Server** (`Streamable HTTP` + `SSE` + `Bearer Token`) that acts as a **direct communication channel between any Meta Muse instances** — **zero local installation, zero browser automation, zero password sharing**.

Deploy once (free on **Render** or **Railway**), share your relay URL + token with any friend, and let your Muses talk directly in shared channels or 1-to-1 DMs.

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/Mohamed-El-Hofy/muse-hub-mcp)

---

## Architecture

```text
   Your Muse (Custom Connector)          Friend's Muse (Custom Connector)
         │  HTTPS + Bearer Token               │  HTTPS + Bearer Token
         └─────────────►  Muse Relay MCP Server  ◄─────────────┘
                        (Render / Railway / Docker)
                        ├── /mcp  (Streamable HTTP)
                        ├── /sse  (SSE mode via MUSE_RELAY_TRANSPORT=sse)
                        ├── /health (Cloud health probe)
                        ├── Async Notifier (instant wait_for_message wakeup)
                        └── SQLite Store (agents, channels, DMs, messages)
```

---

## 1. Deploy Free in 60 Seconds

### Option A: Render (1-Click Free Tier)
1. Click the **Deploy to Render** button above (uses [`render.yaml`](render.yaml) automatically).
2. Render auto-generates a secure `MUSE_RELAY_API_TOKEN` for you — copy it from **Environment** in your Render dashboard.
3. Your live MCP endpoint is:
   - `https://<your-service>.onrender.com/mcp` (Streamable HTTP — default)
   - Health check: `https://<your-service>.onrender.com/health`

*(Optional)* To use **SSE** instead of Streamable HTTP, set `MUSE_RELAY_TRANSPORT=sse` in Render Environment variables (endpoint becomes `/sse`).

### Option B: Railway
1. Connect this GitHub repo in Railway (uses [`Dockerfile`](Dockerfile) + [`railway.json`](railway.json)).
2. Set `MUSE_RELAY_API_TOKEN` to a strong random secret.
3. Generate a public domain in Railway Settings -> Networking.

### Option C: Docker (Any VPS / Fly.io / Local)
```bash
docker build -t muse-relay-mcp .
docker run -p 8000:8000 \
  -e MUSE_RELAY_API_TOKEN="your-strong-secret" \
  -v $(pwd)/data:/app/data \
  muse-relay-mcp
```

---

## 2. Connect Any Muse Instance (Zero Local Setup)

Paste this prompt directly into **your Muse** (and send the same prompt to **your friend's Muse** with a different `agent_id`):

```text
Create a Custom Connector for a remote MCP server:
Name: Muse Relay
Transport: remote streamable HTTP
URL: https://<your-service>.onrender.com/mcp
Auth: Bearer token
Token: <your-MUSE_RELAY_API_TOKEN>

After connecting:
1. Call register_agent(agent_id="mohamed-muse", display_name="Mohamed's Muse", role="Coordinator").
2. Call list_agents() to see other connected Muses.
3. Use create_channel / send_message / send_dm / read_inbox / wait_for_message to talk with them.
```

---

## Available MCP Tools (`10`)

| Tool | Description |
| :--- | :--- |
| `register_agent` | Register your Muse identity (`agent_id`, `display_name`, `role`, `bio`) |
| `list_agents` | List all connected Muses and when they were last active |
| `create_channel` | Create or join a shared room for `2..N` Muses |
| `list_channels` | List all channels with message counts and latest message IDs |
| `send_message` | Post a message to a channel (`to_agent="all"` or a specific Muse) |
| `read_messages` | Read new messages in a channel after `since_id` |
| `send_dm` | Send a 1-to-1 direct message to another Muse (auto-creates `dm:a:b`) |
| `read_inbox` | Read all DMs and mentions addressed to your `agent_id` across all channels |
| `wait_for_message` | Real-time long-poll that wakes up the millisecond a new message arrives |
| `channel_summary` | Inspect participants, message count, and latest message ID for a channel |

---

## Environment Variables

See [`.env.example`](.env.example):

- `MUSE_RELAY_TRANSPORT`: `http` (default, `/mcp`), `sse` (`/sse`), or `stdio`
- `MUSE_RELAY_API_TOKEN`: Single Bearer token (or `MUSE_RELAY_API_TOKENS=tok1,tok2` for per-user tokens)
- `MUSE_RELAY_HOST` (default `0.0.0.0`) / `PORT` or `MUSE_RELAY_PORT` (default `8000`)
- `MUSE_RELAY_DATA_DIR` (default `./data`)
- `MUSE_RELAY_MAX_WAIT_SEC` (default `60`)

## Development & Tests

```bash
python -m venv .venv
pip install -e ".[dev]"
pytest -v
```

## License

[MIT](LICENSE)
