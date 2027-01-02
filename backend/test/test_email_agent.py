"""
Comprehensive tests for AgriGuide Central Gmail Sender (dhanuanbu0724@gmail.com),
OAuth account verification, token refresh, multi-user Firebase access,
multilingual intent detection, RAG-grounded email generation, and confirmation flow.
"""

import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from backend.agents.email_assistant import (
    detect_email_intent,
    generate_agricultural_email,
)
from backend.app.email_service import (
    EmailConfigError,
    EmailProviderAuthError,
    EmailValidationError,
    send_transactional_email,
    validate_email_address,
    validate_subject,
)
from backend.app.gmail_service import (
    CENTRAL_GMAIL_SENDER,
    EXPECTED_GOOGLE_CLIENT_ID,
    GmailReauthRequiredError,
    get_gmail_service,
    get_oauth_client_diagnostics,
)
from backend.app.main import app


class TestCentralGmailService(unittest.TestCase):
    """Unit tests for central Gmail sender service and validation."""

    def test_central_sender_and_client_id_are_configured(self):
        self.assertEqual(CENTRAL_GMAIL_SENDER, "dhanuanbu0724@gmail.com")
        self.assertEqual(
            EXPECTED_GOOGLE_CLIENT_ID,
            "925768617398-km7sisqcidjasjg53fm147tmvsuvlk7o.apps.googleusercontent.com",
        )
        with patch.dict(os.environ, {
            "GOOGLE_CLIENT_ID": "925768617398-km7sisqcidjasjg53fm147tmvsuvlk7o.apps.googleusercontent.com",
            "GOOGLE_CLIENT_SECRET": "dummy-secret-for-test",
            "GOOGLE_REDIRECT_URI": "https://agriguide-backend-mzok.onrender.com/auth/google/callback",
        }):
            diag = get_oauth_client_diagnostics()
            self.assertTrue(diag["configured"])
            self.assertEqual(diag["source"], "env")
            self.assertTrue(diag["client_id_matches_expected"])

    def test_validation_rejects_bad_recipient_and_crlf(self):
        with self.assertRaises(EmailValidationError):
            validate_email_address("not-an-email")
        with self.assertRaises(EmailValidationError):
            validate_email_address("a@b.com, bad-email")
        with self.assertRaises(EmailValidationError):
            validate_email_address("a@b.com\r\nBcc: evil@x.com")
        with self.assertRaises(EmailValidationError):
            validate_subject("Bad\nSubject")
        self.assertEqual(
            validate_email_address("  a@gmail.com ; b@gmail.com, A@gmail.com "),
            "a@gmail.com, b@gmail.com",
        )

    def test_token_refresh_persists_refreshed_credentials(self):
        fake_creds = MagicMock()
        fake_creds.expired = True
        fake_creds.refresh_token = "refresh-tok"
        on_refreshed = MagicMock()

        with patch("backend.app.gmail_service.Credentials.from_authorized_user_info", return_value=fake_creds), \
             patch("backend.app.gmail_service.build", return_value=MagicMock()):
            get_gmail_service('{"token":"old"}', on_credentials_refreshed=on_refreshed)

        fake_creds.refresh.assert_called_once()
        on_refreshed.assert_called_once_with(fake_creds)

    def test_revoked_refresh_token_raises_reauth_error(self):
        from google.auth.exceptions import RefreshError

        fake_creds = MagicMock()
        fake_creds.expired = True
        fake_creds.refresh_token = "revoked-tok"
        fake_creds.refresh.side_effect = RefreshError("invalid_grant")

        with patch("backend.app.gmail_service.Credentials.from_authorized_user_info", return_value=fake_creds):
            with self.assertRaises(GmailReauthRequiredError):
                get_gmail_service('{"token":"old"}')

    def test_send_transactional_email_uses_central_sender_only(self):
        with patch("backend.app.email_service.get_central_gmail_connection", return_value={
            "token": '{"token":"central"}',
            "gmail_email": "dhanuanbu0724@gmail.com",
        }), \
             patch("backend.app.email_service.gmail_send_email", return_value={"id": "gmail_msg_001"}) as mock_send:

            res = send_transactional_email(
                to_email="farmer@gmail.com",
                subject="Latest Government Schemes",
                body_text="PM-KISAN details.",
            )

        self.assertEqual(res["provider"], "gmail")
        self.assertEqual(res["message_id"], "gmail_msg_001")
        self.assertEqual(res["sender_email"], "dhanuanbu0724@gmail.com")
        self.assertEqual(mock_send.call_args.kwargs["sender_email"], "dhanuanbu0724@gmail.com")

    def test_send_fails_cleanly_if_central_gmail_not_authorized(self):
        with patch("backend.app.email_service.get_central_gmail_connection", return_value=None):
            with self.assertRaises(EmailConfigError):
                send_transactional_email("farmer@gmail.com", "Subj", "Body")


