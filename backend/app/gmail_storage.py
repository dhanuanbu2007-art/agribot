import os
import time
import secrets
from pathlib import Path

from dotenv import load_dotenv
from cryptography.fernet import Fernet

from backend.app.history_db import _get_db


# Load environment variables
ROOT_DIR = Path(__file__).resolve().parents[2]
load_dotenv(ROOT_DIR / "backend" / ".env")


# ==================================================
# Encryption
# ==================================================

def _fernet():
    key = os.getenv("GMAIL_TOKEN_ENCRYPTION_KEY")

    if not key:
        raise RuntimeError(
            "Gmail encryption key is missing."
        )

    return Fernet(key.encode())


# ==================================================
# Save Gmail Token
# ==================================================

def save_gmail_token(user_uid, credentials):
    encrypted_token = _fernet().encrypt(
        credentials.to_json().encode()
    ).decode()

    _get_db().collection(
        "gmail_tokens"
    ).document(user_uid).set({
        "token": encrypted_token,
        "updated_at": int(time.time())
    })


# ==================================================
# Get Gmail Token
# ==================================================

def get_gmail_token(user_uid):
    document = (
        _get_db()
        .collection("gmail_tokens")
        .document(user_uid)
        .get()
    )

    if not document.exists:
        return None

    encrypted_token = document.to_dict()["token"]

    return _fernet().decrypt(
        encrypted_token.encode()
    ).decode()


# ==================================================
# Delete Gmail Token
# ==================================================

def delete_gmail_token(user_uid):
    _get_db().collection(
        "gmail_tokens"
    ).document(user_uid).delete()


# ==================================================
# Create OAuth State
# ==================================================

def create_oauth_state(user_uid):
    state = secrets.token_urlsafe(32)

    _get_db().collection(
        "gmail_oauth_states"
    ).document(state).set({
        "user_uid": user_uid,
        "created_at": int(time.time()),
        "code_verifier": None
    })

    return state


# ==================================================
# Save PKCE Code Verifier
# ==================================================

def save_oauth_code_verifier(state, code_verifier):
    _get_db().collection(
        "gmail_oauth_states"
    ).document(state).update({
        "code_verifier": code_verifier
    })


# ==================================================
# Consume OAuth State
# ==================================================

def consume_oauth_state(state):
    db = _get_db()

    ref = db.collection(
        "gmail_oauth_states"
    ).document(state)

    document = ref.get()

    if not document.exists:
        return None

    data = document.to_dict() or {}

    # Delete state after reading
    ref.delete()

    if time.time() - data.get("created_at", 0) > 600:
        return None

    if not data.get("code_verifier"):
        return None

    return {
        "user_uid": data.get("user_uid"),
        "code_verifier": data.get("code_verifier")
    }