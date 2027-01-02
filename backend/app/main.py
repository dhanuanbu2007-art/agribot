import os
import sys
from pathlib import Path

# Add project root to sys.path so 'backend' imports work regardless of execution directory
ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from pydantic import BaseModel
import io
import json
import urllib.parse
import uuid
from backend.firebase_auth import verify_firebase_token, initialize_firebase
from backend.rag.chat import AgriGuideChat
from backend.app import history_db
from backend.app.gmail_service import (
    CENTRAL_GMAIL_SENDER,
    exchange_code,
    get_authorization_url,
    get_authorized_email,
    revoke_oauth_credentials,
)
from backend.app.gmail_storage import (
    consume_oauth_state,
    create_oauth_state,
    save_central_gmail_token,
    save_oauth_code_verifier,
)
from backend.app.email_service import (
    EmailConfigError,
    EmailDeliveryError,
    EmailProviderAuthError,
    EmailRateLimitError,
    EmailValidationError,
    get_email_config_status,
    send_transactional_email,
    validate_body,
    validate_email_address,
    validate_subject,
    verify_webhook_signature,
)
from backend.app.email_storage import (
    cancel_email_draft,
    check_user_rate_limit,
    claim_email_draft_for_sending,
    create_email_draft,
    get_email_draft,
    get_user_email_history,
    mark_email_failed,
    mark_email_sent,
    update_delivery_status_by_provider_id,
    update_email_draft,
)
from backend.agents.email_assistant import (
    detect_email_intent,
    generate_agricultural_email,
)


# ==================================================
# FastAPI Application
# ==================================================

app = FastAPI(
    title="AgriGuide RAG API",
    description="Agriculture RAG Assistant Backend",
    version="1.0.0",
)


# ==================================================
# CORS Configuration
# ==================================================

frontend_url = os.getenv(
    "FRONTEND_URL",
    ""
).strip()

allowed_origins = [
    # Production frontend
    "https://agribot-amtz.onrender.com",
    # Localhost development origins
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:5174",
    "http://127.0.0.1:5174",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
]

if frontend_url:
    allowed_origins.extend(
        origin.strip().rstrip("/")
        for origin in frontend_url.split(",")
        if origin.strip()
    )

