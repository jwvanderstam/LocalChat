
"""
API Routes Integration Tests
=============================

Tests for API routes (src/routes/api_routes.py)

Target: Increase coverage from 54% to 75% (+2% overall)

Author: LocalChat Team
Created: January 2025
"""

import json
from unittest.mock import Mock

import pytest

from src import config
from src.exceptions import EmbeddingGenerationError


@pytest.fixture
def active_model(monkeypatch):
    """A chosen model. Without it these answers depended on which test ran before."""
    monkeypatch.setitem(config.app_state.state, 'active_model', 'llama3.2')


class TestStatusEndpoint:
    """Test /status endpoint."""

    def test_status_reports_what_the_chat_page_reads(self, client, active_model):
        response = client.get('/api/status')

        assert response.status_code == 200
        data = response.json()
        assert (data['active_model'], data['document_count'], data['reembedding']) == ('llama3.2', 0, None)
        assert data['ready'] == (data['ollama'] and data['database'])


class TestChatEndpoint:
    """Test /chat endpoint."""

    def test_chat_requires_post(self, client):
        """Test chat endpoint requires POST method."""
        response = client.get('/api/chat')

        assert response.status_code == 405

    def test_chat_requires_json_body(self, client):
        """Test chat requires JSON body."""
        response = client.post('/api/chat', data='not json')

        assert response.status_code == 400

    def test_chat_requires_message(self, client):
        """Test chat requires message field."""
        response = client.post('/api/chat', json={})

        assert response.status_code == 400

    def test_chat_rejects_empty_message(self, client):
        """Test chat rejects empty message."""
        response = client.post('/api/chat', json={'message': ''})

        assert response.status_code == 400

    def test_chat_rejects_too_long_message(self, client):
        """Test chat rejects messages over 5000 chars."""
        long_message = 'x' * 6000
        response = client.post('/api/chat', json={'message': long_message})

        assert response.status_code == 400

    def test_chat_streams_the_answer_and_sends_the_history(self, client, active_model, mock_ollama):
        response = client.post('/api/chat', json={
            'message': 'Continue conversation',
            'use_rag': False,
            'history': [
                {'role': 'user', 'content': 'Previous message'},
                {'role': 'assistant', 'content': 'Previous response'},
            ],
        })

        assert response.status_code == 200
        assert response.headers['content-type'].startswith('text/event-stream')
        events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith('data: ')]
        assert ''.join(e.get('content', '') for e in events) == 'Test response'
        [(model, messages)] = mock_ollama
        assert model == 'llama3.2'
        assert [m['content'] for m in messages if m['role'] != 'system'] == [
            'Previous message', 'Previous response', 'Continue conversation',
        ]


class TestChatErrorHandling:
    """Test chat endpoint error handling."""

    def test_chat_handles_no_active_model(self, client, monkeypatch):
        """Test chat handles missing active model."""
        monkeypatch.setitem(config.app_state.state, 'active_model', None)

        response = client.post('/api/chat', json={
            'message': 'Test'
        })

        assert response.status_code == 400

    def test_chat_handles_rag_retrieval_error(self, client, monkeypatch):
        """A question whose documents could not be searched is a 503, not an answer."""
        monkeypatch.setitem(config.app_state.state, 'active_model', 'llama3.2')
        monkeypatch.setattr(
            client.app.state.doc_processor, 'retrieve_context',
            Mock(side_effect=EmbeddingGenerationError('No embedding model available')),
        )

        response = client.post('/api/chat', json={
            'message': 'Test question',
            'use_rag': True
        })

        assert response.status_code == 503


# Fixtures
@pytest.fixture
def mock_ollama(app, monkeypatch):
    """An Ollama that answers in two pieces and records what it was asked."""
    asked = []

    async def answer(model, messages, *args, **kwargs):
        asked.append((model, messages))
        for piece in ('Test ', 'response'):
            yield piece

    monkeypatch.setattr(config, 'TOOL_CALLING_ENABLED', False)
    monkeypatch.setattr(app.state.ollama_client, 'generate_chat_response', answer)
    return asked
