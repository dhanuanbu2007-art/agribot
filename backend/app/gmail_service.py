import os
import json
import base64
from pathlib import Path
from email.mime.text import MIMEText

from dotenv import load_dotenv
from google_auth_oauthlib.flow import Flow
from googleapiclient.discovery import build
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials


# Load environment variables
ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / "backend" / ".env")

CREDENTIALS_FILE = ROOT_DIR / "credentials.json"

SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.send",
]


# Create Google OAuth flow
def create_oauth_flow(state=None):
    if not CREDENTIALS_FILE.exists():
        raise FileNotFoundError("credentials.json not found.")

    redirect_uri = os.getenv("GOOGLE_REDIRECT_URI")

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


# Generate Google authorization URL
def get_authorization_url(state):
    flow = create_oauth_flow(state)

    url, _ = flow.authorization_url(
        access_type="offline",
        include_granted_scopes="true",
        prompt="consent",
        state=state,
    )

    return url, flow.code_verifier


# Exchange authorization code for credentials
def exchange_code(code, state, code_verifier):
    flow = create_oauth_flow(state)

    flow.code_verifier = code_verifier

    flow.fetch_token(code=code)

    return flow.credentials


# Create Gmail API service
def get_gmail_service(credentials_json, on_credentials_refreshed=None):
    credentials = Credentials.from_authorized_user_info(
        json.loads(credentials_json),
        SCOPES,
    )

    if credentials.expired and credentials.refresh_token:
        credentials.refresh(Request())
        if on_credentials_refreshed:
            on_credentials_refreshed(credentials)

    return build(
        "gmail",
        "v1",
        credentials=credentials,
    )


# Read Gmail inbox
def read_inbox(credentials_json, max_results=10, on_credentials_refreshed=None):
    service = get_gmail_service(
        credentials_json,
        on_credentials_refreshed=on_credentials_refreshed,
    )

    results = service.users().messages().list(
        userId="me",
        maxResults=max_results,
    ).execute()

    messages = []

    for item in results.get("messages", []):
        message = service.users().messages().get(
            userId="me",
            id=item["id"],
            format="metadata",
            metadataHeaders=[
                "From",
                "Subject",
                "Date",
            ],
        ).execute()

        headers = message.get(
            "payload", {}
        ).get("headers", [])

        messages.append({
            "id": item["id"],
            "from": next(
                (
                    h["value"]
                    for h in headers
                    if h["name"] == "From"
                ),
                "",
            ),
            "subject": next(
                (
                    h["value"]
                    for h in headers
                    if h["name"] == "Subject"
                ),
                "",
            ),
            "date": next(
                (
                    h["value"]
                    for h in headers
                    if h["name"] == "Date"
                ),
                "",
            ),
        })

    return messages


# Send Gmail message
def send_email(credentials_json, to, subject, body, on_credentials_refreshed=None):
    service = get_gmail_service(
        credentials_json,
        on_credentials_refreshed=on_credentials_refreshed,
    )

    message = MIMEText(body)

    message["to"] = to
    message["subject"] = subject

    encoded_message = base64.urlsafe_b64encode(
        message.as_bytes()
    ).decode()

    result = service.users().messages().send(
        userId="me",
        body={
            "raw": encoded_message,
        },
    ).execute()

    return result