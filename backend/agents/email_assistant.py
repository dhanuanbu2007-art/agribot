"""
AgriGuide — Multilingual Agricultural Email Assistant
=====================================================

Supports:
- Robust multilingual email intent detection (Tamil, English, Tanglish, mixed)
- Mode classification:
    * "simple_send"           -> Direct email send (e.g. "Send an email to user@gmail.com")
    * "direct_recommendation" -> Retrieve RAG + generate recommendations + draft immediately
    * "discussion"            -> Gradually gather agricultural details before drafting
- RAG-grounded email generation using existing Neon retriever & Gemini client
- Safe fallback when RAG retrieval is insufficient (neutral inspection request)
- Zero fabricated diagnoses, pesticide doses, statistics, or official email addresses
"""

import json
import re
from typing import Any

from backend.retrieval.conversation_state import detect_crop
from backend.retrieval.language_detector import detect_language


# ============================================================
# Constants & Patterns
# ============================================================

EMAIL_ADDRESS_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
INLINE_EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")

# Email nouns across English, Tanglish, and Tamil
_EMAIL_NOUN_EN = (
    r"\b(?:e-?mail|mail|email)\b"
)
_EMAIL_NOUN_TA = (
    r"(?:மெயில்|ஈமெயில்|இமெயில்|மின்\s*அஞ்சல்|மின்னஞ்சல்|மெயில)"
)

# Action verbs indicating intent to send/compose/prepare an email
_EMAIL_VERB_EN = (
    r"\b(?:send|compose|draft|write|prepare|forward|submit|create)\b"
)
_EMAIL_VERB_TANGLISH = (
    r"\b(?:anuppunga|anuppu|anuppanum|anuppa|anuppalaam|anuppi|anuppuveenga|send\s*pannunga|send\s*pannanum|send\s*panna|mail\s*podunga|mail\s*podanum|prepare\s*pannunga|ezhuthunga|ezhuthanum)\b"
)
_EMAIL_VERB_TA = (
    r"(?:அனுப்புங்க|அனுப்பவும்|அனுப்பணும்|அனுப்ப\s*வேண்டும்|அனுப்பு|அனுப்பலாம்|அனுப்பி|எழுதுங்க|எழுதணும்|எழுத\s*வேண்டும்|தயார்\s*செய்|தயாரி|தயாரிக்க|தயாரியுங்கள்)"
)

# Recommendation / direct-mode signals
_DIRECT_REC_PATTERNS = [
    r"\brecommendations?\b",
    r"\bsuggestions?\b",
    r"\badvice\b",
    r"\bexplain(?:ing)?\b",
    r"\bsummariz(?:e|ing)\b",
    r"\babout\b",
    r"\bregarding\b",
    r"\bgovernment\s+schemes?\b",
    r"\bschemes?\b",
    r"\bsubsid(?:y|ies)\b",
    r"\bwithout asking\b",
    r"\bdon'?t ask\b",
    r"\bdo not ask\b",
    r"\bdirectly\b",
    r"\bautomatically\b",
    r"\bprepare an? (?:e-?mail|mail)\b",
    r"\bdraft an? (?:e-?mail|mail)\b",
    r"\byour recommendations?\b",
    r"\bunga(?:l)?\s*(?:recommendations?|suggestions?|advice|parinthuraigal|parinthurai)\b",
    r"\b(?:recommendations?|suggestions?)\s*(?:oda|udane|solli|sethu|serthu)\b",
    r"பரிந்துரை",
    r"ஆலோசனை",
    r"திட்டங்கள்|திட்டம்",
    r"விளக்கி",
    r"கேள்வி\s*கேட்காமல்",
    r"நேரடியாக",
    r"தயார்\s*செய்|தயாரிக்க|தயாரியுங்கள்",
]

# Agricultural issue / discussion signals
_AGRI_ISSUE_PATTERNS = [
    r"\bdisease[s]?\b",
    r"\bpest[s]?\b",
    r"\binfection\b",
    r"\bproblem[s]?\b",
    r"\bissue[s]?\b",
    r"\bsymptom[s]?\b",
    r"\bblight\b",
    r"\bwilt\b",
    r"\brot\b",
    r"\bspot[s]?\b",
    r"\byellow(?:ing)?\b",
    r"\bdry(?:ing)?\b",
    r"\binsect[s]?\b",
    r"\battack\b",
    r"\bvaruthu\b",
    r"\bvanthuruchu\b",
    r"\bnariya\b",
    r"\bkedu\b",
    r"\bprachanai\b",
    r"\bnoai\b",
    r"\bnoi\b",
    r"\bpoochi\b",
    r"\bkaayuthu\b",
    r"\bpulli\b",
    r"நோய்",
    r"பூச்சி",
    r"தாக்குதல்",
    r"பிரச்சனை",
    r"புள்ளி",
    r"காய்ந்து",
    r"வாடி",
    r"மஞ்சள்",
    r"சேதம்",
    r"அறிகுறி",
    r"பாதிப்பு",
]

