#!/bin/bash
# Auto-update Claude Code and restart the email agent.
# Add to cron: 13 4 * * * /path/to/update-claude.sh

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

export PATH="/usr/local/bin:/usr/bin:/bin:/usr/local/sbin:/usr/sbin:/sbin:$HOME/.local/bin"
export HOME="${HOME:-$(eval echo ~$(whoami))}"
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"

LOG="$SCRIPT_DIR/update.log"
NTFY_TOPIC=$(python3 -c "import json; print(json.load(open('$SCRIPT_DIR/config.json')).get('ntfy_topic',''))" 2>/dev/null)

notify() {
    if [ -n "$NTFY_TOPIC" ]; then
        curl -s -H "Title: $1" -d "$2" "https://ntfy.sh/$NTFY_TOPIC" > /dev/null 2>&1
    fi
}

# Rotate log if over 1MB
if [ -f "$LOG" ]; then
    LOG_SIZE=$(stat -c%s "$LOG" 2>/dev/null || stat -f%z "$LOG" 2>/dev/null || echo 0)
    if [ "$LOG_SIZE" -gt 1048576 ]; then
        mv "$LOG" "${LOG}.old"
    fi
fi

echo "$(date) - Checking for Claude Code updates..." >> "$LOG"

CURRENT=$(claude --version 2>/dev/null | awk '{print $1}')
LATEST=$(npm view @anthropic-ai/claude-code version 2>/dev/null)

if [ -z "$LATEST" ]; then
    echo "$(date) - Failed to check latest version (network issue?)" >> "$LOG"
    notify "Update check failed" "Could not reach npm to check for Claude Code updates"
    exit 1
fi

if [ "$CURRENT" = "$LATEST" ]; then
    echo "$(date) - Already up to date: $CURRENT" >> "$LOG"
    exit 0
fi

echo "$(date) - Update available: $CURRENT -> $LATEST" >> "$LOG"

# Wait for active email sessions to finish (max 10 min)
WAITED=0
while tmux has-session -t email-agents 2>/dev/null && [ $WAITED -lt 600 ]; do
    WINDOWS=$(tmux list-windows -t email-agents 2>/dev/null | wc -l)
    if [ "$WINDOWS" -gt 0 ]; then
        echo "$(date) - Waiting for $WINDOWS active session(s) to finish..." >> "$LOG"
        sleep 30
        WAITED=$((WAITED + 30))
    else
        break
    fi
done

if [ $WAITED -ge 600 ]; then
    echo "$(date) - Timed out waiting for sessions, updating anyway" >> "$LOG"
fi

# Update Claude Code
if sudo npm install -g @anthropic-ai/claude-code@latest >> "$LOG" 2>&1; then
    NEW=$(claude --version 2>/dev/null | awk '{print $1}')
    echo "$(date) - Updated successfully: $NEW" >> "$LOG"
    notify "Claude Code updated" "Updated from $CURRENT to $NEW"
else
    echo "$(date) - Update FAILED" >> "$LOG"
    notify "Claude Code update FAILED" "Failed to update from $CURRENT to $LATEST. Check update.log"
    exit 1
fi

# Restart email agent
if command -v systemctl &>/dev/null; then
    sudo systemctl restart email-agent
elif command -v launchctl &>/dev/null; then
    launchctl kickstart -k "gui/$(id -u)/com.claude-email-agent"
fi
echo "$(date) - Email agent restarted" >> "$LOG"

# System security updates (Linux only)
if command -v apt-get &>/dev/null; then
    sudo DEBIAN_FRONTEND=noninteractive apt-get update -qq >> "$LOG" 2>&1
    sudo DEBIAN_FRONTEND=noninteractive apt-get upgrade -y -qq -o Dpkg::Options::="--force-confold" >> "$LOG" 2>&1
    echo "$(date) - System packages updated" >> "$LOG"
elif command -v brew &>/dev/null; then
    brew update >> "$LOG" 2>&1
    brew upgrade >> "$LOG" 2>&1
    echo "$(date) - Homebrew packages updated" >> "$LOG"
fi
