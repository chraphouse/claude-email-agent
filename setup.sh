#!/bin/bash
set -e

# Claude Email Agent — Interactive Setup
# Supports: Linux (systemd), macOS (launchd), WSL

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
CONFIG="$SCRIPT_DIR/config.json"
CONTEXT="$SCRIPT_DIR/personal_context.md"

echo ""
echo "  Claude Email Agent — Setup"
echo "  =========================="
echo ""

# --- Check prerequisites ---

check_cmd() {
    if ! command -v "$1" &>/dev/null; then
        echo "  MISSING: $1"
        return 1
    fi
    return 0
}

echo "Checking prerequisites..."
MISSING=0

check_cmd python3 || MISSING=1
check_cmd tmux || MISSING=1
check_cmd claude || MISSING=1
check_cmd node || MISSING=1

# Check Python version
PYVER=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")' 2>/dev/null)
if [ -z "$PYVER" ]; then
    echo "  ERROR: python3 not working"
    MISSING=1
else
    echo "  python3 $PYVER"
fi

# Check for beautifulsoup4
if python3 -c "import bs4" 2>/dev/null; then
    echo "  beautifulsoup4 installed"
else
    echo "  beautifulsoup4 NOT installed (optional, for HTML email parsing)"
    echo "  Install with: pip install beautifulsoup4"
fi

TMUX_VER=$(tmux -V 2>/dev/null || echo "not found")
echo "  tmux: $TMUX_VER"

CLAUDE_VER=$(claude --version 2>/dev/null || echo "not found")
echo "  claude: $CLAUDE_VER"

if [ $MISSING -eq 1 ]; then
    echo ""
    echo "Please install missing dependencies first."
    echo ""
    echo "  Ubuntu/Debian:  sudo apt install python3 tmux"
    echo "  macOS:          brew install python3 tmux"
    echo "  Claude Code:    npm install -g @anthropic-ai/claude-code"
    echo ""
    exit 1
fi

echo ""
echo "All prerequisites met."
echo ""

# --- Configure ---

if [ -f "$CONFIG" ]; then
    echo "config.json already exists. Skipping configuration."
    echo "  Edit $CONFIG to change settings."
else
    echo "Let's set up your email agent."
    echo ""
    echo "You'll need a Gmail account with an App Password."
    echo "  1. Go to https://myaccount.google.com/apppasswords"
    echo "  2. Create an app password for 'Mail'"
    echo "  3. Copy the 16-character password"
    echo ""

    read -rp "Gmail address for the agent: " EMAIL
    read -rp "App password (16 chars): " APP_PASSWORD
    echo ""
    read -rp "Your name (for the 'From' field): " SENDER_NAME

    echo ""
    echo "Whitelist — only emails from these addresses will be processed."
    echo "Enter addresses one per line. Empty line when done:"
    WHITELIST=()
    while true; do
        read -rp "  Email (or Enter to finish): " WL_EMAIL
        [ -z "$WL_EMAIL" ] && break
        WHITELIST+=("\"$WL_EMAIL\"")
    done

    echo ""
    read -rp "ntfy.sh topic for notifications (optional, Enter to skip): " NTFY_TOPIC

    WL_JSON=$(IFS=,; echo "${WHITELIST[*]}")

    cat > "$CONFIG" <<EOF
{
    "email": "$EMAIL",
    "app_password": "$APP_PASSWORD",
    "imap_server": "imap.gmail.com",
    "smtp_server": "smtp.gmail.com",
    "smtp_port": 587,
    "poll_interval_seconds": 120,
    "session_timeout_hours": 2,
    "sender_name": "$SENDER_NAME",
    "ntfy_topic": "$NTFY_TOPIC",
    "whitelist": [$WL_JSON]
}
EOF
    chmod 600 "$CONFIG"
    echo "Config saved to $CONFIG"
fi

echo ""

# --- Personal context ---

if [ ! -f "$CONTEXT" ]; then
    cp "$SCRIPT_DIR/personal_context.example.md" "$CONTEXT" 2>/dev/null || true
    echo "Created personal_context.md — edit it to add info about yourself and your contacts."
fi