# Tanglish vocabulary markers (Romanized Tamil)
_TANGLISH_MARKERS = {
    "enakku", "enaku", "enga", "ennoda", "ungala", "unga", "ungaloda",
    "anuppunga", "anuppu", "anuppanum", "anuppa", "anuppalaam",
    "pannunga", "pannanum", "panna", "pannu", "podunga", "podanum",
    "oru", "varuthu", "vanthuruchu", "irukku", "iruku", "illai", "illa",
    "pathi", "paththi", "nariya", "konjam", "solli", "sethu", "serthu",
    "oda", "kuda", "ku", "la", "le", "payir", "payirla", "namma", "oorla",
    "mavattam", "kiramam", "ilai", "sedi", "noai", "noi", "poochi",
    "vivasayam", "vivasayi", "athigari", "parinthuraigal", "ezhuthunga",
}

# Known agricultural authority roles (NO guessed email addresses!)
_RECIPIENT_ROLE_PATTERNS = [
    ("District Agriculture Officer", [
        r"\bdistrict\s+agricultur(?:e|al)\s+officer\b",
        r"\bdao\b",
        r"மாவட்ட\s*வேளாண்மை?\s*அதிகாரி",
        r"மாவட்ட\s*விவசாய\s*அதிகாரி",
    ]),
    ("Assistant Director of Agriculture", [
        r"\bassistant\s+director\s+of\s+agriculture\b",
        r"\bada\b",
        r"உதவி\s*இயக்குநர்",
        r"வேளாண்மை\s*உதவி\s*இயக்குநர்",
    ]),
    ("Head of Agriculture Department", [
        r"\bhead\s+of\s+(?:the\s+)?agricultur(?:e|al)\s+department\b",
        r"\bagricultur(?:e|al)\s+department\s+head\b",
        r"வேளாண்மை?\s*துறை\s*தலைவர்",
        r"விவசாய\s*துறை\s*தலைவர்",
    ]),
    ("Agriculture Officer", [
        r"\bagricultur(?:e|al)\s+officer\b",
        r"\bagri\s+officer\b",
        r"\bao\b",
        r"விவசாய\s*அதிகாரி",
        r"வேளாண்மை?\s*அதிகாரி",
        r"வேளாண்\s*அதிகாரி",
    ]),
]

# Non-email question starters that should NOT falsely trigger email mode
_NON_EMAIL_GUARD_RE = re.compile(
    r"^(?:what is|what are|how do|how does|how to|why is|why does|when should|tell me about|explain)\s+(?:an?\s+)?(?:e-?mail|mail)\b",
    re.IGNORECASE,
)


# ============================================================
# Helper Functions
# ============================================================

def is_valid_email(value: str) -> bool:
    if not value or not isinstance(value, str):
        return False
    stripped = value.strip()
    if "\r" in stripped or "\n" in stripped:
        return False
    return bool(EMAIL_ADDRESS_RE.fullmatch(stripped))


def sanitize_subject(subject: str) -> str:
    return re.sub(r"[\r\n]+", " ", str(subject or "")).strip()


def detect_preferred_language(text: str) -> str:
    """
    Detect language including Tanglish (Romanized Tamil).
    Returns one of: "tamil", "tanglish", "mixed_tamil", "mixed_english", "english".
    """
    base = detect_language(text)
    if base in ("tamil", "mixed_tamil"):
        return base

    words = set(re.findall(r"[a-zA-Z]+", (text or "").lower()))
    tanglish_hits = words.intersection(_TANGLISH_MARKERS)

    if len(tanglish_hits) >= 2:
        return "tanglish"
    if len(tanglish_hits) == 1 and any(
        w in tanglish_hits
        for w in ("anuppunga", "anuppanum", "anuppa", "pannunga", "pannanum", "enakku", "enaku", "paththi", "pathi")
    ):
        return "tanglish"

    return base