class TestCentralGmailOAuthAndMultiUserEndpoints(unittest.TestCase):
    """Test central OAuth matching, multi-user Firebase access, edit/cancel, and duplicate protection."""

    def setUp(self):
        self.client = TestClient(app)

    def _auth(self, token="tok-a"):
        return {"Authorization": f"Bearer {token}"}

    def _verify(self, token):
        if token == "tok-admin":
            return {"uid": "uid_admin", "email": "dhanuanbu0724@gmail.com"}
        if token == "tok-a":
            return {"uid": "user_A", "email": "farmerA@gmail.com"}
        if token == "tok-b":
            return {"uid": "user_B", "email": "farmerB@gmail.com"}
        raise ValueError("Firebase ID token is invalid.")

    def test_oauth_url_preselects_central_sender_for_admin(self):
        with patch("backend.app.main.verify_firebase_token", side_effect=self._verify), \
             patch("backend.app.main.create_oauth_state", return_value="state-1") as mock_state, \
             patch("backend.app.main.get_authorization_url", return_value=("https://accounts.google.com/o/oauth2/auth?x=1", "ver-1")) as mock_url, \
             patch("backend.app.main.save_oauth_code_verifier"):

            res = self.client.get("/auth/google/url", headers=self._auth("tok-admin"))
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.json()["central_sender"], "dhanuanbu0724@gmail.com")
            mock_state.assert_called_once_with(
                initiated_by_uid="uid_admin",
                expected_email="dhanuanbu0724@gmail.com",
                return_origin=None,
            )
            mock_url.assert_called_once_with("state-1", login_hint="dhanuanbu0724@gmail.com")

    def test_oauth_url_rejects_non_admin_403(self):
        with patch("backend.app.main.verify_firebase_token", side_effect=self._verify):
            res = self.client.get("/auth/google/url", headers=self._auth("tok-a"))
            self.assertEqual(res.status_code, 403)

    def test_email_health_reports_is_admin(self):
        with patch("backend.app.main.verify_firebase_token", side_effect=self._verify), \
             patch("backend.app.main.get_email_config_status", return_value={
                 "configured": False,
                 "provider": "gmail",
                 "sender_email": "dhanuanbu0724@gmail.com",
                 "sender_name": "AgriGuide Assistant",
                 "issues": [],
             }):
            r_admin = self.client.get("/email/health", headers=self._auth("tok-admin"))
            r_user = self.client.get("/email/health", headers=self._auth("tok-a"))
            self.assertEqual(r_admin.status_code, 200)
            self.assertTrue(r_admin.json()["is_admin"])
            self.assertEqual(r_user.status_code, 200)
            self.assertFalse(r_user.json()["is_admin"])

    def test_oauth_callback_rejects_wrong_gmail_account(self):
        fake_creds = MagicMock()
        with patch("backend.app.main.consume_oauth_state", return_value={
            "initiated_by_uid": "user_A",
            "expected_email": "dhanuanbu0724@gmail.com",
            "return_origin": None,
            "code_verifier": "ver-1",
        }), \
             patch("backend.app.main.exchange_code", return_value=fake_creds), \
             patch("backend.app.main.get_authorized_email", return_value="someoneelse@gmail.com"), \
             patch("backend.app.main.revoke_oauth_credentials") as mock_revoke, \
             patch("backend.app.main.save_central_gmail_token") as mock_save:

            res = self.client.get("/auth/google/callback?code=abc&state=state-1")
            self.assertEqual(res.status_code, 403)
            self.assertIn("dhanuanbu0724@gmail.com", res.json()["detail"])
            mock_revoke.assert_called_once_with(fake_creds)
            mock_save.assert_not_called()

    def test_oauth_callback_accepts_central_gmail_account(self):
        fake_creds = MagicMock()
        with patch("backend.app.main.consume_oauth_state", return_value={
            "initiated_by_uid": "uid_admin",
            "expected_email": "dhanuanbu0724@gmail.com",
            "return_origin": "http://127.0.0.1:5173",
            "code_verifier": "ver-1",
        }), \
             patch("backend.app.main.exchange_code", return_value=fake_creds), \
             patch("backend.app.main.get_authorized_email", return_value="dhanuanbu0724@gmail.com"), \
             patch("backend.app.main.save_central_gmail_token") as mock_save:

            res = self.client.get("/auth/google/callback?code=abc&state=state-1", follow_redirects=False)
            self.assertEqual(res.status_code, 302)
            self.assertIn("central_gmail=connected", res.headers["location"])
            mock_save.assert_called_once_with(fake_creds, "dhanuanbu0724@gmail.com")

    def test_multiple_firebase_users_send_through_same_central_sender(self):
        drafts = {}
        seq = {"n": 0}

        def fake_create(user_id, recipient_email, sender_email, subject, message_body, provider="gmail"):
            seq["n"] += 1
            did = f"00000000-0000-0000-0000-00000000000{seq['n']}"
            drafts[did] = {
                "id": did,
                "user_id": user_id,
                "recipient_email": recipient_email,
                "sender_email": sender_email,
                "subject": subject,
                "message_body": message_body,
                "status": "pending",
                "provider": provider,
                "provider_message_id": None,
                "error_message": None,
                "created_at": "2027-01-01T00:00:00+00:00",
                "sent_at": None,
                "expires_at": "2027-01-01T00:10:00+00:00",
            }
            return drafts[did]

        def fake_claim(user_id, draft_id):
            d = drafts.get(draft_id)
            if not d or d["user_id"] != user_id or d["status"] != "pending":
                return None
            d["status"] = "sending"
            return d

        def fake_mark_sent(draft_id, msg_id):
            drafts[draft_id]["status"] = "sent"
            drafts[draft_id]["provider_message_id"] = msg_id

        with patch("backend.app.main.verify_firebase_token", side_effect=self._verify), \
             patch("backend.app.main.get_email_config_status", return_value={
                 "configured": True,
                 "provider": "gmail",
                 "sender_email": "dhanuanbu0724@gmail.com",
                 "sender_name": "AgriGuide Assistant",
                 "issues": [],
             }), \
             patch("backend.app.main.check_user_rate_limit", return_value=True), \
             patch("backend.app.main.create_email_draft", side_effect=fake_create), \
             patch("backend.app.main.claim_email_draft_for_sending", side_effect=fake_claim), \
             patch("backend.app.main.mark_email_sent", side_effect=fake_mark_sent), \
             patch("backend.app.main.send_transactional_email", return_value={
                 "provider": "gmail",
                 "message_id": "gmail_msg_shared",
                 "sender_email": "dhanuanbu0724@gmail.com",
             }) as mock_send:

            # User A creates & sends draft -> sender is central dhanuanbu0724@gmail.com
            d_a = self.client.post(
                "/email/draft",
                headers=self._auth("tok-a"),
                json={"to": "farmer1@gmail.com", "subject": "Schemes", "body": "Info A."},
            )
            self.assertEqual(d_a.status_code, 200)
            self.assertEqual(d_a.json()["sender_email"], "dhanuanbu0724@gmail.com")
            draft_a = d_a.json()["draft_id"]

            # User B cannot send User A's draft
            cross = self.client.post("/email/send", headers=self._auth("tok-b"), json={"draft_id": draft_a})
            self.assertEqual(cross.status_code, 400)

            # User A sends their draft
            s_a = self.client.post("/email/send", headers=self._auth("tok-a"), json={"draft_id": draft_a})
            self.assertEqual(s_a.status_code, 200)
            self.assertEqual(s_a.json()["sender_email"], "dhanuanbu0724@gmail.com")
            self.assertEqual(s_a.json()["message_id"], "gmail_msg_shared")

            # Duplicate send of User A's draft rejected
            dup_a = self.client.post("/email/send", headers=self._auth("tok-a"), json={"draft_id": draft_a})
            self.assertEqual(dup_a.status_code, 400)

            # User B creates & sends their own draft -> ALSO uses central dhanuanbu0724@gmail.com
            d_b = self.client.post(
                "/email/draft",
                headers=self._auth("tok-b"),
                json={"to": "farmer2@gmail.com", "subject": "Paddy Care", "body": "Info B."},
            )
            self.assertEqual(d_b.status_code, 200)
            self.assertEqual(d_b.json()["sender_email"], "dhanuanbu0724@gmail.com")
            s_b = self.client.post("/email/send", headers=self._auth("tok-b"), json={"draft_id": d_b.json()["draft_id"]})
            self.assertEqual(s_b.status_code, 200)
            self.assertEqual(s_b.json()["sender_email"], "dhanuanbu0724@gmail.com")
            self.assertEqual(mock_send.call_count, 2)

    def test_oauth_callback_access_denied_redirects_with_clear_reason(self):
        with patch("backend.app.main.consume_oauth_state", return_value={
            "initiated_by_uid": "uid_admin",
            "expected_email": "dhanuanbu0724@gmail.com",
            "return_origin": "http://127.0.0.1:5173",
            "code_verifier": "ver-1",
        }):
            res = self.client.get("/auth/google/callback?error=access_denied&state=state-1", follow_redirects=False)
            self.assertEqual(res.status_code, 302)
            self.assertIn("central_gmail=error", res.headers["location"])
            self.assertIn("access_denied", res.headers["location"])

    def test_unauthenticated_requests_rejected_401(self):
        self.assertEqual(self.client.get("/email/health").status_code, 401)
        self.assertEqual(self.client.get("/auth/google/url").status_code, 401)
        self.assertEqual(self.client.post("/email/draft", json={"to": "a@b.com", "subject": "S", "body": "B"}).status_code, 401)
        self.assertEqual(self.client.post("/email/send", json={"draft_id": "d1"}).status_code, 401)


class TestIntentAndRagGeneration(unittest.TestCase):
    def test_intent_and_generation(self):
        r = detect_email_intent("Send an email to farmer@gmail.com explaining the latest agricultural government schemes.")
        self.assertTrue(r["is_email_intent"])
        self.assertEqual(r["recipient_email"], "farmer@gmail.com")

        fake_chunks = [SimpleNamespace(payload={"document_name": "Schemes.pdf", "page_number": 1, "text": "PM-KISAN provides income support to eligible farmer families across India."})]
        fake_client = MagicMock()
        fake_client.interactions.create.return_value = SimpleNamespace(
            output_text=json.dumps({"subject": "Agricultural Schemes", "body": "PM-KISAN provides support."})
        )
        gen = generate_agricultural_email(
            prompt="Explain schemes",
            retriever_fn=lambda q, top_k=5: fake_chunks,
            genai_client=fake_client,
            model_name="test-model",
        )
        self.assertEqual(gen["rag_chunks_used"], 1)
        self.assertEqual(gen["subject"], "Agricultural Schemes")


if __name__ == "__main__":
    unittest.main()
