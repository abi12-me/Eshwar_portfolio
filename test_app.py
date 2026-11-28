import os
import json
import tempfile
import unittest
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch

from fastapi import HTTPException

os.environ.setdefault("ADMIN_USERNAME", "test-admin")
os.environ.setdefault("ADMIN_PASSWORD", "test-password")
os.environ.setdefault("SESSION_SECRET", "test-session-secret-with-at-least-32-characters")
os.environ.setdefault("COOKIE_SECURE", "false")

from fastapi.testclient import TestClient

import app as portfolio_app


class ResumeWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_storage = portfolio_app.STORAGE_DIR
        self.original_versions = portfolio_app.VERSIONS_DIR
        self.original_manifest = portfolio_app.MANIFEST_PATH
        self.original_api_key = portfolio_app.OPENROUTER_API_KEY
        portfolio_app.STORAGE_DIR = Path(self.temp_dir.name)
        portfolio_app.VERSIONS_DIR = Path(self.temp_dir.name) / "versions"
        portfolio_app.MANIFEST_PATH = Path(self.temp_dir.name) / "manifest.json"
        portfolio_app.OPENROUTER_API_KEY = "test-api-key"
        portfolio_app.pending_drafts.clear()
        portfolio_app.request_history.clear()
        self.client = TestClient(portfolio_app.app)
        self.origin = {"Origin": "http://testserver"}
        response = self.client.post(
            "/api/admin/login",
            json={"username": "test-admin", "password": "test-password"},
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 200)

    def tearDown(self):
        portfolio_app.STORAGE_DIR = self.original_storage
        portfolio_app.VERSIONS_DIR = self.original_versions
        portfolio_app.MANIFEST_PATH = self.original_manifest
        portfolio_app.OPENROUTER_API_KEY = self.original_api_key
        portfolio_app.pending_drafts.clear()
        portfolio_app.request_history.clear()
        self.temp_dir.cleanup()

    @patch.object(
        portfolio_app,
        "request_ai_update",
        return_value={
            "content": "Kali Eswaran G\nPROFESSIONAL SUMMARY\nExperienced engineer.",
            "notes": "",
            "needs_clarification": False,
        },
    )
    def test_generate_cancel_and_confirm_publish(self, _mock_ai):
        old_bytes = portfolio_app.ORIGINAL_RESUME.read_bytes()

        generated = self.client.post(
            "/api/resume/generate",
            json={"prompt": "Improve my professional summary"},
            headers=self.origin,
        )
        self.assertEqual(generated.status_code, 200)
        draft_id = generated.json()["draft_id"]
        self.assertEqual(self.client.get("/resume.pdf").content, old_bytes)

        cancelled = self.client.delete(
            "/api/resume/drafts/" + draft_id, headers=self.origin
        )
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(self.client.get("/resume.pdf").content, old_bytes)
        self.assertEqual(
            self.client.post(
                "/api/resume/publish/" + draft_id, headers=self.origin
            ).status_code,
            404,
        )

        regenerated = self.client.post(
            "/api/resume/generate",
            json={"prompt": "Improve my professional summary"},
            headers=self.origin,
        )
        self.assertEqual(regenerated.status_code, 200)
        published = self.client.post(
            "/api/resume/publish/" + regenerated.json()["draft_id"],
            headers=self.origin,
        )
        self.assertEqual(published.status_code, 200)
        self.assertTrue(published.json()["published"])
        self.assertNotEqual(self.client.get("/resume.pdf").content, old_bytes)
        published_text = portfolio_app.extract_resume_text(
            portfolio_app.current_resume_path()
        )
        self.assertIn("Experienced engineer", published_text)
        self.assertEqual(
            _mock_ai.call_args_list[0].args[1],
            portfolio_app.extract_resume_text(portfolio_app.ORIGINAL_RESUME),
        )
        first_version_id = published.json()["version_id"]

        regenerated = self.client.post(
            "/api/resume/generate",
            json={"prompt": "Improve my professional summary"},
            headers=self.origin,
        )
        self.assertIn("Experienced engineer", _mock_ai.call_args_list[2].args[1])
        republished = self.client.post(
            "/api/resume/publish/" + regenerated.json()["draft_id"],
            headers=self.origin,
        )
        version_ids = [
            item["id"] for item in self.client.get("/api/resume/versions").json()["versions"]
        ]
        self.assertEqual(republished.status_code, 200)
        self.assertEqual(version_ids[0], republished.json()["version_id"])
        self.assertIn(first_version_id, version_ids)
        self.assertEqual(version_ids[-1], "original")

    def test_missing_ai_key_is_reported_without_replacing_resume(self):
        old_bytes = self.client.get("/resume.pdf").content
        with patch.object(portfolio_app, "OPENROUTER_API_KEY", ""):
            response = self.client.post(
                "/api/resume/generate",
                json={"prompt": "Update my professional summary"},
                headers=self.origin,
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("OPENROUTER_API_KEY", response.json()["detail"])
        self.assertEqual(self.client.get("/resume.pdf").content, old_bytes)

    @patch.object(portfolio_app, "request_ai_chat_reply", return_value="This is an AI reply.")
    def test_chat_endpoint_returns_reply_for_authenticated_admin(self, mock_chat):
        response = self.client.post(
            "/api/chat",
            json={
                "messages": [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi there."},
                    {"role": "user", "content": "Can you help me?"},
                ]
            },
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"reply": "This is an AI reply."})
        sent_messages = mock_chat.call_args.args[0]
        self.assertEqual([item.role for item in sent_messages], ["user", "assistant", "user"])
        self.assertEqual(sent_messages[-1].content, "Can you help me?")

    def test_chat_endpoint_requires_auth_and_rejects_bad_turn_order(self):
        payload = {"messages": [{"role": "user", "content": "Hello"}]}
        unauthenticated = TestClient(portfolio_app.app).post(
            "/api/chat", json=payload, headers=self.origin
        )
        self.assertEqual(unauthenticated.status_code, 401)

        invalid = self.client.post(
            "/api/chat",
            json={"messages": [{"role": "assistant", "content": "Not a user turn"}]},
            headers=self.origin,
        )
        self.assertEqual(invalid.status_code, 422)

    def test_chat_endpoint_requires_api_key(self):
        with patch.object(portfolio_app, "OPENROUTER_API_KEY", ""):
            response = self.client.post(
                "/api/chat",
                json={"messages": [{"role": "user", "content": "Hello"}]},
                headers=self.origin,
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("OPENROUTER_API_KEY", response.json()["detail"])

    def test_chat_reports_quota_errors_without_exposing_provider_body(self):
        body = portfolio_app.io.BytesIO(
            b'{"error":{"code":"insufficient_quota","message":"private provider detail"}}'
        )
        error = HTTPError("https://openrouter.ai", 402, "Payment Required", {}, body)
        with patch.object(portfolio_app.urllib.request, "urlopen", side_effect=error):
            with self.assertRaises(HTTPException) as raised:
                portfolio_app.request_ai_chat_reply(
                    [portfolio_app.ChatTurn(role="user", content="Hello")]
                )
        self.assertEqual(raised.exception.status_code, 502)
        self.assertIn("credits", raised.exception.detail)
        self.assertNotIn("private provider detail", raised.exception.detail)

    def test_openrouter_auth_rate_limit_and_free_model_errors_are_specific(self):
        cases = [
            (401, "invalid_api_key", "rejected the API key"),
            (429, "rate_limit", "rate limit reached"),
            (404, "model_not_found", "free model is currently unavailable"),
        ]
        for status, code, expected in cases:
            with self.subTest(status=status):
                body = portfolio_app.io.BytesIO(
                    json.dumps({"error": {"code": code}}).encode("utf-8")
                )
                error = HTTPError("https://openrouter.ai", status, "Error", {}, body)
                with patch.object(portfolio_app.urllib.request, "urlopen", side_effect=error):
                    with self.assertRaises(HTTPException) as raised:
                        portfolio_app.openrouter_chat_completion(
                            [{"role": "user", "content": "Hello"}], 0.5
                        )
                self.assertEqual(raised.exception.status_code, 502)
                self.assertIn(expected, raised.exception.detail)

    def test_chat_and_resume_requests_use_openrouter_free_model(self):
        class FakeResponse:
            def __init__(self, content):
                self.content = content

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return json.dumps(
                    {"choices": [{"message": {"content": self.content}}]}
                ).encode("utf-8")

        calls = []

        def fake_urlopen(request, timeout):
            payload = json.loads(request.data.decode("utf-8"))
            calls.append((request, payload, timeout))
            if len(calls) == 1:
                return FakeResponse("Chat response.")
            return FakeResponse(
                json.dumps(
                    {
                        "resume_text": "Kali Eswaran G\nPROFESSIONAL SUMMARY\nExperienced engineer.",
                        "needs_clarification": False,
                        "notes": "",
                    }
                )
            )

        with patch.object(portfolio_app.urllib.request, "urlopen", side_effect=fake_urlopen):
            chat_reply = portfolio_app.request_ai_chat_reply(
                [portfolio_app.ChatTurn(role="user", content="Hello")]
            )
            resume_draft = portfolio_app.request_ai_update(
                "Improve the summary", "Kali Eswaran G\nExperienced engineer."
            )

        self.assertEqual(chat_reply, "Chat response.")
        self.assertIn("PROFESSIONAL SUMMARY", resume_draft["content"])
        self.assertEqual(len(calls), 2)
        for request, payload, timeout in calls:
            self.assertEqual(request.full_url, "https://openrouter.ai/api/v1/chat/completions")
            self.assertEqual(request.get_header("Authorization"), "Bearer test-api-key")
            self.assertEqual(payload["model"], "openrouter/free")
            self.assertEqual(timeout, 60)

    @patch.object(
        portfolio_app,
        "request_ai_update",
        return_value={
            "content": "Kali Eswaran G\nPROFESSIONAL SUMMARY\nExperienced engineer.",
            "notes": "",
            "needs_clarification": False,
        },
    )
    def test_failed_manifest_switch_keeps_previous_resume(self, _mock_ai):
        old_bytes = self.client.get("/resume.pdf").content
        generated = self.client.post(
            "/api/resume/generate",
            json={"prompt": "Improve my professional summary"},
            headers=self.origin,
        )
        with patch.object(portfolio_app, "atomic_write_manifest", side_effect=OSError("disk full")):
            published = self.client.post(
                "/api/resume/publish/" + generated.json()["draft_id"],
                headers=self.origin,
            )
        self.assertEqual(published.status_code, 500)
        self.assertEqual(self.client.get("/resume.pdf").content, old_bytes)

    def test_admin_api_rejects_unauthenticated_and_cross_origin_requests(self):
        unauthenticated = TestClient(portfolio_app.app)
        response = unauthenticated.post(
            "/api/resume/generate",
            json={"prompt": "Update my professional summary"},
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 401)
        cross_origin = self.client.post(
            "/api/resume/generate",
            json={"prompt": "Update my professional summary"},
            headers={"Origin": "https://other.example"},
        )
        self.assertEqual(cross_origin.status_code, 403)

    def test_login_reports_missing_settings_without_logging_values(self):
        client = TestClient(portfolio_app.app)
        with (
            patch.object(portfolio_app, "ADMIN_USERNAME", ""),
            patch.object(portfolio_app, "ADMIN_PASSWORD", ""),
            patch.dict(os.environ, {"SESSION_SECRET": ""}),
            patch.object(
                portfolio_app,
                "DOTENV_PATH",
                Path(self.temp_dir.name) / ".env",
            ),
        ):
            response = client.post(
                "/api/admin/login",
                json={"username": "not-a-secret", "password": "also-not-a-secret"},
                headers=self.origin,
            )
        self.assertEqual(response.status_code, 503)
        detail = response.json()["detail"]
        self.assertIn("Create .env beside app.py", detail)
        self.assertIn("ADMIN_USERNAME, ADMIN_PASSWORD, SESSION_SECRET", detail)
        self.assertNotIn("not-a-secret", detail)
        self.assertNotIn("also-not-a-secret", detail)

    def test_invalid_login_is_rejected(self):
        client = TestClient(portfolio_app.app)
        response = client.post(
            "/api/admin/login",
            json={"username": "wrong-user", "password": "wrong-password"},
            headers=self.origin,
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()["detail"], "Incorrect username or password.")
        self.assertFalse(client.get("/api/admin/session").json()["authenticated"])

    def test_backend_serves_pages_and_resume_but_not_environment_files(self):
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/admin-login.html").status_code, 200)
        self.assertEqual(self.client.get("/admin-chat.html").status_code, 200)
        resume = self.client.get("/resume.pdf")
        self.assertEqual(resume.status_code, 200)
        self.assertEqual(resume.content, portfolio_app.ORIGINAL_RESUME.read_bytes())
        self.assertEqual(self.client.get("/.env").status_code, 404)
        self.assertEqual(self.client.get("/.env.example").status_code, 404)

    def test_admin_chat_page_requires_a_session(self):
        client = TestClient(portfolio_app.app)
        response = client.get("/admin-chat.html", follow_redirects=False)
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["location"], "/admin-login.html")


if __name__ == "__main__":
    unittest.main()