def _detect_recipient_role(text: str) -> str | None:
    lowered = text.lower()
    for role_name, patterns in _RECIPIENT_ROLE_PATTERNS:
        for pat in patterns:
            if re.search(pat, lowered, re.IGNORECASE):
                return role_name
    return None


def _matches_any(text: str, patterns: list[str]) -> bool:
    for pat in patterns:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


# ============================================================
# 1. Multilingual Email Intent Detection
# ============================================================

def detect_email_intent(message: str) -> dict[str, Any]:
    """
    Determine whether a user message intends to compose/send an email
    in Tamil, English, Tanglish, or mixed Tamil-English.

    Returns dict:
        {
            "is_email_intent": bool,
            "mode": "simple_send" | "discussion" | "direct_recommendation" | None,
            "language": "tamil" | "tanglish" | "mixed_tamil" | "mixed_english" | "english",
            "recipient_email": str | None,
            "invalid_recipient": bool,
            "recipient_role": str | None,
            "detected_crop": str | None,
        }
    """
    text = (message or "").strip()
    language = detect_preferred_language(text)

    base_result = {
        "is_email_intent": False,
        "mode": None,
        "language": language,
        "recipient_email": None,
        "invalid_recipient": False,
        "recipient_role": None,
        "detected_crop": detect_crop(text),
    }

    if not text or _NON_EMAIL_GUARD_RE.search(text):
        return base_result

    # Avoid false positives like "send email notifications about crops"
    if re.search(r"\b(?:e-?mail|mail)\s+(?:notifications?|alerts?|settings|config|address\s+of|id\s+of)\b", text, re.IGNORECASE):
        return base_result

    has_email_noun = bool(
        re.search(_EMAIL_NOUN_EN, text, re.IGNORECASE)
        or re.search(_EMAIL_NOUN_TA, text)
    )
    has_email_verb = bool(
        re.search(_EMAIL_VERB_EN, text, re.IGNORECASE)
        or re.search(_EMAIL_VERB_TANGLISH, text, re.IGNORECASE)
        or re.search(_EMAIL_VERB_TA, text)
    )
    # Direct pattern: "email example@gmail.com" / "mail to dao@..."
    direct_email_cmd = bool(
        re.match(r"^(?:please\s+)?(?:e-?mail|mail)\s+(?:to\s+\S+|[^\s@]+@[^\s@]+\.[^\s@]+)", text, re.IGNORECASE)
    )

    if not ((has_email_noun and has_email_verb) or direct_email_cmd):
        return base_result

    # Extract one or more explicit email addresses if present
    found_emails = INLINE_EMAIL_RE.findall(text)
    recipient_email = None
    invalid_recipient = False
    if found_emails:
        valid_list = []
        seen = set()
        for raw_addr in found_emails:
            candidate = raw_addr.strip()
            if is_valid_email(candidate):
                low = candidate.lower()
                if low not in seen:
                    seen.add(low)
                    valid_list.append(candidate)
            else:
                invalid_recipient = True
        if valid_list:
            recipient_email = ", ".join(valid_list)
    elif re.search(r"\bto\s+[^\s,]+\b", text, re.IGNORECASE):
        recipient_role_check = _detect_recipient_role(text)
        # Flag invalid only if the user wrote "to something" that isn't a known role or "me/you/him/her"
        to_match = re.search(r"\bto\s+([^\s,]+)", text, re.IGNORECASE)
        to_token = to_match.group(1).lower() if to_match else ""
        if not recipient_role_check and to_token not in ("the", "my", "an", "a", "our", "agriculture", "agri", "district", "assistant", "head", "officer"):
            invalid_recipient = True

    recipient_role = _detect_recipient_role(text)
    has_direct_rec = _matches_any(text, _DIRECT_REC_PATTERNS)
    has_agri_issue = _matches_any(text, _AGRI_ISSUE_PATTERNS) or bool(base_result["detected_crop"])

    # Classify mode
    if has_direct_rec:
        mode = "direct_recommendation"
    elif recipient_email and not recipient_role and not has_agri_issue:
        mode = "simple_send"
    elif has_agri_issue or recipient_role:
        mode = "discussion"
    else:
        mode = "simple_send"

    return {
        "is_email_intent": True,
        "mode": mode,
        "language": language,
        "recipient_email": recipient_email,
        "invalid_recipient": invalid_recipient,
        "recipient_role": recipient_role,
        "detected_crop": base_result["detected_crop"],
    }


