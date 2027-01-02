"""
AgriGuide — Neon PostgreSQL Email Activity Storage
==================================================

Stores email drafts and sent email activity in the isolated `email_activity`
table without touching `agricultural_documents` or any vector indexes.
"""

from pathlib import Path
from typing import Any
import uuid

from backend.vectorstore.neon_db import get_connection

_MIGRATION_FILE = Path(__file__).resolve().parents[1] / "migrations" / "001_create_email_activity.sql"
_TABLE_ENSURED = False


def ensure_email_activity_table() -> None:
    global _TABLE_ENSURED
    if _TABLE_ENSURED:
        return

    sql = _MIGRATION_FILE.read_text(encoding="utf-8")
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(sql)
        conn.commit()
        _TABLE_ENSURED = True
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _row_to_dict(row) -> dict[str, Any] | None:
    if not row:
        return None
    return {
        "id": str(row[0]),
        "user_id": row[1],
        "recipient_email": row[2],
        "sender_email": row[3],
        "subject": row[4],
        "message_body": row[5],
        "status": row[6],
        "provider": row[7],
        "provider_message_id": row[8],
        "error_message": row[9],
        "created_at": row[10].isoformat() if row[10] else None,
        "sent_at": row[11].isoformat() if row[11] else None,
        "expires_at": row[12].isoformat() if row[12] else None,
    }


_SELECT_COLS = """
    id, user_id, recipient_email, sender_email, subject, message_body,
    status, provider, provider_message_id, error_message, created_at, sent_at, expires_at
"""


def check_user_rate_limit(user_id: str, max_per_hour: int = 20) -> bool:
    """Return True if user is within hourly email draft/send rate limit."""
    ensure_email_activity_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT COUNT(*)
                FROM email_activity
                WHERE user_id = %s
                  AND status != 'cancelled'
                  AND created_at >= NOW() - INTERVAL '1 hour'
                """,
                (user_id,),
            )
            count = cur.fetchone()[0]
            return count < max_per_hour
    finally:
        conn.close()


def create_email_draft(
    user_id: str,
    recipient_email: str,
    sender_email: str,
    subject: str,
    message_body: str,
    provider: str = "resend",
) -> dict[str, Any]:
    ensure_email_activity_table()
    draft_id = str(uuid.uuid4())
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                INSERT INTO email_activity (
                    id, user_id, recipient_email, sender_email,
                    subject, message_body, status, provider
                )
                VALUES (%s, %s, %s, %s, %s, %s, 'pending', %s)
                RETURNING {_SELECT_COLS}
                """,
                (draft_id, user_id, recipient_email, sender_email, subject, message_body, provider),
            )
            row = cur.fetchone()
        conn.commit()
        return _row_to_dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_email_draft(user_id: str, draft_id: str) -> dict[str, Any] | None:
    ensure_email_activity_table()
    try:
        uuid.UUID(str(draft_id))
    except ValueError:
        return None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # Expire stale pending drafts atomically before returning
            cur.execute(
                """
                UPDATE email_activity
                SET status = 'expired'
                WHERE id = %s AND user_id = %s AND status = 'pending' AND expires_at <= NOW()
                """,
                (draft_id, user_id),
            )
            cur.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM email_activity
                WHERE id = %s AND user_id = %s
                """,
                (draft_id, user_id),
            )
            row = cur.fetchone()
        conn.commit()
        return _row_to_dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_email_draft(
    user_id: str,
    draft_id: str,
    recipient_email: str,
    subject: str,
    message_body: str,
) -> dict[str, Any] | None:
    ensure_email_activity_table()
    try:
        uuid.UUID(str(draft_id))
    except ValueError:
        return None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                UPDATE email_activity
                SET recipient_email = %s,
                    subject = %s,
                    message_body = %s
                WHERE id = %s
                  AND user_id = %s
                  AND status = 'pending'
                  AND expires_at > NOW()
                RETURNING {_SELECT_COLS}
                """,
                (recipient_email, subject, message_body, draft_id, user_id),
            )
            row = cur.fetchone()
        conn.commit()
        return _row_to_dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def cancel_email_draft(user_id: str, draft_id: str) -> bool:
    ensure_email_activity_table()
    try:
        uuid.UUID(str(draft_id))
    except ValueError:
        return False

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE email_activity
                SET status = 'cancelled'
                WHERE id = %s AND user_id = %s AND status = 'pending'
                RETURNING id
                """,
                (draft_id, user_id),
            )
            row = cur.fetchone()
        conn.commit()
        return row is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def claim_email_draft_for_sending(user_id: str, draft_id: str) -> dict[str, Any] | None:
    """
    Atomically transition a pending, non-expired draft owned by user_id to 'sending'.
    Prevents duplicate sends across concurrent requests.
    """
    ensure_email_activity_table()
    try:
        uuid.UUID(str(draft_id))
    except ValueError:
        return None

    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE email_activity
                SET status = 'expired'
                WHERE id = %s AND user_id = %s AND status = 'pending' AND expires_at <= NOW()
                """,
                (draft_id, user_id),
            )
            cur.execute(
                f"""
                UPDATE email_activity
                SET status = 'sending'
                WHERE id = %s
                  AND user_id = %s
                  AND status = 'pending'
                  AND expires_at > NOW()
                RETURNING {_SELECT_COLS}
                """,
                (draft_id, user_id),
            )
            row = cur.fetchone()
        conn.commit()
        return _row_to_dict(row)
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_email_sent(draft_id: str, provider_message_id: str) -> None:
    ensure_email_activity_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE email_activity
                SET status = 'sent',
                    provider_message_id = %s,
                    error_message = NULL,
                    sent_at = NOW()
                WHERE id = %s
                """,
                (provider_message_id, draft_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mark_email_failed(draft_id: str, error_message: str) -> None:
    ensure_email_activity_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE email_activity
                SET status = 'failed',
                    error_message = %s
                WHERE id = %s
                """,
                (str(error_message)[:500], draft_id),
            )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def update_delivery_status_by_provider_id(provider_message_id: str, status: str) -> bool:
    if status not in ("delivered", "bounced", "failed"):
        return False
    ensure_email_activity_table()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE email_activity
                SET status = %s
                WHERE provider_message_id = %s
                RETURNING id
                """,
                (status, provider_message_id),
            )
            row = cur.fetchone()
        conn.commit()
        return row is not None
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_user_email_history(user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    ensure_email_activity_table()
    safe_limit = min(max(1, int(limit)), 100)
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT {_SELECT_COLS}
                FROM email_activity
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (user_id, safe_limit),
            )
            rows = cur.fetchall()
        return [_row_to_dict(r) for r in rows]
    finally:
        conn.close()
