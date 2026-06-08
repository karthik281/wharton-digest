"""Unit tests for Wharton Email Digest Agent."""

import base64
import os
import sys
from unittest.mock import MagicMock, patch

import pytest

# Inject required env vars before importing agent so module-level code doesn't fail
os.environ.setdefault("ANTHROPIC_API_KEY", "test-anthropic-key")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-telegram-token")
os.environ.setdefault("TELEGRAM_CHAT_ID", "123456789")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import agent


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _b64(text: str) -> str:
    return base64.urlsafe_b64encode(text.encode()).decode()


def _make_gmail_service(messages=None, full_message=None):
    svc = MagicMock()
    svc.users().messages().list().execute.return_value = {
        "messages": messages or []
    }
    if full_message:
        svc.users().messages().get().execute.return_value = full_message
    return svc


def _make_full_message(subject="Subject", sender="from@test.com", body="Body text"):
    return {
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "Subject", "value": subject},
                {"name": "From", "value": sender},
                {"name": "Date", "value": "Fri, 06 Jun 2026 10:00:00 +0000"},
            ],
            "body": {"data": _b64(body)},
            "parts": [],
        }
    }


# ---------------------------------------------------------------------------
# extract_body
# ---------------------------------------------------------------------------
class TestExtractBody:
    def test_simple_text_plain(self):
        payload = {"mimeType": "text/plain", "body": {"data": _b64("Hello world")}}
        assert agent.extract_body(payload) == "Hello world"

    def test_multipart_returns_plain_part(self):
        payload = {
            "mimeType": "multipart/alternative",
            "parts": [
                {"mimeType": "text/plain", "body": {"data": _b64("Plain")}},
                {"mimeType": "text/html", "body": {"data": _b64("<p>HTML</p>")}},
            ],
        }
        assert agent.extract_body(payload) == "Plain"

    def test_nested_multipart(self):
        payload = {
            "mimeType": "multipart/mixed",
            "parts": [
                {
                    "mimeType": "multipart/alternative",
                    "parts": [
                        {"mimeType": "text/plain", "body": {"data": _b64("Nested")}},
                    ],
                }
            ],
        }
        assert agent.extract_body(payload) == "Nested"

    def test_empty_payload_returns_empty_string(self):
        assert agent.extract_body({}) == ""

    def test_missing_data_field_returns_empty_string(self):
        assert agent.extract_body({"mimeType": "text/plain", "body": {}}) == ""

    def test_fallback_to_body_data_on_non_text_plain(self):
        payload = {"mimeType": "text/html", "body": {"data": _b64("fallback")}}
        assert agent.extract_body(payload) == "fallback"

    def test_unicode_body(self):
        payload = {"mimeType": "text/plain", "body": {"data": _b64("Héllo wörld 🎓")}}
        assert "Héllo" in agent.extract_body(payload)