# ============================================================
# 2. RAG-Grounded Agricultural Email Generation (Gemini)
# ============================================================

def _extract_json_object(raw_text: str) -> dict[str, Any] | None:
    if not raw_text:
        return None
    cleaned = raw_text.strip()
    # Strip markdown code fences if present
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass
    # Fallback: locate first {...} block
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        try:
            parsed = json.loads(cleaned[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return None
    return None


def _build_rag_query(prompt: str, details: dict[str, Any] | None) -> str:
    parts = []
    if details:
        if details.get("crop"):
            parts.append(str(details["crop"]))
        if details.get("symptoms"):
            parts.append(str(details["symptoms"]))
        if details.get("assistance"):
            parts.append(str(details["assistance"]))
    if prompt:
        parts.append(str(prompt))
    return " ".join(p.strip() for p in parts if p and str(p).strip()).strip()


def _format_rag_context(chunks: list[Any]) -> tuple[str, list[str]]:
    context_parts = []
    sources = []
    for chunk in chunks or []:
        payload = getattr(chunk, "payload", None) or {}
        text = (payload.get("text") or "").strip()
        if not text:
            continue
        doc_name = payload.get("document_name") or payload.get("source") or "Agricultural Guide"
        page = payload.get("page_number", "?")
        label = f"{doc_name} (p. {page})"
        if label not in sources:
            sources.append(label)
        context_parts.append(f"[Source: {doc_name}, Page {page}]\n{text}")
    return "\n\n".join(context_parts), sources


def _language_rule_for_email(language: str) -> str:
    if language in ("tamil", "mixed_tamil"):
        return (
            "Write BOTH the subject and the email body ENTIRELY in formal, polite, clear Tamil (தமிழ்). "
            "Technical terms such as crop names, disease names, or scientific names may stay in English if clearer."
        )
    if language == "tanglish":
        return (
            "The farmer used Tanglish (Romanized Tamil). Write a clear, polite, formal English email "
            "that preserves any crop names, village/district names, and reported symptoms accurately, "
            "so agricultural department officers can readily read and act on it."
        )
    return (
        "Write BOTH the subject and the email body in clear, polite, formal English."
    )


def _neutral_fallback_email(
    language: str,
    recipient_role: str | None,
    details: dict[str, Any],
    prompt: str,
) -> dict[str, str]:
    role = recipient_role or "Agriculture Officer"
    crop = details.get("crop") or "crop"
    district = details.get("district") or ""
    village = details.get("village") or ""
    symptoms = details.get("symptoms") or prompt or ""
    farmer_name = details.get("farmer_name") or ""

    if language in ("tamil", "mixed_tamil"):
        location_line = ""
        if village or district:
            location_line = f"இடம்: {', '.join(p for p in [village, district] if p)}\n"
        sign_off = farmer_name if farmer_name else "அன்புள்ள விவசாயி"
        subject = f"{crop} பயிர் தொடர்பாக கள ஆய்வு கோரிக்கை"
        body = (
            f"மதிப்பிற்குரிய {role} அவர்களுக்கு,\n\n"
            f"வணக்கம்.\n\n"
            f"{location_line}"
            f"பயிர்: {crop}\n"
            f"கண்டறியப்பட்ட அறிகுறிகள் (உறுதிசெய்யப்பட்ட நோய் அல்ல): {symptoms}\n\n"
            f"மேற்கண்ட பயிர் பிரச்சனை தொடர்பாக நேரில் கள ஆய்வு செய்து, உரிய தொழில்நுட்ப "
            f"ஆலோசனைகளையும் நடவடிக்கைகளையும் வழங்குமாறு பணிவுடன் கேட்டுக்கொள்கிறேன்.\n\n"
            f"நன்றி,\n{sign_off}"
        )
        return {"subject": sanitize_subject(subject), "body": body}

    location_line = ""
    if village or district:
        location_line = f"Location: {', '.join(p for p in [village, district] if p)}\n"
    sign_off = farmer_name if farmer_name else "Concerned Farmer"
    subject = f"Request for Field Inspection Regarding {crop.title()} Issue"
    body = (
        f"Respected {role},\n\n"
        f"{location_line}"
        f"Crop: {crop}\n"
        f"Reported Symptoms (awaiting official confirmation): {symptoms}\n\n"
        f"I kindly request a field inspection by your department to assess the reported "
        f"symptoms and advise appropriate management measures.\n\n"
        f"Thank you for your assistance.\n\n"
        f"Sincerely,\n{sign_off}"
    )
    return {"subject": sanitize_subject(subject), "body": body}


def generate_agricultural_email(
    prompt: str,
    language: str = "english",
    mode: str = "direct_recommendation",
    recipient_role: str | None = None,
    details: dict[str, Any] | None = None,
    top_k: int = 5,
    retriever_fn=None,
    genai_client=None,
    model_name: str | None = None,
) -> dict[str, Any]:
    """
    Generate a grounded agricultural email draft using the existing Neon RAG
    retriever and Gemini client.

    Never invents diagnoses, pesticide quantities, statistics, or missing user details.
    If RAG retrieval is insufficient, produces a neutral request for field inspection.
    """
    clean_details = {
        k: str(v).strip()
        for k, v in (details or {}).items()
        if v is not None and str(v).strip()
    }

    if not clean_details.get("crop"):
        detected = detect_crop(prompt or "")
        if detected:
            clean_details["crop"] = detected

    rag_query = _build_rag_query(prompt, clean_details)

    # Lazy imports to keep module import fast and avoid circular dependencies / startup cost in unit tests
    if retriever_fn is None:
        from backend.retrieval.neon_retriever import retrieve_relevant_chunks
        retriever_fn = retrieve_relevant_chunks

    chunks = retriever_fn(rag_query, top_k=top_k) if rag_query else []
    rag_context, sources = _format_rag_context(chunks)
    has_sufficient_rag = bool(rag_context and len(rag_context) >= 80)

    if genai_client is None or not model_name:
        from backend.generation.gemini_generator import client as default_client, MODEL_NAME as default_model
        genai_client = genai_client or default_client
        model_name = model_name or default_model

    role_label = recipient_role or "the recipient (farmer / stakeholder)"
    details_block = "\n".join(
        f"- {k.replace('_', ' ').title()}: {v}" for k, v in clean_details.items()
    ) or "- No additional optional details provided."

    rag_instruction = (
        f"RELEVANT AGRICULTURAL INFORMATION FROM VERIFIED DOCUMENTS:\n{rag_context}"
        if has_sufficient_rag
        else (
            "RELEVANT AGRICULTURAL INFORMATION FROM VERIFIED DOCUMENTS:\n"
            "No sufficient document information was retrieved for this specific request. "
            "Write a neutral, factual email without inventing treatments, diagnoses, doses, or scheme details."
        )
    )

    llm_prompt = f"""
You are AgriGuide, an intelligent agricultural email drafting assistant.

Draft a professional, polite email addressed to: {role_label}

MODE: {mode}
USER REQUEST: {prompt}

PROVIDED DETAILS:
{details_block}

{rag_instruction}

STRICT SAFETY & ACCURACY RULES:
1. {_language_rule_for_email(language)}
2. Include a clear greeting, clear explanation or agricultural information based ONLY on the retrieved documents above, and an appropriate closing signed as AgriGuide Assistant (or the farmer's name if provided).
3. If describing a crop problem to an officer, clearly distinguish farmer-reported symptoms from confirmed diagnoses.
4. NEVER invent disease diagnoses, pesticide names/dosages, fertilizer quantities, government scheme rules, statistics, or promises.
5. NEVER invent missing optional details (farmer name, district, village, duration, affected area).
6. Subject MUST be a single line (no newlines).
7. Respond ONLY with a valid JSON object matching this exact schema:
{{"subject": "<single-line subject>", "body": "<formatted email body>"}}
""".strip()

    try:
        interaction = genai_client.interactions.create(
            model=model_name,
            input=llm_prompt,
        )
        raw_output = getattr(interaction, "output_text", "") or ""
        parsed = _extract_json_object(raw_output)
    except Exception as exc:
        print(f"[Email Assistant Warning] Gemini generation failed ({type(exc).__name__}); using safe fallback.")
        parsed = None

    if parsed and parsed.get("subject") and parsed.get("body"):
        subject = sanitize_subject(parsed["subject"])
        body = str(parsed["body"]).strip()
    else:
        fallback = _neutral_fallback_email(language, role_label, clean_details, prompt)
        subject = fallback["subject"]
        body = fallback["body"]

    return {
        "subject": subject,
        "body": body,
        "language": language,
        "mode": mode,
        "rag_chunks_used": len(chunks or []) if has_sufficient_rag else 0,
        "sources": sources if has_sufficient_rag else [],
    }
