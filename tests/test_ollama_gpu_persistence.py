"""Tests for LLM model GPU persistence (keep_alive and purge)."""

import json
import pytest
from unittest.mock import Mock, patch, MagicMock

from src.infrastructure.external.ollama_service import OllamaService


class TestOllamaServiceKeepAlive:
    """Tests for keep_alive parameter in OllamaService."""

    def test_default_keep_alive_is_2h(self):
        """Default keep_alive should be '2h'."""
        service = OllamaService()
        assert service.keep_alive == "2h"

    def test_custom_keep_alive_in_constructor(self):
        """Custom keep_alive can be set via constructor."""
        service = OllamaService(keep_alive="1h")
        assert service.keep_alive == "1h"

    @patch('requests.post')
    def test_generate_includes_keep_alive_in_payload(self, mock_post):
        """generate() should include keep_alive in the API payload."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": "test output"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService(keep_alive="2h")
        result = service.generate("test prompt")

        assert result == "test output"
        call_args = mock_post.call_args
        payload = call_args[1]['json']
        assert 'keep_alive' in payload
        assert payload['keep_alive'] == "2h"

    @patch('requests.post')
    def test_generate_keep_alive_override_via_kwargs(self, mock_post):
        """keep_alive can be overridden per-call via kwargs."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": "test output"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService(keep_alive="2h")
        result = service.generate("test prompt", keep_alive="30m")

        call_args = mock_post.call_args
        payload = call_args[1]['json']
        assert payload['keep_alive'] == "30m"

    @patch('requests.post')
    def test_generate_keep_alive_none_omits_from_payload(self, mock_post):
        """If keep_alive is None, it should not be in the payload."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": "test output"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService(keep_alive=None)
        result = service.generate("test prompt")

        call_args = mock_post.call_args
        payload = call_args[1]['json']
        assert 'keep_alive' not in payload

    @patch('requests.post')
    def test_generate_sends_sampling_values_in_options(self, mock_post):
        """Sampling values must be inside options; Ollama ignores top-level keys."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": "test output"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService(num_ctx=2048)
        result = service.generate("test prompt", temperature=0.3, top_p=0.8,
                                  num_predict=256)

        assert result == "test output"
        payload = mock_post.call_args[1]['json']
        assert payload['options'] == {
            'temperature': 0.3, 'top_p': 0.8, 'num_predict': 256,
            'num_ctx': 2048,
        }
        for key in ('temperature', 'top_p', 'num_predict', 'num_ctx'):
            assert key not in payload

    @patch('requests.post')
    def test_generate_sets_model_loaded_flag(self, mock_post):
        """Successful generate() should set _model_loaded to True."""
        mock_response = Mock()
        mock_response.json.return_value = {"response": "test output"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService()
        assert service._model_loaded is False
        service.generate("test prompt")
        assert service._model_loaded is True


class TestOllamaServicePurge:
    """Tests for OllamaService.purge() method."""

    def test_purge_skips_if_not_started(self):
        """purge() should return True if server not started."""
        service = OllamaService()
        service._started = False
        service._model_loaded = False
        assert service.purge() is True

    def test_purge_skips_if_model_not_loaded(self):
        """purge() should return True if model not loaded."""
        service = OllamaService()
        service._started = True
        service._model_loaded = False
        assert service.purge() is True

    @patch('requests.post')
    def test_purge_sends_keep_alive_zero(self, mock_post):
        """purge() should send keep_alive='0' to unload model."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService()
        service._started = True
        service._model_loaded = True
        result = service.purge()

        assert result is True
        call_args = mock_post.call_args
        payload = call_args[1]['json']
        assert payload['keep_alive'] == "0"
        assert payload['prompt'] == ""
        assert payload['model'] == service.model

    @patch('requests.post')
    def test_purge_clears_model_loaded_flag(self, mock_post):
        """Successful purge() should set _model_loaded to False."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService()
        service._started = True
        service._model_loaded = True
        service.purge()
        assert service._model_loaded is False

    @patch('requests.post')
    def test_purge_handles_error_gracefully(self, mock_post):
        """purge() should return False on error, not raise."""
        mock_post.side_effect = Exception("Connection refused")

        service = OllamaService()
        service._started = True
        service._model_loaded = True
        result = service.purge()

        assert result is False
        # Should not raise

    @patch('requests.post')
    def test_purge_handles_non_200_response(self, mock_post):
        """purge() should return False on non-200 response."""
        mock_response = Mock()
        mock_response.status_code = 500
        mock_post.return_value = mock_response

        service = OllamaService()
        service._started = True
        service._model_loaded = True
        result = service.purge()

        assert result is False


class TestOllamaServiceStopWithPurge:
    """Tests that stop() calls purge() before terminating."""

    @patch('requests.post')
    def test_stop_calls_purge_before_terminate(self, mock_post):
        """stop() should call purge() to free GPU before killing server."""
        mock_response = Mock()
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        service = OllamaService()
        service._started = True
        service._model_loaded = True

        # Mock the process so we don't need a real subprocess
        mock_process = MagicMock()
        service._process = mock_process

        service.stop()

        # Verify purge was called (POST to /api/generate with keep_alive=0)
        purge_calls = [
            call for call in mock_post.call_args_list
            if call[1]['json'].get('keep_alive') == "0"
        ]
        assert len(purge_calls) == 1
        # Verify process was terminated
        mock_process.terminate.assert_called_once()


class TestEmbeddedOllamaKeepAlive:
    """Tests for EmbeddedOllama keep_alive (in darkdelve.py)."""

    def test_default_keep_alive_is_2h(self):
        """Default keep_alive should be '2h'."""
        import darkdelve

        ollama = darkdelve.EmbeddedOllama()
        assert ollama.keep_alive == "2h"

    def test_config_keep_alive_read_from_yaml(self):
        """Game config should read keep_alive from llm section."""
        # This validates the config structure
        import yaml
        from pathlib import Path
        config_path = Path("config/game.yaml")
        with open(config_path) as f:
            config = yaml.safe_load(f)
        assert 'keep_alive' in config['llm']
        assert config['llm']['keep_alive'] == "2h"

    @patch('requests.post')
    def test_embedded_generate_sends_sampling_values_in_options(self, mock_post):
        """EmbeddedOllama must use the same options shape as OllamaService."""
        from src.infrastructure.external.embedded_ollama import EmbeddedOllama

        mock_response = Mock()
        mock_response.json.return_value = {"response": "hi"}
        mock_response.status_code = 200
        mock_post.return_value = mock_response

        ollama = EmbeddedOllama(num_ctx=1024)
        out = ollama.generate("test prompt", temperature=0.2, num_predict=64)

        assert out == "hi"
        payload = mock_post.call_args[1]['json']
        assert payload['options']['temperature'] == 0.2
        assert payload['options']['num_predict'] == 64
        assert payload['options']['num_ctx'] == 1024
        assert 'temperature' not in payload
        assert 'num_ctx' not in payload