# ---------------------------------------------------------------------------
# validate_config
# ---------------------------------------------------------------------------
class TestValidateConfig:
    def test_all_present_passes(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        with patch("os.path.exists", return_value=True):
            agent.validate_config()  # should not raise

    def test_missing_anthropic_key_raises(self, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        with patch("os.path.exists", return_value=True):
            with pytest.raises(EnvironmentError, match="ANTHROPIC_API_KEY"):
                agent.validate_config()

    def test_missing_telegram_token_raises(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        with patch("os.path.exists", return_value=True):
            with pytest.raises(EnvironmentError, match="TELEGRAM_BOT_TOKEN"):
                agent.validate_config()

    def test_missing_credentials_file_raises(self, monkeypatch):
        monkeypatch.setenv("ANTHROPIC_API_KEY", "key")
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        with patch("os.path.exists", return_value=False):
            with pytest.raises(FileNotFoundError):
                agent.validate_config()


# ---------------------------------------------------------------------------
# fetch_recent_emails
# ---------------------------------------------------------------------------
class TestFetchRecentEmails:
    def test_returns_empty_list_when_no_messages(self):
        svc = _make_gmail_service(messages=[])
        assert agent.fetch_recent_emails(svc) == []

    def test_returns_parsed_email(self):
        svc = _make_gmail_service(
            messages=[{"id": "abc"}],
            full_message=_make_full_message("Test Sub", "a@b.com", "Body"),
        )
        result = agent.fetch_recent_emails(svc)
        assert len(result) == 1
        assert result[0]["subject"] == "Test Sub"
        assert result[0]["from"] == "a@b.com"
        assert result[0]["body"] == "Body"

    def test_body_truncated_to_1500_chars(self):
        svc = _make_gmail_service(
            messages=[{"id": "x"}],
            full_message=_make_full_message(body="z" * 3000),
        )
        result = agent.fetch_recent_emails(svc)
        assert len(result[0]["body"]) == 1500

    def test_missing_subject_defaults(self):
        full = {
            "payload": {
                "mimeType": "text/plain",
                "headers": [],
                "body": {"data": _b64("hi")},
                "parts": [],
            }
        }
        svc = _make_gmail_service(messages=[{"id": "y"}], full_message=full)
        result = agent.fetch_recent_emails(svc)
        assert result[0]["subject"] == "No Subject"
        assert result[0]["from"] == "Unknown"

    def test_skips_message_on_http_error(self):
        from googleapiclient.errors import HttpError
        from unittest.mock import call

        svc = MagicMock()
        svc.users().messages().list().execute.return_value = {
            "messages": [{"id": "bad"}, {"id": "good"}]
        }

        full_good = _make_full_message("Good", "good@test.com", "OK")
        http_resp = MagicMock(status=404, reason="Not Found")

        get_mock = svc.users().messages().get.return_value.execute
        get_mock.side_effect = [
            HttpError(resp=http_resp, content=b"Not found"),
            full_good,
        ]

        result = agent.fetch_recent_emails(svc)
        assert len(result) == 1
        assert result[0]["subject"] == "Good"


# ---------------------------------------------------------------------------
# summarize_emails
# ---------------------------------------------------------------------------
class TestSummarizeEmails:
    def test_empty_list_returns_no_emails_message(self):
        result = agent.summarize_emails([])
        assert result == "No emails in the last 24 hours."

    def test_calls_anthropic_and_returns_text(self):
        emails = [{"subject": "Hi", "from": "a@b.com", "date": "today", "body": "content"}]
        mock_resp = MagicMock()
        mock_resp.content = [MagicMock(text="<b>Summary</b>")]

        with patch("anthropic.Anthropic") as mock_cls:
            mock_cls.return_value.messages.create.return_value = mock_resp
            result = agent.summarize_emails(emails)

        assert result == "<b>Summary</b>"
        mock_cls.return_value.messages.create.assert_called_once()

    def test_prompt_includes_all_emails(self):
        emails = [
            {"subject": f"Sub {i}", "from": f"{i}@test.com", "date": "today", "body": "body"}
            for i in range(3)
        ]
        mock_resp = MagicMock()
        mock_resp.content = [MagicMock(text="ok")]

        with patch("anthropic.Anthropic") as mock_cls:
            mock_cls.return_value.messages.create.return_value = mock_resp
            agent.summarize_emails(emails)

        call_kwargs = mock_cls.return_value.messages.create.call_args[1]
        user_content = call_kwargs["messages"][0]["content"]
        assert "3 emails" in user_content

    def test_uses_prompt_caching(self):
        emails = [{"subject": "S", "from": "f@t.com", "date": "d", "body": "b"}]
        mock_resp = MagicMock()
        mock_resp.content = [MagicMock(text="ok")]

        with patch("anthropic.Anthropic") as mock_cls:
            mock_cls.return_value.messages.create.return_value = mock_resp
            agent.summarize_emails(emails)

        call_kwargs = mock_cls.return_value.messages.create.call_args[1]
        system = call_kwargs["system"]
        assert any(
            block.get("cache_control", {}).get("type") == "ephemeral"
            for block in system
        )


# ---------------------------------------------------------------------------
# send_telegram
# ---------------------------------------------------------------------------
class TestSendTelegram:
    def _mock_post(self, status=200):
        mock = MagicMock()
        mock.status_code = status
        mock.raise_for_status = MagicMock()
        return mock

    def test_sends_correct_payload(self):
        with patch("requests.post", return_value=self._mock_post()) as mock_post:
            agent.send_telegram("Hello")

        payload = mock_post.call_args[1]["json"]
        assert payload["text"] == "Hello"
        assert payload["parse_mode"] == "HTML"
        assert payload["chat_id"] == os.environ["TELEGRAM_CHAT_ID"]

    def test_truncates_message_over_4096_chars(self):
        with patch("requests.post", return_value=self._mock_post()) as mock_post:
            agent.send_telegram("x" * 5000)

        payload = mock_post.call_args[1]["json"]
        assert len(payload["text"]) == 4096
        assert payload["text"].endswith("...")

    def test_message_exactly_4096_not_truncated(self):
        text = "y" * 4096
        with patch("requests.post", return_value=self._mock_post()) as mock_post:
            agent.send_telegram(text)

        payload = mock_post.call_args[1]["json"]
        assert len(payload["text"]) == 4096
        assert not payload["text"].endswith("...")

    def test_raises_on_http_error(self):
        import requests as req
        mock = self._mock_post()
        mock.raise_for_status.side_effect = req.exceptions.HTTPError("400")
        with patch("requests.post", return_value=mock):
            with pytest.raises(req.exceptions.HTTPError):
                agent.send_telegram("test")

    def test_uses_bot_token_from_env(self):
        with patch("requests.post", return_value=self._mock_post()) as mock_post:
            agent.send_telegram("msg")

        url = mock_post.call_args[0][0]
        assert os.environ["TELEGRAM_BOT_TOKEN"] in url


# ---------------------------------------------------------------------------
# with_retry
# ---------------------------------------------------------------------------
class TestWithRetry:
    def test_succeeds_on_first_attempt(self):
        call_count = 0

        @agent.with_retry(max_attempts=3)
        def fn():
            nonlocal call_count
            call_count += 1
            return "ok"

        assert fn() == "ok"
        assert call_count == 1

    def test_retries_on_failure_then_succeeds(self):
        call_count = 0

        @agent.with_retry(max_attempts=3, delay=0)
        def fn():
            nonlocal call_count
            call_count += 1
            if call_count < 3:
                raise ValueError("transient")
            return "ok"

        assert fn() == "ok"
        assert call_count == 3

    def test_raises_after_max_attempts(self):
        @agent.with_retry(max_attempts=3, delay=0)
        def fn():
            raise ValueError("always fails")

        with pytest.raises(ValueError, match="always fails"):
            fn()
