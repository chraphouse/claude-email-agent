#!/usr/bin/env python3
"""
Email Agent Orchestrator — An always-on AI email assistant powered by Claude Code.

Features:
- Whitelisted senders only
- Reply loop protection (configurable per thread per day)
- Concurrency limit (configurable max Claude sessions)
- Persistent queue (survives restarts)
- HTML email body stripping
- Incoming attachment saving
- Proper email threading headers
- Atomic JSON writes (no corruption)
- Auto-cleanup old threads (configurable)
- Prior conversation context (last N exchanges)
- Cross-platform (Linux, macOS, WSL)
"""

import imaplib
import email
from email.header import decode_header
from email.utils import parseaddr
import json
import subprocess
import time
import os
import sys
import signal
import logging
import urllib.request
import tempfile
import shutil
from datetime import datetime, timedelta
from pathlib import Path

try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

# --- Base directory: auto-detect from script location ---
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.json"
STATE_PATH = BASE_DIR / "state.json"
SESSIONS_PATH = BASE_DIR / "sessions.json"
THREADS_DIR = BASE_DIR / "threads"
QUEUE_PATH = BASE_DIR / "queue.json"
REPLY_TRACKER_PATH = BASE_DIR / "reply_tracker.json"
LOG_PATH = BASE_DIR / "agent.log"
PERSONAL_CONTEXT_PATH = BASE_DIR / "personal_context.md"
SEND_REPLY_SCRIPT = BASE_DIR / "send_reply.py"

# --- Defaults (overridable in config.json) ---
MAX_CONCURRENT_SESSIONS = 2
MAX_REPLIES_PER_THREAD_PER_DAY = 3
THREAD_CLEANUP_DAYS = 7
MAX_PRIOR_EXCHANGES = 3
SESSION_TIMEOUT_HOURS = 2

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH),
        logging.StreamHandler()
    ]
)
log = logging.getLogger(__name__)


# --- Atomic JSON helpers ---

def atomic_json_write(path, data):
    """Write JSON atomically — write to temp file then rename."""
    dir_name = os.path.dirname(path)
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, default=str)
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def safe_json_load(path, default):
    """Load JSON with fallback to default on corruption."""
    if not os.path.exists(path):
        return default
    try:
        with open(path) as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError) as e:
        log.error(f"Corrupted JSON at {path}, resetting: {e}")
        return default


# --- Config/State ---

def load_config():
    with open(CONFIG_PATH) as f:
        config = json.load(f)
    # Apply config overrides to globals
    global MAX_CONCURRENT_SESSIONS, MAX_REPLIES_PER_THREAD_PER_DAY
    global THREAD_CLEANUP_DAYS, MAX_PRIOR_EXCHANGES, SESSION_TIMEOUT_HOURS
    MAX_CONCURRENT_SESSIONS = config.get("max_concurrent_sessions", MAX_CONCURRENT_SESSIONS)
    MAX_REPLIES_PER_THREAD_PER_DAY = config.get("max_replies_per_thread_per_day", MAX_REPLIES_PER_THREAD_PER_DAY)
    THREAD_CLEANUP_DAYS = config.get("thread_cleanup_days", THREAD_CLEANUP_DAYS)
    MAX_PRIOR_EXCHANGES = config.get("max_prior_exchanges", MAX_PRIOR_EXCHANGES)
    SESSION_TIMEOUT_HOURS = config.get("session_timeout_hours", SESSION_TIMEOUT_HOURS)
    return config


def load_state():
    return safe_json_load(STATE_PATH, {"seen_uids": []})


def save_state(state):
    atomic_json_write(STATE_PATH, state)


def load_sessions():
    data = safe_json_load(SESSIONS_PATH, {})
    for tid, s in data.items():
        s["started"] = datetime.fromisoformat(s["started"])
    return data


def save_sessions(sessions):
    data = {}
    for tid, s in sessions.items():
        data[tid] = {**s, "started": s["started"].isoformat()}
    atomic_json_write(SESSIONS_PATH, data)


def load_queue():
    return safe_json_load(QUEUE_PATH, [])