allowed_origins = list(
    dict.fromkeys(allowed_origins)
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==================================================
# RAG Chatbot Sessions
# ==================================================

chatbots = {}  # conversation_id -> AgriGuideChat


# ==================================================
# Request Models
# ==================================================

class ChatRequest(BaseModel):
    question: str
    conversation_id: str | None = None
    user_message_id: str | None = None
    assistant_message_id: str | None = None

class TTSRequest(BaseModel):
    text: str


# ==================================================
# Firebase Authentication
# ==================================================

def get_current_user(
    authorization: str = Header(default=None)
):
    """
    Read the Firebase ID token from:

        Authorization: Bearer <token>

    and verify it using Firebase Admin SDK.
    """

    if not authorization:
        print("[Auth 401] Missing Authorization header")
        raise HTTPException(
            status_code=401,
            detail="Authentication required.",
        )

    if not authorization.startswith("Bearer "):
        print("[Auth 401] Invalid Authorization scheme (expected Bearer)")
        raise HTTPException(
            status_code=401,
            detail="Invalid authorization header.",
        )

    id_token = authorization[
        len("Bearer "):
    ].strip()

    if not id_token:
        print("[Auth 401] Empty Bearer token")
        raise HTTPException(
            status_code=401,
            detail="Firebase ID token is missing.",
        )

    try:
        decoded_token = verify_firebase_token(
            id_token
        )

        return decoded_token

    except ValueError as exc:
        print(f"[Auth 401] Token verification failed: {exc}")
        raise HTTPException(
            status_code=401,
            detail=str(exc),
        ) from exc


# ==================================================
# Root Endpoint
# ==================================================

@app.on_event("startup")
def startup_event():
    # Initialize Firebase Admin SDK first so history_db can use Firestore
    try:
        initialize_firebase()
        print("[Startup] Firebase Admin SDK initialized successfully.")
    except Exception as exc:
        print(f"[Startup Warning] Firebase initialization deferred: {exc}")
    try:
        history_db.init_db()
    except Exception as exc:
        print(f"[Startup Warning] History DB initialization deferred: {exc}")

@app.get("/")
def root():
    return {
        "message": "AgriGuide RAG API is running"
    }


# ==================================================
# Health Endpoint
# ==================================================

@app.get("/health")
def health():
    return {
        "status": "healthy"
    }


# ==================================================
# Authenticated Chat Endpoint
# ==================================================

@app.post("/chat")
def chat(
    request: ChatRequest,
    current_user: dict = Depends(
        get_current_user
    ),
):
    """
    Authenticated RAG chat endpoint with automatic Firestore conversation persistence.
    """

    question = request.question.strip()
    conversation_id = (
        request.conversation_id.strip()
        if request.conversation_id and request.conversation_id.strip()
        else str(uuid.uuid4())
    )

    if not question:
        raise HTTPException(
            status_code=400,
            detail="Question cannot be empty.",
        )

    # Firebase UID
    user_uid = current_user.get("uid")

    if not user_uid:
        raise HTTPException(
            status_code=401,
            detail="Authenticated user UID is missing.",
        )

    # Scoped chatbot instance per user & conversation
    chat_key = f"{user_uid}:{conversation_id}"
    if chat_key not in chatbots:
        new_bot = AgriGuideChat()
        # Hydrate from history if available
        try:
            conversations = history_db.get_user_history(user_uid)
            for conv in conversations:
                if conv.get("id") == conversation_id:
                    for msg in conv.get("messages", []):
                        if msg.get("role") == "user":
                            new_bot.state.update(msg.get("content", ""))
                    break
        except Exception as exc:
            print(f"[Hydration Warning] Context hydration deferred: {exc}")
        chatbots[chat_key] = new_bot
    
    chatbot = chatbots[chat_key]

    try:
        answer = chatbot.chat(question)
    except Exception as exc:
        print(
            f"[AgriGuide Chat Error] {exc}"
        )
        raise HTTPException(
            status_code=500,
            detail="Failed to generate answer.",
        ) from exc

    # Persist question and answer pair to Firestore
    try:
        updated_conv = history_db.append_chat_turn(
            user_uid=user_uid,
            conversation_id=conversation_id,
            question=question,
            answer=answer,
            user_msg_id=request.user_message_id,
            assistant_msg_id=request.assistant_message_id,
        )
    except Exception as exc:
        print(f"[History Save Error] Failed to persist chat turn: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Failed to persist conversation history to database.",
        ) from exc

    return {
        "question": question,
        "answer": answer,
        "conversation_id": conversation_id,
        "conversation": updated_conv,
    }


# ==================================================
# History Endpoints
# ==================================================

@app.get("/history")
def get_history(current_user: dict = Depends(get_current_user)):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authenticated user UID is missing.")
    try:
        conversations = history_db.get_user_history(user_uid)
        return conversations
    except Exception as exc:
        print(f"[History] get_history Firestore unavailable: {exc}")
        raise HTTPException(status_code=503, detail="History service temporarily unavailable.")

@app.post("/history")
def save_history(
    conversations: list = Body(...),
    current_user: dict = Depends(get_current_user)
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authenticated user UID is missing.")
    try:
        history_db.save_user_history(user_uid, conversations)
        return {"status": "success"}
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))
    except Exception as exc:
        print(f"[History] save_history Firestore unavailable: {exc}")
        raise HTTPException(status_code=503, detail="History service temporarily unavailable.")