# --- Create threads directory ---
mkdir -p "$SCRIPT_DIR/threads"

# --- Install as service ---

echo ""
echo "Install as a system service so it runs on boot?"
read -rp "(y/n): " INSTALL_SERVICE

if [ "$INSTALL_SERVICE" = "y" ] || [ "$INSTALL_SERVICE" = "Y" ]; then
    if [[ "$OSTYPE" == "linux-gnu"* ]]; then
        # Linux — systemd
        SERVICE_FILE="/etc/systemd/system/email-agent.service"
        CURRENT_USER=$(whoami)

        sudo tee "$SERVICE_FILE" > /dev/null <<EOF
[Unit]
Description=Claude Email Agent
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart=/usr/bin/python3 $SCRIPT_DIR/orchestrator.py
WorkingDirectory=$SCRIPT_DIR
User=$CURRENT_USER
Restart=always
RestartSec=30
Environment=HOME=$HOME
Environment=PATH=/usr/local/bin:/usr/bin:$HOME/.local/bin

[Install]
WantedBy=multi-user.target
EOF

        sudo systemctl daemon-reload
        sudo systemctl enable email-agent
        sudo systemctl start email-agent
        echo ""
        echo "Service installed and started (systemd)."
        echo "  Status:  sudo systemctl status email-agent"
        echo "  Logs:    journalctl -u email-agent -f"
        echo "  Stop:    sudo systemctl stop email-agent"

    elif [[ "$OSTYPE" == "darwin"* ]]; then
        # macOS — launchd
        PLIST_NAME="com.claude-email-agent"
        PLIST_PATH="$HOME/Library/LaunchAgents/$PLIST_NAME.plist"

        sed -e "s|INSTALL_DIR|$SCRIPT_DIR|g" \
            "$SCRIPT_DIR/service/com.claude-email-agent.plist" > "$PLIST_PATH"

        launchctl load "$PLIST_PATH"
        echo ""
        echo "Service installed and started (launchd)."
        echo "  Status:  launchctl list | grep claude-email-agent"
        echo "  Stop:    launchctl unload $PLIST_PATH"
    else
        echo "Unknown OS. You'll need to set up the service manually."
        echo "Run: python3 $SCRIPT_DIR/orchestrator.py"
    fi
fi

# --- Auto-update cron ---

echo ""
echo "Set up daily auto-update for Claude Code? (runs at 4:13 AM)"
read -rp "(y/n): " INSTALL_CRON

if [ "$INSTALL_CRON" = "y" ] || [ "$INSTALL_CRON" = "Y" ]; then
    chmod +x "$SCRIPT_DIR/update-claude.sh"
    CRON_LINE="13 4 * * * $SCRIPT_DIR/update-claude.sh"

    # Add to crontab if not already there
    (crontab -l 2>/dev/null | grep -v "update-claude.sh"; echo "$CRON_LINE") | crontab -
    echo "Cron job installed."
fi

# --- Status alias ---

echo ""
echo "Add 'emailstatus' command to your shell?"
read -rp "(y/n): " INSTALL_ALIAS

if [ "$INSTALL_ALIAS" = "y" ] || [ "$INSTALL_ALIAS" = "Y" ]; then
    chmod +x "$SCRIPT_DIR/status.sh"
    sudo ln -sf "$SCRIPT_DIR/status.sh" /usr/local/bin/emailstatus
    echo "Done. Run 'emailstatus' anytime to check agent status."
fi

echo ""
echo "========================================="
echo "  Setup complete!"
echo ""
echo "  Your agent is monitoring: $(python3 -c "import json; print(json.load(open('$CONFIG'))['email'])" 2>/dev/null || echo '[config error]')"
echo "  Whitelisted senders: $(python3 -c "import json; print(', '.join(json.load(open('$CONFIG'))['whitelist']))" 2>/dev/null || echo '[config error]')"
echo ""
echo "  Useful commands:"
echo "    emailstatus              — check agent status"
echo "    tmux attach -t email-agents  — watch active sessions"
echo "    tail -f $SCRIPT_DIR/agent.log  — live logs"
echo "========================================="
echo ""
