"""
AgriGuide — Central Gmail Email Sending Service
===============================================

Sends emails exclusively through the application's single authorized
central Gmail account (CENTRAL_GMAIL_SENDER, default dhanuanbu0724@gmail.com)
using its encrypted OAuth refresh token in Firestore.

Never allows ordinary users to change or spoof the sender address,
and never exposes OAuth tokens or secrets.
"""

import hashlib
import hmac
import html
import os
import re
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from backend.app.gmail_service import (
    CENTRAL_GMAIL_SENDER,
    GmailReauthRequiredError,
    get_oauth_client_diagnostics,
    has_oauth_client_config,
    send_email as gmail_send_email,
)
from backend.app.gmail_storage import (
    get_central_gmail_connection,
    save_central_gmail_token,
)

BACKEND_DIR = Path(__file__).resolve().parents[1]
ENV_FILE = BACKEND_DIR / ".env"
if ENV_FILE.exists():
    load_dotenv(ENV_FILE)
else:
    load_dotenv()

EMAIL_ADDRESS_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


class EmailConfigError(RuntimeError):
    """Raised when the central Gmail sender is not yet OAuth-authorized."""


class EmailValidationError(ValueError):
    """Raised when recipient, subject, or body fails validation."""


class EmailProviderAuthError(RuntimeError):
    """Raised when Gmail OAuth token is expired or revoked."""


class EmailRateLimitError(RuntimeError):
    """Raised when Gmail API rate-limits requests."""


class EmailDeliveryError(RuntimeError):
    """Raised when Gmail API fails to accept the message."""


def validate_email_address(email: str) -> str:
    """
    Validate one or multiple comma/semicolon-separated recipient email addresses.
    Returns a normalized comma-separated string of unique valid email addresses.
    """
    raw = email or ""
    if "\r" in raw or "\n" in raw:
        raise EmailValidationError("Invalid recipient email address.")

    parts = [p.strip() for p in re.split(r"[,;]", raw) if p.strip()]
    if not parts:
        raise EmailValidationError("Invalid recipient email address.")

    unique_valid = []
    seen = set()
    for part in parts:
        if not EMAIL_ADDRESS_RE.fullmatch(part):
            raise EmailValidationError(f"Invalid recipient email address: {part}")
        lowered = part.lower()
        if lowered not in seen:
            seen.add(lowered)
            unique_valid.append(part)

    return ", ".join(unique_valid)


def validate_subject(subject: str) -> str:
    cleaned = (subject or "").strip()
    if not cleaned:
        raise EmailValidationError("Email subject cannot be empty.")
    if "\r" in cleaned or "\n" in cleaned:
        raise EmailValidationError("Email subject cannot contain line breaks.")
    if len(cleaned) > 300:
        raise EmailValidationError("Email subject is too long (max 300 characters).")
    return cleaned


def validate_body(body: str) -> str:
    cleaned = (body or "").strip()
    if not cleaned:
        raise EmailValidationError("Email body cannot be empty.")
    return cleaned