@app.delete("/history/{conversation_id}")
def delete_history_item(
    conversation_id: str,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authenticated user UID is missing.")
    try:
        remaining = history_db.delete_user_conversation(user_uid, conversation_id)
        return {"status": "success", "conversations": remaining}
    except Exception as exc:
        print(f"[History] delete_history failed: {exc}")
        raise HTTPException(status_code=503, detail="Failed to delete conversation.")


# ==================================================
# TTS Endpoint (Cloud TTS for Tamil)
# ==================================================

@app.post("/tts/tamil")
def generate_tamil_tts(
    request: TTSRequest,
    current_user: dict = Depends(get_current_user),
):
    """
    Generate Tamil Text-to-Speech using a Cloud Provider.
    Falls back to gTTS if Google Cloud credentials are not configured.
    """
    text = request.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text cannot be empty.")
    
    # 1. Try Google Cloud TTS (Premium) if GOOGLE_APPLICATION_CREDENTIALS exists
    if "GOOGLE_APPLICATION_CREDENTIALS" in os.environ:
        try:
            from google.cloud import texttospeech
            client = texttospeech.TextToSpeechClient()
            synthesis_input = texttospeech.SynthesisInput(text=text)
            voice = texttospeech.VoiceSelectionParams(
                language_code="ta-IN",
                name="ta-IN-Standard-A"
            )
            audio_config = texttospeech.AudioConfig(
                audio_encoding=texttospeech.AudioEncoding.MP3
            )
            response = client.synthesize_speech(
                input=synthesis_input, voice=voice, audio_config=audio_config
            )
            audio_bytes = response.audio_content
            return Response(
                content=audio_bytes, 
                media_type="audio/mpeg",
                headers={
                    "Content-Disposition": "inline; filename=speech.mp3",
                    "Content-Length": str(len(audio_bytes)),
                    "Accept-Ranges": "bytes",
                    "Cache-Control": "no-cache",
                }
            )
        except Exception as e:
            print(f"[Google Cloud TTS Error] {e} - Falling back to gTTS")
            
    # 2. Fallback to gTTS (Free, no API keys required)
    try:
        from gtts import gTTS
        tts = gTTS(text, lang='ta')
        fp = io.BytesIO()
        tts.write_to_fp(fp)
        audio_bytes = fp.getvalue()
        return Response(
            content=audio_bytes, 
            media_type="audio/mpeg",
            headers={
                "Content-Disposition": "inline; filename=speech.mp3",
                "Content-Length": str(len(audio_bytes)),
                "Accept-Ranges": "bytes",
                "Cache-Control": "no-cache",
            }
        )
    except Exception as e:
        print(f"[gTTS Error] {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to generate Tamil speech from cloud providers."
        ) from e


# ==================================================
# Central Gmail One-Time OAuth Authorization
# ==================================================

def _get_central_gmail_admins() -> set[str]:
    raw = (os.getenv("CENTRAL_GMAIL_ADMIN_EMAILS") or "").strip()
    admins = {CENTRAL_GMAIL_SENDER}
    if raw:
        admins.update(e.strip().lower() for e in raw.split(",") if e.strip())
    return admins


def is_central_gmail_admin(current_user: dict) -> bool:
    email = (current_user.get("email") or "").strip().lower()
    return bool(email and email in _get_central_gmail_admins())


def _get_safe_return_origin(request: Request) -> str | None:
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin and origin in allowed_origins:
        return origin
    referer = (request.headers.get("referer") or "").strip()
    if referer:
        parsed = urllib.parse.urlparse(referer)
        candidate = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
        if candidate in allowed_origins:
            return candidate
    return None


def _oauth_callback_response(return_origin: str | None, params: dict, json_payload: dict, status_code: int = 200):
    if return_origin and return_origin in allowed_origins:
        query = urllib.parse.urlencode(params)
        return RedirectResponse(url=f"{return_origin}/?{query}", status_code=302)
    if status_code >= 400:
        raise HTTPException(
            status_code=status_code,
            detail=json_payload.get("detail") or json_payload.get("message") or "OAuth error.",
        )
    return json_payload


@app.get("/auth/google/url")
def central_gmail_auth_url(
    request: Request,
    current_user: dict = Depends(get_current_user),
):
    """
    Generate a Google OAuth URL preselected for the fixed central Gmail sender
    (dhanuanbu0724@gmail.com). Restricted to the AgriGuide administrator.
    """
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    if not is_central_gmail_admin(current_user):
        raise HTTPException(
            status_code=403,
            detail="Only the AgriGuide administrator can connect the central Gmail account.",
        )

    try:
        return_origin = _get_safe_return_origin(request)
        state = create_oauth_state(
            initiated_by_uid=user_uid,
            expected_email=CENTRAL_GMAIL_SENDER,
            return_origin=return_origin,
        )
        url, code_verifier = get_authorization_url(
            state,
            login_hint=CENTRAL_GMAIL_SENDER,
        )
        save_oauth_code_verifier(state, code_verifier)

        return {
            "authorization_url": url,
            "central_sender": CENTRAL_GMAIL_SENDER,
        }
    except Exception as exc:
        print(f"[Central Gmail URL ERROR] {type(exc).__name__}: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Unable to start central Gmail authorization.",
        ) from exc


@app.get("/auth/google/callback")
def central_gmail_auth_callback(
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    """
    Complete Google OAuth for the central sender account.
    Strictly verifies that the authorized Google account is dhanuanbu0724@gmail.com
    before saving its encrypted refresh token.
    """
    if error:
        origin = None
        if state:
            oauth_data = consume_oauth_state(state)
            origin = oauth_data.get("return_origin") if oauth_data else None
        reason = (
            f"Google OAuth access was denied ({error}). Ensure {CENTRAL_GMAIL_SENDER} is added "
            "as an OAuth Test User in Google Cloud Console and grant Gmail permissions."
            if error == "access_denied"
            else f"Google authorization failed ({error})."
        )
        return _oauth_callback_response(
            origin,
            {"central_gmail": "error", "reason": reason},
            {"detail": reason},
            status_code=400,
        )

    if not code or not state:
        raise HTTPException(status_code=400, detail="Missing OAuth code or state.")

    oauth_data = consume_oauth_state(state)
    if not oauth_data:
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state.")

    code_verifier = oauth_data.get("code_verifier")
    expected_email = (oauth_data.get("expected_email") or CENTRAL_GMAIL_SENDER).strip().lower()
    return_origin = oauth_data.get("return_origin")

    if not code_verifier:
        return _oauth_callback_response(
            return_origin,
            {"central_gmail": "error", "reason": "OAuth verification data is missing."},
            {"detail": "OAuth verification data is missing."},
            status_code=400,
        )

    try:
        credentials = exchange_code(code, state, code_verifier)
        authorized_email = get_authorized_email(credentials)

        if authorized_email != expected_email:
            revoke_oauth_credentials(credentials)
            print(
                f"[Central Gmail OAuth Mismatch] Rejected {authorized_email}; expected {expected_email}."
            )
            detail_msg = (
                f"Only the central AgriGuide account ({expected_email}) can be authorized. "
                f"You signed in as {authorized_email}."
            )
            return _oauth_callback_response(
                return_origin,
                {
                    "central_gmail": "mismatch",
                    "expected": expected_email,
                    "got": authorized_email,
                },
                {"detail": detail_msg},
                status_code=403,
            )

        save_central_gmail_token(credentials, authorized_email)

        return _oauth_callback_response(
            return_origin,
            {"central_gmail": "connected", "email": authorized_email},
            {
                "success": True,
                "message": f"Central Gmail sender ({authorized_email}) authorized successfully.",
                "sender_email": authorized_email,
            },
            status_code=200,
        )

    except HTTPException:
        raise
    except Exception as exc:
        print(f"[Central Gmail OAuth ERROR] {type(exc).__name__}: {exc}")
        return _oauth_callback_response(
            return_origin,
            {"central_gmail": "error", "reason": "Central Gmail authorization failed."},
            {"detail": "Central Gmail authorization failed."},
            status_code=500,
        )


# ==================================================
# Centralized AI Email Agent Integration
# ==================================================

class EmailDraftRequest(BaseModel):
    to: str
    subject: str
    body: str


class EmailConfirmRequest(BaseModel):
    draft_id: str


class EmailIntentRequest(BaseModel):
    message: str


class EmailGenerateRequest(BaseModel):
    prompt: str
    language: str = "english"
    mode: str = "direct_recommendation"
    recipient_role: str | None = None
    details: dict | None = None


@app.get("/email/health")
def email_health(current_user: dict = Depends(get_current_user)):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")
    status = get_email_config_status()
    status["is_admin"] = is_central_gmail_admin(current_user)
    return status


@app.post("/email/draft")
def create_centralized_email_draft(
    request: EmailDraftRequest,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    config_status = get_email_config_status()
    if not config_status["configured"]:
        raise HTTPException(
            status_code=503,
            detail="Email service is not configured on the server. " + " ".join(config_status["issues"]),
        )

    try:
        recipient = validate_email_address(request.to)
        subject = validate_subject(request.subject)
        body = validate_body(request.body)
    except EmailValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if not check_user_rate_limit(user_uid):
        raise HTTPException(
            status_code=429,
            detail="Hourly email limit reached. Please wait before creating more drafts.",
        )

    try:
        draft = create_email_draft(
            user_id=user_uid,
            recipient_email=recipient,
            sender_email=CENTRAL_GMAIL_SENDER,
            subject=subject,
            message_body=body,
            provider="gmail",
        )
    except Exception as exc:
        print(f"[Email Draft Error] {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Failed to store email draft.") from exc

    return {
        "success": True,
        "draft_id": draft["id"],
        "sender_email": draft["sender_email"],
        "status": draft["status"],
        "expires_at": draft["expires_at"],
        "email": {
            "to": draft["recipient_email"],
            "subject": draft["subject"],
            "body": draft["message_body"],
        },
        "message": "Review this email and confirm before sending.",
    }


@app.get("/email/draft/{draft_id}")
def get_centralized_email_draft(
    draft_id: str,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    draft = get_email_draft(user_uid, draft_id.strip())
    if not draft:
        raise HTTPException(status_code=404, detail="Email draft not found.")

    return {
        "draft_id": draft["id"],
        "sender_email": draft["sender_email"],
        "status": draft["status"],
        "expires_at": draft["expires_at"],
        "provider_message_id": draft["provider_message_id"],
        "email": {
            "to": draft["recipient_email"],
            "subject": draft["subject"],
            "body": draft["message_body"],
        },
    }


@app.put("/email/draft/{draft_id}")
def edit_centralized_email_draft(
    draft_id: str,
    request: EmailDraftRequest,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_draft_id = draft_id.strip()
    if not clean_draft_id:
        raise HTTPException(status_code=400, detail="Draft ID is required.")

    try:
        recipient = validate_email_address(request.to)
        subject = validate_subject(request.subject)
        body = validate_body(request.body)
    except EmailValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    updated = update_email_draft(
        user_id=user_uid,
        draft_id=clean_draft_id,
        recipient_email=recipient,
        subject=subject,
        message_body=body,
    )
    if not updated:
        raise HTTPException(
            status_code=400,
            detail="Draft is invalid, expired, or cannot be edited.",
        )

    return {
        "success": True,
        "draft_id": updated["id"],
        "sender_email": updated["sender_email"],
        "status": updated["status"],
        "email": {
            "to": updated["recipient_email"],
            "subject": updated["subject"],
            "body": updated["message_body"],
        },
        "message": "Draft updated successfully.",
    }


@app.delete("/email/draft/{draft_id}")
def delete_centralized_email_draft(
    draft_id: str,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_draft_id = draft_id.strip()
    if not clean_draft_id:
        raise HTTPException(status_code=400, detail="Draft ID is required.")

    cancelled = cancel_email_draft(user_uid, clean_draft_id)
    if not cancelled:
        raise HTTPException(
            status_code=400,
            detail="Draft is invalid, expired, or already processed.",
        )

    return {
        "success": True,
        "message": "Email draft cancelled.",
    }


@app.post("/email/send")
def send_centralized_email(
    request: EmailConfirmRequest,
    current_user: dict = Depends(get_current_user),
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    clean_draft_id = (request.draft_id or "").strip()
    if not clean_draft_id:
        raise HTTPException(status_code=400, detail="Draft ID is required.")

    # Atomically claim pending, non-expired draft owned by user_uid
    draft = claim_email_draft_for_sending(user_uid, clean_draft_id)
    if not draft:
        raise HTTPException(
            status_code=400,
            detail="Draft is invalid, expired, or already used.",
        )

    try:
        result = send_transactional_email(
            to_email=draft["recipient_email"],
            subject=draft["subject"],
            body_text=draft["message_body"],
            idempotency_key=f"agriguide-{clean_draft_id}",
        )
        mark_email_sent(clean_draft_id, result["message_id"])

        return {
            "success": True,
            "message": "Email sent successfully.",
            "message_id": result["message_id"],
            "sender_email": result["sender_email"],
            "provider": result["provider"],
        }

    except EmailProviderAuthError as exc:
        mark_email_failed(clean_draft_id, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    except EmailValidationError as exc:
        mark_email_failed(clean_draft_id, str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    except EmailRateLimitError as exc:
        mark_email_failed(clean_draft_id, str(exc))
        raise HTTPException(status_code=429, detail=str(exc)) from exc

    except EmailConfigError as exc:
        mark_email_failed(clean_draft_id, str(exc))
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    except EmailDeliveryError as exc:
        mark_email_failed(clean_draft_id, str(exc))
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    except Exception as exc:
        print(f"[Email Send Error] {type(exc).__name__}: {exc}")
        mark_email_failed(clean_draft_id, "Unexpected email delivery failure.")
        raise HTTPException(status_code=502, detail="Unable to send email.") from exc


@app.get("/email/history")
def list_user_email_history(
    current_user: dict = Depends(get_current_user),
    limit: int = 20,
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    try:
        items = get_user_email_history(user_uid, limit=limit)
        return {"emails": items}
    except Exception as exc:
        print(f"[Email History Error] {type(exc).__name__}: {exc}")
        raise HTTPException(status_code=500, detail="Unable to load email history.") from exc


@app.post("/email/webhook")
async def email_delivery_webhook(
    request: Request,
    x_webhook_signature: str | None = Header(default=None),
):
    raw_body = await request.body()
    if not verify_webhook_signature(raw_body, x_webhook_signature):
        raise HTTPException(status_code=401, detail="Invalid webhook signature.")

    try:
        payload = json.loads(raw_body.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Invalid webhook payload.") from exc

    event_type = (payload.get("type") or "").strip().lower()
    data = payload.get("data") or {}
    provider_msg_id = (data.get("email_id") or data.get("id") or "").strip()

    status_map = {
        "email.delivered": "delivered",
        "email.bounced": "bounced",
        "email.failed": "failed",
    }
    mapped_status = status_map.get(event_type)

    updated = False
    if mapped_status and provider_msg_id:
        updated = update_delivery_status_by_provider_id(provider_msg_id, mapped_status)

    return {"received": True, "updated": updated}


# ==================================================
# Intelligent Agricultural Email Assistant Endpoints
# ==================================================

@app.post("/email-assistant/analyze")
def analyze_email_request(
    request: EmailIntentRequest,
    current_user: dict = Depends(get_current_user)
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    return detect_email_intent(request.message)


@app.post("/email-assistant/generate")
def generate_email_draft_content(
    request: EmailGenerateRequest,
    current_user: dict = Depends(get_current_user)
):
    user_uid = current_user.get("uid")
    if not user_uid:
        raise HTTPException(status_code=401, detail="Authentication required.")

    prompt_text = (request.prompt or "").strip()
    if not prompt_text and not request.details:
        raise HTTPException(status_code=400, detail="Email prompt or details are required.")

    try:
        generated = generate_agricultural_email(
            prompt=prompt_text,
            language=(request.language or "english").strip().lower(),
            mode=(request.mode or "direct_recommendation").strip().lower(),
            recipient_role=request.recipient_role,
            details=request.details or {},
        )
        return generated
    except Exception as exc:
        print(f"[Email Assistant Generate ERROR] {type(exc).__name__}: {exc}")
        raise HTTPException(
            status_code=500,
            detail="Unable to generate email draft."
        ) from exc


# ==================================================
# Production Entry Point (Render / Local)
# ==================================================

if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    uvicorn.run(
        "backend.app.main:app",
        host="0.0.0.0",
        port=port,
        reload=False,
    )