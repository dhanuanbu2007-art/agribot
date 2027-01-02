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

EXPECTED_GOOGLE_CLIENT_ID = (
    os.getenv(
        "GOOGLE_CLIENT_ID",
        "925768617398-km7sisqcidjasjg53fm147tmvsuvlk7o.apps.googleusercontent.com",
    )
    or "925768617398-km7sisqcidjasjg53fm147tmvsuvlk7o.apps.googleusercontent.com"
).strip()

CENTRAL_GMAIL_SENDER = (
    os.getenv("CENTRAL_GMAIL_SENDER", "dhanuanbu0724@gmail.com") or "dhanuanbu0724@gmail.com"
).strip().lower()

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]


class GmailReauthRequiredError(RuntimeError):
    """Raised when the central Gmail OAuth token has expired or been revoked."""


def _load_oauth_client_config():
    """
    Load Google OAuth client configuration from either:
    1. GOOGLE_CLIENT_ID + GOOGLE_CLIENT_SECRET environment variables, or
    2. credentials.json in the project root.

    Returns (client_config_dict, source_label).
    """
    env_cid = (os.getenv("GOOGLE_CLIENT_ID") or "").strip()
    env_secret = (os.getenv("GOOGLE_CLIENT_SECRET") or "").strip()

    if env_cid and env_secret:
        redirect_uri = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip()
        return {
            "web": {
                "client_id": env_cid,
                "client_secret": env_secret,
                "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                "token_uri": "https://oauth2.googleapis.com/token",
                "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
                "redirect_uris": [redirect_uri] if redirect_uri else [],
            }
        }, "env"

    if CREDENTIALS_FILE.exists():
        data = json.loads(CREDENTIALS_FILE.read_text(encoding="utf-8"))
        return data, "credentials.json"

    raise FileNotFoundError(
        "Google OAuth client configuration not found (credentials.json missing and "
        "GOOGLE_CLIENT_ID/GOOGLE_CLIENT_SECRET not set)."
    )


def has_oauth_client_config() -> bool:
    try:
        _load_oauth_client_config()
        return True
    except Exception:
        return False


def get_oauth_client_diagnostics() -> dict:
    """Return safe, non-secret OAuth client diagnostics."""
    try:
        cfg, source = _load_oauth_client_config()
        section = cfg.get("web") or cfg.get("installed") or {}
        cid = (section.get("client_id") or "").strip()
        return {
            "configured": bool(cid and section.get("client_secret")),
            "source": source,
            "client_id": cid or None,
            "client_id_matches_expected": cid == EXPECTED_GOOGLE_CLIENT_ID,
            "redirect_uri": (os.getenv("GOOGLE_REDIRECT_URI") or "").strip() or None,
            "scopes": SCOPES,
        }
    except Exception as exc:
        return {
            "configured": False,
            "source": None,
            "client_id": None,
            "client_id_matches_expected": False,
            "redirect_uri": (os.getenv("GOOGLE_REDIRECT_URI") or "").strip() or None,
            "scopes": SCOPES,
            "error": type(exc).__name__,
        }


def create_oauth_flow(state=None):
    client_config, _ = _load_oauth_client_config()

    redirect_uri = (os.getenv("GOOGLE_REDIRECT_URI") or "").strip()
    if not redirect_uri:
        render_url = (os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")
        if render_url:
            redirect_uri = f"{render_url}/auth/google/callback"
        else:
            raise ValueError("GOOGLE_REDIRECT_URI is not configured.")

    flow = Flow.from_client_config(
        client_config,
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
