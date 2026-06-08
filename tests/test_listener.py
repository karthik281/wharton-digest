"""Unit tests for Telegram command listener."""

import os
import sys
from unittest.mock import MagicMock, call, patch

import pytest

os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_CHAT_ID", "123456789")

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import listener


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _mock_post(status=200, json_data=None):
    mock = MagicMock()
    mock.status_code = status
    mock.raise_for_status = MagicMock()
    mock.json.return_value = json_data or {}
    return mock


# ---------------------------------------------------------------------------
# is_authorised
# ---------------------------------------------------------------------------
class TestIsAuthorised:
    def test_matching_chat_id_is_authorised(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
        assert listener.is_authorised("999") is True

    def test_non_matching_chat_id_is_not_authorised(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "999")
        assert listener.is_authorised("888") is False

    def test_int_chat_id_matches_string_env(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        assert listener.is_authorised(123) is True


# ---------------------------------------------------------------------------
# validate_config
# ---------------------------------------------------------------------------
class TestValidateConfig:
    def test_all_present_passes(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "123")
        listener.validate_config()  # should not raise

    def test_missing_bot_token_raises(self, monkeypatch):
        monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
        with pytest.raises(EnvironmentError, match="TELEGRAM_BOT_TOKEN"):
            listener.validate_config()

    def test_missing_chat_id_raises(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "token")
        monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
        with pytest.raises(EnvironmentError, match="TELEGRAM_CHAT_ID"):
            listener.validate_config()


# ---------------------------------------------------------------------------
# send_message
# ---------------------------------------------------------------------------
class TestSendMessage:
    def test_posts_to_correct_url(self):
        with patch("requests.post", return_value=_mock_post()) as mock_post:
            listener.send_message("Hello")

        url = mock_post.call_args[0][0]
        assert "sendMessage" in url
        assert os.environ["TELEGRAM_BOT_TOKEN"] in url

    def test_sends_correct_payload(self):
        with patch("requests.post", return_value=_mock_post()) as mock_post:
            listener.send_message("Test <b>bold</b>")

        payload = mock_post.call_args[1]["json"]
        assert payload["text"] == "Test <b>bold</b>"
        assert payload["parse_mode"] == "HTML"
        assert str(payload["chat_id"]) == os.environ["TELEGRAM_CHAT_ID"]

    def test_raises_on_http_error(self):
        import requests as req
        mock = _mock_post()
        mock.raise_for_status.side_effect = req.exceptions.HTTPError("400")
        with patch("requests.post", return_value=mock):
            with pytest.raises(req.exceptions.HTTPError):
                listener.send_message("fail")


# ---------------------------------------------------------------------------
# get_updates
# ---------------------------------------------------------------------------
class TestGetUpdates:
    def test_returns_result_list(self):
        updates = [{"update_id": 1, "message": {}}]
        mock = _mock_post(json_data={"result": updates})
        with patch("requests.post", return_value=mock):
            result = listener.get_updates(offset=0)
        assert result == updates

    def test_passes_offset(self):
        mock = _mock_post(json_data={"result": []})
        with patch("requests.post", return_value=mock) as mock_post:
            listener.get_updates(offset=42)

        payload = mock_post.call_args[1]["json"]
        assert payload["offset"] == 42

    def test_returns_empty_list_on_no_result_key(self):
        mock = _mock_post(json_data={})
        with patch("requests.post", return_value=mock):
            result = listener.get_updates(offset=0)
        assert result == []


# ---------------------------------------------------------------------------
# handle_command
# ---------------------------------------------------------------------------
class TestHandleCommand:
    def test_digest_sends_waiting_message_then_runs_agent(self):
        with patch.object(listener, "send_message") as mock_send:
            with patch.dict("sys.modules", {"agent": MagicMock()}):
                listener.handle_command("/digest")

        first_call = mock_send.call_args_list[0][0][0]
        assert "⏳" in first_call

    def test_digest_agent_success_does_not_send_error(self):
        mock_agent = MagicMock()
        mock_agent.main = MagicMock()

        with patch.object(listener, "send_message") as mock_send:
            with patch.dict("sys.modules", {"agent": mock_agent}):
                listener.handle_command("/digest")

        messages = [c[0][0] for c in mock_send.call_args_list]
        assert not any("❌" in m for m in messages)

    def test_digest_agent_failure_sends_error_message(self):
        mock_agent = MagicMock()
        mock_agent.main.side_effect = SystemExit(1)

        with patch.object(listener, "send_message") as mock_send:
            with patch.dict("sys.modules", {"agent": mock_agent}):
                listener.handle_command("/digest")

        messages = [c[0][0] for c in mock_send.call_args_list]
        assert any("❌" in m for m in messages)

    def test_digest_agent_exception_sends_error_message(self):
        mock_agent = MagicMock()
        mock_agent.main.side_effect = RuntimeError("boom")

        with patch.object(listener, "send_message") as mock_send:
            with patch.dict("sys.modules", {"agent": mock_agent}):
                listener.handle_command("/digest")

        messages = [c[0][0] for c in mock_send.call_args_list]
        assert any("❌" in m for m in messages)

    def test_status_sends_confirmation(self):
        with patch.object(listener, "send_message") as mock_send:
            listener.handle_command("/status")

        text = mock_send.call_args[0][0]
        assert "✅" in text

    def test_help_contains_all_commands(self):
        with patch.object(listener, "send_message") as mock_send:
            listener.handle_command("/help")

        text = mock_send.call_args[0][0]
        assert "/digest" in text
        assert "/status" in text
        assert "/help" in text

    def test_unknown_command_sends_unknown_message(self):
        with patch.object(listener, "send_message") as mock_send:
            listener.handle_command("/unknown")

        text = mock_send.call_args[0][0]
        assert "Unknown" in text

    def test_command_is_case_insensitive(self):
        with patch.object(listener, "send_message") as mock_send:
            listener.handle_command("/STATUS")

        text = mock_send.call_args[0][0]
        assert "✅" in text

    def test_command_with_trailing_args_still_matches(self):
        with patch.object(listener, "send_message") as mock_send:
            listener.handle_command("/status extra args")

        text = mock_send.call_args[0][0]
        assert "✅" in text

    def test_digest_success_exit_code_zero_no_error(self):
        mock_agent = MagicMock()
        mock_agent.main.side_effect = SystemExit(0)

        with patch.object(listener, "send_message") as mock_send:
            with patch.dict("sys.modules", {"agent": mock_agent}):
                listener.handle_command("/digest")

        messages = [c[0][0] for c in mock_send.call_args_list]
        assert not any("❌" in m for m in messages)