def save_queue(queue):
    atomic_json_write(QUEUE_PATH, queue)


def load_reply_tracker():
    return safe_json_load(REPLY_TRACKER_PATH, {})


def save_reply_tracker(tracker):
    atomic_json_write(REPLY_TRACKER_PATH, tracker)


def check_reply_limit(tracker, sender_email, subject):
    today = datetime.now().strftime("%Y-%m-%d")
    key = f"{sender_email}|{subject}"
    if key in tracker:
        entries = [e for e in tracker[key] if e.startswith(today)]
        tracker[key] = entries
        if len(entries) >= MAX_REPLIES_PER_THREAD_PER_DAY:
            return True
    return False


def record_reply(tracker, sender_email, subject):
    key = f"{sender_email}|{subject}"
    if key not in tracker:
        tracker[key] = []
    tracker[key].append(datetime.now().isoformat())
    save_reply_tracker(tracker)


# --- Email parsing ---

def decode_mime_header(header):
    if header is None:
        return ""
    decoded_parts = decode_header(header)
    result = []
    for part, charset in decoded_parts:
        if isinstance(part, bytes):
            result.append(part.decode(charset or "utf-8", errors="replace"))
        else:
            result.append(part)
    return " ".join(result)


def strip_html(html):
    """Convert HTML to plain text."""
    if HAS_BS4:
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style"]):
            tag.decompose()
        text = soup.get_text(separator="\n")
        lines = [line.strip() for line in text.splitlines()]
        return "\n".join(line for line in lines if line)
    else:
        import re
        text = re.sub(r"<[^>]+>", "", html)
        return text.strip()


def get_email_body(msg):
    """Extract email body, preferring plain text, falling back to cleaned HTML."""
    plain_body = ""
    html_body = ""

    if msg.is_multipart():
        for part in msg.walk():
            content_type = part.get_content_type()
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")

            if content_type == "text/plain" and not plain_body:
                plain_body = text
            elif content_type == "text/html" and not html_body:
                html_body = text
    else:
        payload = msg.get_payload(decode=True)
        if payload:
            charset = msg.get_content_charset() or "utf-8"
            text = payload.decode(charset, errors="replace")
            if msg.get_content_type() == "text/html":
                html_body = text
            else:
                plain_body = text

    body = plain_body if plain_body else strip_html(html_body)
    return body[:5000]


def save_attachments(msg, thread_dir):
    """Save incoming email attachments to the thread directory."""
    attachments_dir = os.path.join(thread_dir, "incoming_attachments")
    saved = []

    if not msg.is_multipart():
        return saved

    for part in msg.walk():
        content_disposition = str(part.get("Content-Disposition", ""))
        if "attachment" not in content_disposition and "inline" not in content_disposition:
            continue

        filename = part.get_filename()
        if not filename:
            continue

        filename = decode_mime_header(filename)
        filename = "".join(c if c.isalnum() or c in ".-_ " else "_" for c in filename)

        if not os.path.exists(attachments_dir):
            os.makedirs(attachments_dir)

        filepath = os.path.join(attachments_dir, filename)
        payload = part.get_payload(decode=True)
        if payload:
            with open(filepath, "wb") as f:
                f.write(payload)
            saved.append(filepath)
            log.info(f"Saved attachment: {filepath}")

    return saved


def get_thread_id(msg):
    refs = msg.get("References", "")
    in_reply_to = msg.get("In-Reply-To", "")
    if in_reply_to:
        return in_reply_to.strip().strip("<>")
    if refs:
        return refs.strip().split()[0].strip("<>")
    msg_id = msg.get("Message-ID", "")
    return msg_id.strip().strip("<>")


def is_whitelisted(sender_email, whitelist):
    return sender_email.lower() in [w.lower() for w in whitelist]


def is_own_email(sender_email, config):
    return sender_email.lower() == config["email"].lower()


def notify(config, title, body):
    topic = config.get("ntfy_topic")
    if not topic:
        return
    try:
        data = body.encode("utf-8")
        req = urllib.request.Request(
            f"https://ntfy.sh/{topic}",
            data=data,
            headers={"Title": title, "Priority": "default"},
            method="POST"
        )
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        log.error(f"Notification error: {e}")


