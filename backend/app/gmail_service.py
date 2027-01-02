"""
AgriGuide — Central Gmail OAuth & Sending Service
=================================================

Uses the application's Google OAuth 2.0 client (credentials.json) to
authorize and send emails exclusively from the fixed central sender
account (dhanuanbu0724@gmail.com).
"""

import base64
import json
import os
import urllib.parse
import urllib.request
from email.mime.text import MIMEText
from pathlib import Path

from dotenv import load_dotenv
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build

# Load environment variables
ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_ENV = ROOT_DIR / "backend" / ".env"
if BACKEND_ENV.exists():
    load_dotenv(BACKEND_ENV)
else:
    load_dotenv()

CREDENTIALS_FILE = ROOT_DIR / "credentials.json"

CENTRAL_GMAIL_SENDER = (
    os.getenv("CENTRAL_GMAIL_SENDER", "dhanuanbu0724@gmail.com") or "dhanuanbu0724@gmail.com"
).strip().lower()

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]


class GmailReauthRequiredError(RuntimeError):
    """Raised when the central Gmail OAuth token has expired or been revoked."""


def create_oauth_flow(state=None):
    if not CREDENTIALS_FILE.exists():
        raise FileNotFoundError("credentials.json not found.")

    redirect_uri = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip()
    if not redirect_uri:
        raise ValueError("GOOGLE_REDIRECT_URI is not configured.")

    flow = Flow.from_client_secrets_file(
        str(CREDENTIALS_FILE),
        scopes=SCOPES,
        state=state,
        autogenerate_code_verifier=True,
    )
    flow.redirect_uri = redirect_uri
    return flow


def get_authorization_url(state, login_hint=None):
    flow = create_oauth_flow(state)
    hint = (login_hint or CENTRAL_GMAIL_SENDER).strip().lower()

    url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
        login_hint=hint,
    )
    return url, flow.code_verifier


def exchange_code(code, state, code_verifier):
    flow = create_oauth_flow(state)
    flow.code_verifier = code_verifier
    flow.fetch_token(code=code)
    return flow.credentials


def get_authorized_email(credentials):
    """Verify the authenticated Gmail account's email address via Gmail API."""
    service = build("gmail", "v1", credentials=credentials)
    profile = service.users().getProfile(userId="me").execute()
    email = (profile.get("emailAddress") or "").strip().lower()
    if not email:
        raise ValueError("Unable to verify Google account email address.")
    return email


def _revoke_token_value(token_value):
    if not token_value:
        return False
    try:
        encoded = urllib.parse.urlencode({"token": token_value}).encode("utf-8")
        req = urllib.request.Request(
            "https://oauth2.googleapis.com/revoke",
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except Exception as exc:
        print(f"[Gmail Revoke Warning] {type(exc).__name__}")
        return False


def revoke_oauth_credentials(credentials):
    """Revoke live google.oauth2.credentials.Credentials (e.g., on wrong-account auth)."""
    if not credentials:
        return False
    token_value = getattr(credentials, "refresh_token", None) or getattr(credentials, "token", None)
    return _revoke_token_value(token_value)


def get_gmail_service(credentials_json, on_credentials_refreshed=None):
    credentials = Credentials.from_authorized_user_info(
        json.loads(credentials_json),
        SCOPES,
    )

    if credentials.expired and credentials.refresh_token:
        try:
            credentials.refresh(Request())
        except RefreshError as exc:
            raise GmailReauthRequiredError(
                f"Central Gmail OAuth access for {CENTRAL_GMAIL_SENDER} has expired or been revoked. "
                "Please re-authorize the central Gmail account."
            ) from exc
        if on_credentials_refreshed:
            on_credentials_refreshed(credentials)
    elif credentials.expired and not credentials.refresh_token:
        raise GmailReauthRequiredError(
            f"Central Gmail OAuth access for {CENTRAL_GMAIL_SENDER} has expired and has no refresh token."
        )

    return build("gmail", "v1", credentials=credentials)


def send_email(
    credentials_json,
    to,
    subject,
    body,
    sender_email=None,
    on_credentials_refreshed=None,
):
    """Send a message via Gmail API using the authorized central Gmail account."""
    service = get_gmail_service(
        credentials_json,
        on_credentials_refreshed=on_credentials_refreshed,
    )

    message = MIMEText(body, "plain", "utf-8")
    message["to"] = to
    message["subject"] = subject
    if sender_email:
        message["from"] = sender_email

    encoded_message = base64.urlsafe_b64encode(message.as_bytes()).decode("utf-8")

    result = service.users().messages().send(
        userId="me",
        body={"raw": encoded_message},
    ).execute()

    return result
