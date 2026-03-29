#!/bin/bash
# Quick email agent status check

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== Email Agent Status ==="
echo ""

# Service status (try systemd first, then launchd)
if command -v systemctl &>/dev/null; then
    if systemctl is-active --quiet email-agent 2>/dev/null; then
        echo "Service: RUNNING (systemd)"
    else
        echo "Service: STOPPED (systemd)"
    fi
elif command -v launchctl &>/dev/null; then
    if launchctl list | grep -q com.claude-email-agent; then
        echo "Service: RUNNING (launchd)"
    else
        echo "Service: STOPPED (launchd)"
    fi
else
    echo "Service: UNKNOWN (no service manager detected)"
fi
echo ""

# Escalated items
has_escalated=false
if [ -d "$SCRIPT_DIR/threads" ]; then
    for dir in "$SCRIPT_DIR"/threads/*/; do
        [ -f "$dir/sent.log" ] || continue
        if grep -q "ESCALATED\|FLAGGED\|UNSURE" "$dir/sent.log" 2>/dev/null; then
            if ! $has_escalated; then
                echo "*** NEEDS YOUR REPLY ***"
                has_escalated=true
            fi
            from=$(head -1 "$dir/email.txt" 2>/dev/null)
            subject=$(sed -n '2p' "$dir/email.txt" 2>/dev/null)
            reason=$(cat "$dir/sent.log" 2>/dev/null)
            echo "  $from"
            echo "  $subject"
            echo "  Reason: $reason"
            echo "  Thread: $dir"
            echo ""
        fi
    done
fi
if ! $has_escalated; then
    echo "No items need your attention."
fi
echo ""

# Active sessions
if tmux has-session -t email-agents 2>/dev/null; then
    echo "Active Sessions:"
    tmux list-windows -t email-agents -F "  [#{window_index}] #{window_name}" 2>/dev/null
else
    echo "Active Sessions: none"
fi
echo ""

# Recent activity
echo "Recent Log:"
tail -10 "$SCRIPT_DIR/agent.log" 2>/dev/null