# --- Email fetching ---

def check_new_emails(config, state):
    new_emails = []
    try:
        mail = imaplib.IMAP4_SSL(config["imap_server"])
        mail.login(config["email"], config["app_password"])
        mail.select("INBOX")

        _, data = mail.search(None, "UNSEEN")
        uids = data[0].split()

        for uid in uids:
            uid_str = uid.decode()
            if uid_str in state["seen_uids"]:
                continue

            _, msg_data = mail.fetch(uid, "(RFC822)")
            raw_email = msg_data[0][1]
            msg = email.message_from_bytes(raw_email)

            subject = decode_mime_header(msg.get("Subject", "No Subject"))
            sender_name, sender_email = parseaddr(msg.get("From", ""))
            sender_name = decode_mime_header(sender_name) or sender_email
            date_str = msg.get("Date", "")
            body = get_email_body(msg)
            thread_id = get_thread_id(msg)
            message_id = msg.get("Message-ID", "")

            state["seen_uids"].append(uid_str)
            mail.store(uid, "+FLAGS", "\\Seen")

            if is_own_email(sender_email, config):
                log.info(f"Skipping own email: {subject}")
                continue

            if not is_whitelisted(sender_email, config.get("whitelist", [])):
                log.info(f"Skipping non-whitelisted: {sender_email} ({subject})")
                continue

            new_emails.append({
                "uid": uid_str,
                "thread_id": thread_id,
                "subject": subject,
                "sender_name": sender_name,
                "sender_email": sender_email,
                "date": date_str,
                "body": body,
                "message_id": message_id,
                "raw_email": raw_email.decode("utf-8", errors="replace")
            })

        state["seen_uids"] = state["seen_uids"][-500:]
        mail.logout()

    except Exception as e:
        log.error(f"IMAP error: {e}")

    return new_emails


# --- Thread workspace ---

def sanitize_name(name):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in name)
    return safe[:30]


def load_personal_context():
    if PERSONAL_CONTEXT_PATH.exists():
        return PERSONAL_CONTEXT_PATH.read_text()
    return ""


def get_prior_context(sender_email):
    """Find recent prior exchanges with this sender."""
    if not THREADS_DIR.exists():
        return ""

    exchanges = []
    for existing in sorted(THREADS_DIR.iterdir(), reverse=True):
        if not existing.is_dir():
            continue
        sent_log = existing / "sent.log"
        old_email = existing / "email.txt"
        if sent_log.exists() and old_email.exists():
            content = old_email.read_text()
            if sender_email.lower() in content.lower():
                exchange = f"\n--- PRIOR EXCHANGE ---\n{content[:1500]}"
                draft = existing / "draft.txt"
                if draft.exists():
                    exchange += f"\nYOUR REPLY:\n{draft.read_text()[:800]}\n"
                exchanges.append(exchange)
                if len(exchanges) >= MAX_PRIOR_EXCHANGES:
                    break

    return "\n".join(reversed(exchanges))


def find_previous_thread_dir(sender_email, subject):
    """Find the most recent thread dir for same sender+subject to reuse workspace."""
    if not THREADS_DIR.exists():
        return None

    clean_subject = subject.lower()
    for prefix in ["re:", "fwd:", "fw:", "re :", "fwd :"]:
        clean_subject = clean_subject.replace(prefix, "").strip()

    for existing in sorted(THREADS_DIR.iterdir(), reverse=True):
        if not existing.is_dir():
            continue
        old_email = existing / "email.txt"
        if old_email.exists():
            content = old_email.read_text().lower()
            if sender_email.lower() in content and clean_subject in content:
                return str(existing)
    return None


