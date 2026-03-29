#!/usr/bin/env python3
"""
Send an email reply via Gmail SMTP with proper threading and optional attachments.
"""

import smtplib
import json
import sys
import os
import argparse
import mimetypes
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from email.mime.base import MIMEBase
from email import encoders
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


def send_reply(to_email, subject, body, in_reply_to=None, attachments=None):
    with open(CONFIG_PATH) as f:
        config = json.load(f)

    if not subject.lower().startswith("re:"):
        subject = f"Re: {subject}"

    if attachments:
        msg = MIMEMultipart()
        msg.attach(MIMEText(body))

        for filepath in attachments:
            if not os.path.exists(filepath):
                print(f"Warning: attachment not found: {filepath}")
                continue
            filename = os.path.basename(filepath)
            mime_type, _ = mimetypes.guess_type(filepath)
            if mime_type is None:
                mime_type = "application/octet-stream"
            main_type, sub_type = mime_type.split("/", 1)

            with open(filepath, "rb") as f:
                attachment = MIMEBase(main_type, sub_type)
                attachment.set_payload(f.read())
                encoders.encode_base64(attachment)
                attachment.add_header("Content-Disposition", "attachment", filename=filename)
                msg.attach(attachment)
    else:
        msg = MIMEText(body)

    sender_name = config.get("sender_name", "AI Assistant")
    msg["From"] = f"{sender_name} <{config['email']}>"
    msg["To"] = to_email
    msg["Subject"] = subject

    if in_reply_to:
        msg["In-Reply-To"] = in_reply_to
        msg["References"] = in_reply_to

    with smtplib.SMTP(config["smtp_server"], config["smtp_port"]) as server:
        server.starttls()
        server.login(config["email"], config["app_password"])
        server.send_message(msg)

    print(f"Reply sent to {to_email}: {subject}")
    if attachments:
        print(f"Attachments: {', '.join(attachments)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Send email reply with optional attachments")
    parser.add_argument("to_email", help="Recipient email address")
    parser.add_argument("subject", help="Email subject")
    parser.add_argument("--draft-file", help="Read body from file")
    parser.add_argument("--body", help="Inline body text")
    parser.add_argument("--in-reply-to", help="Message-ID for threading")
    parser.add_argument("--attach", action="append", help="File to attach (can use multiple times)")
    args = parser.parse_args()

    if args.draft_file:
        with open(args.draft_file) as f:
            body = f.read()
    elif args.body:
        body = args.body
    else:
        body = sys.stdin.read()

    send_reply(args.to_email, args.subject, body, args.in_reply_to, args.attach)