def get_email_config_status() -> dict[str, Any]:
    """Return safe, non-secret central Gmail sender configuration status."""
    issues = []
    oauth_diag = get_oauth_client_diagnostics()

    if not oauth_diag.get("configured"):
        issues.append("Google OAuth client configuration (credentials.json or GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET) is missing on the server.")
    if not (os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY") or "").strip():
        issues.append("GMAIL_TOKEN_ENCRYPTION_KEY is not configured.")

    connection = None
    if not issues:
        try:
            connection = get_central_gmail_connection()
        except Exception as exc:
            issues.append(f"Unable to read central Gmail token storage ({type(exc).__name__}).")

    if not issues and not connection:
        issues.append(
            f"Central Gmail account ({CENTRAL_GMAIL_SENDER}) is not authorized yet. "
            "Complete the one-time OAuth authorization at /auth/google/url."
        )

    return {
        "configured": len(issues) == 0,
        "provider": "gmail",
        "sender_email": CENTRAL_GMAIL_SENDER,
        "sender_name": "AgriGuide Assistant",
        "oauth_client_id_matches": bool(oauth_diag.get("client_id_matches_expected")),
        "issues": issues,
    }


def build_html_email(body_text: str, subject: str) -> str:
    """Escape plain text safely into a clean HTML body (utility kept for tests/formatting)."""
    escaped_subject = html.escape(subject)
    paragraphs = [
        f"<p style='margin:0 0 12px 0;line-height:1.6;color:#1a3321;'>{html.escape(p).replace(chr(10), '<br/>')}</p>"
        for p in body_text.strip().split("\n\n")
        if p.strip()
    ]
    body_html = "\n".join(paragraphs) or f"<p>{html.escape(body_text)}</p>"

    return (
        "<!DOCTYPE html>"
        "<html><body style='margin:0;padding:20px;background:#f5f2ec;font-family:Segoe UI,Arial,sans-serif;'>"
        "<div style='max-width:620px;margin:0 auto;background:#ffffff;border:1px solid #d7e3d4;border-radius:10px;overflow:hidden;'>"
        "<div style='background:#14532d;color:#ffffff;padding:16px 22px;'>"
        "<div style='font-size:16px;font-weight:700;'>AgriGuide Agricultural Assistant</div>"
        f"<div style='font-size:12px;opacity:0.85;margin-top:2px;'>{escaped_subject}</div>"
        "</div>"
        f"<div style='padding:22px;font-size:14.5px;'>{body_html}</div>"
        "<div style='padding:12px 22px;background:#f0fdf4;border-top:1px solid #dcfce7;font-size:12px;color:#556b5b;'>"
        "Sent via AgriGuide Agricultural Assistant."
        "</div></div></body></html>"
    )


def send_transactional_email(
    to_email: str,
    subject: str,
    body_text: str,
    idempotency_key: str | None = None,
) -> dict[str, Any]:
    """
    Send an email via Gmail API using the fixed central sender account
    (dhanuanbu0724@gmail.com).
    """
    recipient = validate_email_address(to_email)
    clean_subject = validate_subject(subject)
    clean_body = validate_body(body_text)

    connection = get_central_gmail_connection()
    if not connection:
        raise EmailConfigError(
            f"Central Gmail account ({CENTRAL_GMAIL_SENDER}) is not authorized yet. "
            "Please complete the one-time OAuth authorization first."
        )

    sender_email = connection["gmail_email"]
    if sender_email != CENTRAL_GMAIL_SENDER:
        raise EmailProviderAuthError(
            f"Authorized Gmail account mismatch: expected {CENTRAL_GMAIL_SENDER}."
        )

    try:
        result = gmail_send_email(
            credentials_json=connection["token"],
            to=recipient,
            subject=clean_subject,
            body=clean_body,
            sender_email=CENTRAL_GMAIL_SENDER,
            on_credentials_refreshed=lambda creds: save_central_gmail_token(
                creds, CENTRAL_GMAIL_SENDER
            ),
        )
    except GmailReauthRequiredError as exc:
        raise EmailProviderAuthError(str(exc)) from exc
    except Exception as exc:
        raise EmailDeliveryError(f"Gmail API send failed: {type(exc).__name__}: {exc}") from exc

    message_id = (result or {}).get("id")
    if not message_id:
        raise EmailDeliveryError("Gmail API did not return a message ID.")

    return {
        "provider": "gmail",
        "message_id": str(message_id),
        "sender_email": CENTRAL_GMAIL_SENDER,
    }


def verify_webhook_signature(raw_body: bytes, signature_header: str | None) -> bool:
    secret = (os.getenv("EMAIL_WEBHOOK_SECRET", "") or "").strip()
    if not secret:
        return True
    if not signature_header:
        return False
    expected = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())