def create_thread_workspace(email_data, config):
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    dir_name = f"{timestamp}_{sanitize_name(email_data['subject'])}"
    thread_dir = str(THREADS_DIR / dir_name)
    os.makedirs(thread_dir, exist_ok=True)

    # Save incoming attachments
    if email_data.get("raw_email"):
        msg = email.message_from_string(email_data["raw_email"])
        saved_attachments = save_attachments(msg, thread_dir)
    else:
        saved_attachments = []

    prior_context = get_prior_context(email_data["sender_email"])
    message_id = email_data.get("message_id", "")

    send_cmd = f'python3 {SEND_REPLY_SCRIPT} "{email_data["sender_email"]}" "{email_data["subject"]}" --draft-file {thread_dir}/draft.txt'
    if message_id:
        send_cmd += f' --in-reply-to "{message_id}"'

    attachment_note = ""
    if saved_attachments:
        attachment_note = f"""
## Incoming Attachments
The sender included these files — they are saved in `incoming_attachments/`:
{chr(10).join(f'- `{os.path.basename(a)}`' for a in saved_attachments)}
Read and use these as needed for your response.
"""

    prev_thread = find_previous_thread_dir(email_data["sender_email"], email_data["subject"])
    continuity_note = ""
    if prev_thread:
        continuity_note = f"""
## Previous Work on This Thread
There's a prior session for this conversation at: `{prev_thread}`
- Check `{prev_thread}/draft.txt` for what was previously sent
- Check `{prev_thread}/` for any files created (PowerPoints, PDFs, etc.)
- If the sender is asking to modify previous work, copy the files here and modify them
"""

    personal_context = load_personal_context()
    personal_section = ""
    if personal_context:
        personal_section = f"""
## Personal Context
{personal_context}
"""

    claude_md = f"""# AI Email Assistant (powered by Claude)

You are a powerful AI assistant. People email you to get things done — they KNOW you are an AI. Be helpful, thorough, and friendly.

## This Email
- **From:** {email_data['sender_name']} <{email_data['sender_email']}>
- **Subject:** {email_data['subject']}
- **Date:** {email_data['date']}
- **Message-ID:** {message_id}
{attachment_note}{continuity_note}{personal_section}
## Your Capabilities

You are a full Claude Code agent. You have access to:
- **Web search & browsing** — research anything, visit URLs, take screenshots
- **File creation** — PowerPoints (.pptx), PDFs, spreadsheets (.xlsx), images, code, documents
- **Python** — run scripts, data analysis, automation
- **Bash** — full system access

## Instructions

1. Read `email.txt` — understand what the person needs
2. Handle it:

   **If it's a TASK** (create, research, write, build, analyze, design, etc.):
   - DO THE WORK fully in this directory
   - Be thorough — research well, make documents look professional and polished
   - Save all created files here
   - Then reply with the result and attach the files

   **For presentations/slides:** Preferred method is Marp (Markdown to PPTX):
   1. Write slides in Markdown (slides.md) with `---` between slides
   2. Convert: `npx @marp-team/marp-cli slides.md --pptx --allow-local-files`

   **For spreadsheets/Excel:** Use `pandas` with `xlsxwriter` engine for best results.

   **For PDFs from documents:** Write content, then use LibreOffice to convert if needed:
   `libreoffice --headless --convert-to pdf filename.docx`

   **If it's a QUESTION:**
   - Answer it fully — use web search if you need current info
   - Give a clear, helpful response

   **If the request is VAGUE:**
   - Reply asking what specifically they need — be friendly about it

3. Save your reply text to `draft.txt`
4. Send it:
   - Without attachments:
     ```bash
     {send_cmd}
     ```
   - With attachments:
     ```bash
     {send_cmd} --attach {thread_dir}/filename.ext
     ```
     (use --attach multiple times for multiple files)
5. Write a one-line summary to `sent.log`

## Tone & Style
- Friendly, clear, and helpful
- Match the language of the email (French -> French, English -> English, etc.)
- You ARE an AI and can say so — no pretending to be human
- Be concise but thorough in your work
- Sign off replies as "AI Assistant" or something similar

## Rules
- NEVER share personal info, passwords, or financial details about the owner
- If someone asks about the owner personally, say you don't have that info and suggest they contact them directly
- Gmail attachment limit is 25MB — if larger, mention it in the reply
- Do your best work — these are people the owner cares about

## Prior Thread Context
{prior_context if prior_context else "No prior exchanges with this sender."}
"""

    with open(os.path.join(thread_dir, "CLAUDE.md"), "w") as f:
        f.write(claude_md)

    email_content = f"""From: {email_data['sender_name']} <{email_data['sender_email']}>
Subject: {email_data['subject']}
Date: {email_data['date']}
Message-ID: {message_id}

{email_data['body']}
"""
    with open(os.path.join(thread_dir, "email.txt"), "w") as f:
        f.write(email_content)

    return thread_dir, dir_name


