# Claude Email Agent

An always-on AI email assistant powered by [Claude Code](https://docs.anthropic.com/en/docs/claude-code). It monitors a Gmail inbox, processes emails from whitelisted senders, and autonomously handles tasks — creating documents, doing research, answering questions — then replies with the results.

**No API keys. No per-token billing.** Runs on your Claude subscription.

```
You ──email──> Gmail ──poll──> Orchestrator ──spawn──> Claude Code ──reply──> Gmail
                                   │
                                   ├── Creates PowerPoints, PDFs, spreadsheets
                                   ├── Does web research
                                   ├── Runs Python scripts
                                   ├── Answers questions in any language
                                   └── Sends reply with attachments
```

## Why This Exists

Most AI agent frameworks require API keys and charge per token. This agent runs on a **flat-rate Claude subscription** via Claude Code, giving you full Opus/Sonnet-level intelligence for an always-on assistant at predictable cost.

It's also dead simple — two Python files, a systemd/launchd service, and you're done. No frameworks, no dependencies beyond Python stdlib + BeautifulSoup.

### vs. OpenClaw / other agent frameworks

| | **Claude Email Agent** | **OpenClaw / others** |
|---|---|---|
| **Cost model** | Flat subscription (Claude Pro/Max) | Per-token API billing |
| **Setup** | One script, ~5 minutes | npm ecosystem, config files, plugins |
| **Intelligence** | Full Claude Code (spawns sub-agents) | Depends on model/config |
| **Channels** | Email (Gmail) | 24+ messaging platforms |
| **Dependencies** | Python + tmux + Claude Code | Node.js + extensive plugin ecosystem |
| **Attack surface** | Minimal — whitelist only, no inbound ports | Larger — multi-channel, skill registry |
| **Best for** | Reliable task execution for trusted contacts | Multi-platform chat assistant |

## Features

- **Autonomous task execution** — Creates PowerPoints, PDFs, Excel spreadsheets, charts, does web research, writes code
- **Multi-agent orchestration** — Claude Code spawns parallel sub-agents for complex tasks
- **Whitelist-only** — Only processes emails from addresses you trust
- **Reply loop protection** — Configurable max replies per thread per day
- **Thread continuity** — Remembers prior exchanges, can modify previous work
- **Attachment handling** — Receives and sends file attachments (up to 25MB)
- **Language matching** — Replies in whatever language the sender uses
- **Push notifications** — Optional alerts via [ntfy.sh](https://ntfy.sh) (free, no account needed)
- **Auto-updates** — Daily cron job keeps Claude Code current
- **Crash recovery** — Persistent queue survives restarts, atomic JSON writes prevent corruption
- **Cross-platform** — Linux (systemd), macOS (launchd), Windows (WSL)

## Quick Start

### Prerequisites

- **Python 3.10+**
- **tmux**
- **Claude Code** — `npm install -g @anthropic-ai/claude-code` ([docs](https://docs.anthropic.com/en/docs/claude-code))
- **A Claude subscription** (Pro or Max) — logged in via `claude` CLI
- **Gmail account** with an [App Password](https://myaccount.google.com/apppasswords)

### Install

```bash
git clone https://github.com/YOUR_USERNAME/claude-email-agent.git
cd claude-email-agent
chmod +x setup.sh
./setup.sh
```

The setup script will:
1. Check all prerequisites
2. Walk you through Gmail configuration
3. Set up your sender whitelist
4. Install as a system service (optional)
5. Set up auto-update cron job (optional)
6. Create the `emailstatus` command (optional)

### Manual Setup

If you prefer to configure manually:

```bash
cp config.example.json config.json
chmod 600 config.json
# Edit config.json with your Gmail credentials and whitelist

cp personal_context.example.md personal_context.md
# Edit personal_context.md with info about yourself and your contacts

# Run directly
python3 orchestrator.py

# Or install as a service (Linux)
sudo cp service/email-agent.service /etc/systemd/system/
# Edit the service file to match your paths
sudo systemctl enable --now email-agent
```

## How It Works

```
┌─────────────────────────────────────────────────────┐
│                    Orchestrator                       │
│                                                       │
│  1. Poll Gmail (IMAP) every 2 minutes                │
│  2. Filter: whitelist + reply limits + dedup          │
│  3. Queue emails if at concurrency limit              │
│  4. For each email:                                   │
│     a. Create thread workspace (threads/YYYYMMDD_...) │
│     b. Write CLAUDE.md with full instructions         │
│     c. Write email.txt with the message               │
│     d. Spawn Claude Code in tmux window               │
│  5. Claude Code reads email, does the work, replies   │
│  6. Orchestrator detects completion, cleans up        │
│  7. Old threads auto-cleaned after 7 days             │
└─────────────────────────────────────────────────────┘
```

Each email gets its own isolated workspace. Claude Code runs with full autonomy in that workspace — it can create files, run scripts, search the web, and send the reply with attachments.

### What Can It Do?

Anything Claude Code can do. Some examples:

- **"Create a presentation about renewable energy in Morocco"** — Researches the topic, creates a polished .pptx file, emails it back
- **"What's the weather like in Marrakech this week?"** — Searches the web, replies with a forecast
- **"Make me a budget spreadsheet"** — Creates a formatted .xlsx with formulas
- **"Translate this document to French"** — Reads attached file, translates, sends back
- **"Research competitors for [company]"** — Deep web research, structured report

## Configuration

### config.json

```json
{
    "email": "your-agent@gmail.com",
    "app_password": "xxxx xxxx xxxx xxxx",
    "imap_server": "imap.gmail.com",
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "poll_interval_seconds": 120,
    "session_timeout_hours": 2,
    "sender_name": "AI Assistant",
    "ntfy_topic": "your-unique-topic",
    "max_concurrent_sessions": 2,
    "max_replies_per_thread_per_day": 3,
    "thread_cleanup_days": 7,
    "whitelist": [
        "trusted@example.com"
    ]
}
```

| Field | Default | Description |
|---|---|---|
| `poll_interval_seconds` | 120 | How often to check for new emails |
| `session_timeout_hours` | 2 | Kill sessions that run longer than this |
| `max_concurrent_sessions` | 2 | Max simultaneous Claude Code sessions |
| `max_replies_per_thread_per_day` | 3 | Reply loop protection |
| `thread_cleanup_days` | 7 | Auto-delete old thread workspaces |
| `sender_name` | "AI Assistant" | Name shown in the From field |
| `ntfy_topic` | "" | ntfy.sh topic for push notifications (optional) |

### personal_context.md

Optional file that gives the agent context about you and your contacts. Copy from `personal_context.example.md` and fill in details like:
- Your name and location
- Who each whitelisted sender is (name, relationship, preferred language)
- What the agent should/shouldn't do

## Monitoring

```bash
# Quick status
emailstatus

# Watch active Claude sessions live
tmux attach -t email-agents

# Tail logs
tail -f agent.log

# Push notifications (if configured)
# Install ntfy app on your phone, subscribe to your topic
```

## Security

- **Whitelist-only**: Emails from non-whitelisted senders are silently ignored
- **Reply loop protection**: Max 3 replies per thread per day (configurable)
- **No inbound ports needed**: The agent polls outbound only (IMAP/SMTP)
- **Credentials stored locally**: `config.json` is chmod 600, never committed to git
- **Session timeouts**: Stuck sessions are killed after the configured timeout
- **Atomic writes**: All JSON state files use atomic write-then-rename to prevent corruption

### Recommendations

- Run behind a firewall or VPN (e.g., Tailscale) — the agent needs no inbound access
- Use a dedicated Gmail account for the agent, not your personal one
- Keep the whitelist small — only people you trust to trigger Claude Code execution
- Review `agent.log` periodically

## File Structure

```
claude-email-agent/
├── orchestrator.py          # Main agent loop
├── send_reply.py            # Email sender (used by Claude Code)
├── config.json              # Your config (git-ignored)
├── personal_context.md      # Context about you (git-ignored)
├── setup.sh                 # Interactive installer
├── status.sh                # Quick status check
├── update-claude.sh         # Auto-updater for Claude Code
├── agent.log                # Runtime logs (git-ignored)
├── threads/                 # Email workspaces (git-ignored)
│   └── 20260329_143000_.../
│       ├── CLAUDE.md        # Instructions for Claude
│       ├── email.txt        # The incoming email
│       ├── draft.txt        # Claude's reply
│       ├── sent.log         # Send confirmation
│       └── (created files)  # PowerPoints, PDFs, etc.
├── service/
│   ├── email-agent.service  # Linux systemd template
│   └── com.claude-email-agent.plist  # macOS launchd template
├── config.example.json
├── personal_context.example.md
├── LICENSE
└── README.md
```

## Platform Notes

### Linux
Full support via systemd. Tested on Ubuntu 22.04/24.04.

### macOS
Full support via launchd. Requires Homebrew for tmux: `brew install tmux`.

### Windows
Supported via WSL2. Install Ubuntu in WSL, then follow the Linux instructions. Native Windows is not supported (tmux dependency).

## Contributing

Contributions welcome. Keep it simple — this project's strength is its simplicity.

## License

MIT
