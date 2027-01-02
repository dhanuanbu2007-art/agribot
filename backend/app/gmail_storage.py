"""
AgriGuide — Central Gmail Token Encrypted Storage
=================================================

Stores the single central AgriGuide Gmail OAuth token in Firestore
(collection: `gmail_tokens`, document: `central_sender`), encrypted with
Fernet (`GMAIL_TOKEN_ENCRYPTION_KEY`).

Ordinary Firebase users never supply or select personal Gmail tokens.
"""

import os
import secrets
import time
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv

from backend.app.gmail_service import CENTRAL_GMAIL_SENDER
from backend.app.history_db import _get_db

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_ENV = ROOT_DIR / "backend" / ".env"
if BACKEND_ENV.exists():
    load_dotenv(BACKEND_ENV)
else:
    load_dotenv()

CENTRAL_TOKEN_DOC_ID = "central_sender"


def _fernet() -> Fernet:
    key = (os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY") or "").strip()
    if not key:
        raise RuntimeError("GMAIL_TOKEN_ENCRYPTION_KEY is missing.")
    return Fernet(key.encode())


def save_central_gmail_token(credentials, gmail_email: str) -> None:
    normalized_email = (gmail_email or "").strip().lower()
    if normalized_email != CENTRAL_GMAIL_SENDER:
        raise ValueError(
            f"Only {CENTRAL_GMAIL_SENDER} can be saved as the central sender (got {normalized_email})."
        )

    encrypted_token = _fernet().encrypt(credentials.to_json().encode()).decode()

    _get_db().collection("gmail_tokens").document(CENTRAL_TOKEN_DOC_ID).set({
        "role": "central_sender",
        "gmail_email": normalized_email,
        "token": encrypted_token,
        "updated_at": int(time.time()),
    })


def get_central_gmail_connection():
    """
    Retrieve and decrypt the central sender's Gmail OAuth credentials.
    Returns {"token": str, "gmail_email": str, "updated_at": int} or None.
    """
    document = (
        _get_db()
        .collection("gmail_tokens")
        .document(CENTRAL_TOKEN_DOC_ID)
        .get()
    )

    if not document.exists:
        return None

    data = document.to_dict() or {}
    gmail_email = (data.get("gmail_email") or "").strip().lower()
    encrypted_token = data.get("token")

    if not encrypted_token or gmail_email != CENTRAL_GMAIL_SENDER:
        return None

    try:
        decrypted = _fernet().decrypt(encrypted_token.encode()).decode()
    except Exception:
        print("[Central Gmail Storage Error] Failed to decrypt central Gmail token.")
        return None

    return {
        "token": decrypted,
        "gmail_email": gmail_email,
        "updated_at": data.get("updated_at"),
    }


def delete_central_gmail_token() -> None:
    _get_db().collection("gmail_tokens").document(CENTRAL_TOKEN_DOC_ID).delete()


# ==================================================
# OAuth PKCE & CSRF State (for one-time central auth)
# ==================================================

def create_oauth_state(initiated_by_uid: str, expected_email: str, return_origin: str | None = None) -> str:
    state = secrets.token_urlsafe(32)

    _get_db().collection("gmail_oauth_states").document(state).set({
        "role": "central_sender_auth",
        "initiated_by_uid": initiated_by_uid,
        "expected_email": expected_email.strip().lower(),
        "return_origin": (return_origin or "").strip().rstrip("/") or None,
        "created_at": int(time.time()),
        "code_verifier": None,
    })

    return state


def save_oauth_code_verifier(state: str, code_verifier: str) -> None:
    _get_db().collection("gmail_oauth_states").document(state).update({
        "code_verifier": code_verifier,
    })


def consume_oauth_state(state: str):
    db = _get_db()
    ref = db.collection("gmail_oauth_states").document(state)
    document = ref.get()

    if not document.exists:
        return None

    data = document.to_dict() or {}
    ref.delete()

    if time.time() - data.get("created_at", 0) > 600:
        return None

    if not data.get("code_verifier"):
        return None

    return {
        "initiated_by_uid": data.get("initiated_by_uid"),
        "expected_email": (data.get("expected_email") or "").strip().lower(),
        "return_origin": (data.get("return_origin") or "").strip().rstrip("/") or None,
        "code_verifier": data.get("code_verifier"),
    }