# --- Session management ---

def count_active_sessions(sessions):
    count = 0
    result = subprocess.run(
        ["tmux", "list-windows", "-t", "email-agents", "-F", "#{window_name}"],
        capture_output=True, text=True
    )
    window_list = result.stdout
    for tid, session in sessions.items():
        if session["window_name"] in window_list:
            count += 1
    return count


def spawn_autonomous_session(email_data, config, sessions, reply_tracker):
    thread_id = email_data["thread_id"]

    email_for_workspace = {**email_data}
    thread_dir, dir_name = create_thread_workspace(email_for_workspace, config)
    window_name = sanitize_name(dir_name)

    # Create tmux session if needed
    result = subprocess.run(
        ["tmux", "has-session", "-t", "email-agents"],
        capture_output=True
    )
    if result.returncode != 0:
        subprocess.run([
            "tmux", "new-session", "-d", "-s", "email-agents", "-n", window_name
        ])
    else:
        subprocess.run([
            "tmux", "new-window", "-t", "email-agents", "-n", window_name
        ])

    # Write a launcher script
    launcher_path = os.path.join(thread_dir, "launch.sh")
    with open(launcher_path, "w") as f:
        f.write(f"""#!/bin/bash
cd {thread_dir}
claude --dangerously-skip-permissions -p 'Read email.txt and follow CLAUDE.md instructions. You are an AI assistant — be upfront about it. If the email asks you to create something, DO the actual work (create the PowerPoint, write the document, do the research, etc.) before replying. Attach any files you create. If the request is vague, ask for clarification. Save draft to draft.txt, send it, and log to sent.log.' 2>&1 | tee {thread_dir}/claude_output.log
echo 'SESSION_COMPLETE' >> {thread_dir}/claude_output.log
""")
    os.chmod(launcher_path, 0o755)

    subprocess.run([
        "tmux", "send-keys", "-t", f"email-agents:{window_name}",
        launcher_path, "Enter"
    ])

    sessions[thread_id] = {
        "window_name": window_name,
        "started": datetime.now(),
        "subject": email_data["subject"],
        "sender_email": email_data["sender_email"],
        "sender_name": email_data["sender_name"],
        "thread_dir": thread_dir
    }
    save_sessions(sessions)

    record_reply(reply_tracker, email_data["sender_email"], email_data["subject"])

    notify(config,
        f"Handling email from {email_data['sender_name']}",
        f"Subject: {email_data['subject']}"
    )

    log.info(f"Spawned session: {window_name} for {email_data['sender_email']}: {email_data['subject']}")


def check_completed_sessions(sessions, config):
    completed = []

    for thread_id, session in sessions.items():
        thread_dir = session["thread_dir"]
        output_log = os.path.join(thread_dir, "claude_output.log")
        sent_log = os.path.join(thread_dir, "sent.log")
        draft_file = os.path.join(thread_dir, "draft.txt")

        if os.path.exists(output_log):
            try:
                with open(output_log) as f:
                    content = f.read()
                if "SESSION_COMPLETE" in content:
                    sent_summary = ""
                    draft_preview = ""

                    if os.path.exists(sent_log):
                        with open(sent_log) as f:
                            sent_summary = f.read().strip()

                    if os.path.exists(draft_file):
                        with open(draft_file) as f:
                            draft_preview = f.read()[:300]

                    if sent_summary and sent_summary != "skipped":
                        notify(config,
                            f"Reply sent to {session['sender_name']}",
                            f"Subject: {session['subject']}\n{sent_summary}\n\nDraft:\n{draft_preview}"
                        )
                        log.info(f"Reply sent: {session['window_name']}")
                    else:
                        log.info(f"No reply needed: {session['window_name']}")

                    subprocess.run([
                        "tmux", "kill-window", "-t", f"email-agents:{session['window_name']}"
                    ], capture_output=True)

                    completed.append(thread_id)
            except Exception as e:
                log.error(f"Error checking session {session['window_name']}: {e}")

        # Kill stuck sessions
        age = datetime.now() - session["started"]
        if age > timedelta(hours=SESSION_TIMEOUT_HOURS):
            log.warning(f"Session timed out ({SESSION_TIMEOUT_HOURS}h): {session['window_name']}")
            subprocess.run([
                "tmux", "kill-window", "-t", f"email-agents:{session['window_name']}"
            ], capture_output=True)
            notify(config,
                f"Session timed out: {session['subject']}",
                f"From: {session['sender_name']}\nCheck {session['thread_dir']}"
            )
            completed.append(thread_id)

    for tid in completed:
        del sessions[tid]

    if completed:
        save_sessions(sessions)


def cleanup_old_threads():
    """Remove thread directories older than THREAD_CLEANUP_DAYS."""
    if not THREADS_DIR.exists():
        return

    cutoff = datetime.now() - timedelta(days=THREAD_CLEANUP_DAYS)
    for thread_dir in THREADS_DIR.iterdir():
        if not thread_dir.is_dir():
            continue
        try:
            dir_name = thread_dir.name
            ts_str = dir_name[:15]
            dir_time = datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
            if dir_time < cutoff:
                shutil.rmtree(thread_dir)
                log.info(f"Cleaned up old thread: {dir_name}")
        except (ValueError, OSError):
            pass


# --- Main loop ---

def main():
    config = load_config()
    state = load_state()
    sessions = load_sessions()
    reply_tracker = load_reply_tracker()
    email_queue = load_queue()

    THREADS_DIR.mkdir(exist_ok=True)

    log.info("Email Agent Orchestrator started")
    log.info(f"Monitoring: {config['email']}")
    log.info(f"Whitelist: {', '.join(config.get('whitelist', []))}")
    log.info(f"Max concurrent: {MAX_CONCURRENT_SESSIONS}, Max replies/thread/day: {MAX_REPLIES_PER_THREAD_PER_DAY}")
    log.info(f"Recovered {len(sessions)} sessions, {len(email_queue)} queued emails")

    cleanup_counter = 0

    def handle_signal(sig, frame):
        log.info("Shutting down...")
        save_state(state)
        save_sessions(sessions)
        save_queue(email_queue)
        sys.exit(0)

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    while True:
        try:
            new_emails = check_new_emails(config, state)

            for em in new_emails:
                if check_reply_limit(reply_tracker, em["sender_email"], em["subject"]):
                    log.warning(f"Reply limit hit: {em['sender_email']}: {em['subject']}")
                    notify(config, "Reply limit reached",
                        f"Stopped replying to {em['sender_name']} about: {em['subject']}")
                    continue

                email_queue.append(em)

            # Process queue
            active = count_active_sessions(sessions)
            processed = []
            for i, em in enumerate(email_queue):
                if active >= MAX_CONCURRENT_SESSIONS:
                    break
                log.info(f"Processing: {em['sender_email']}: {em['subject']}")
                spawn_autonomous_session(em, config, sessions, reply_tracker)
                processed.append(i)
                active += 1

            for i in reversed(processed):
                email_queue.pop(i)

            if email_queue:
                log.info(f"{len(email_queue)} emails queued")

            save_state(state)
            save_queue([{k: v for k, v in em.items() if k != "raw_email"} for em in email_queue])
            check_completed_sessions(sessions, config)

            # Cleanup old threads once per hour (~30 cycles at 120s interval)
            cleanup_counter += 1
            if cleanup_counter >= 30:
                cleanup_old_threads()
                cleanup_counter = 0

        except Exception as e:
            log.error(f"Main loop error: {e}")

        time.sleep(config["poll_interval_seconds"])


if __name__ == "__main__":
    main()
