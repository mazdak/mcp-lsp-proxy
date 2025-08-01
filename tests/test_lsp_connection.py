"""Tests for LSP connection management."""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from mcp_lsp_proxy.lsp_connection import LSPConnection, LSPConfig


class TestLSPConnection:
    """Test LSPConnection class."""

    @pytest.fixture
    def lsp_config(self):
        """Create a test LSP configuration."""
        return LSPConfig(
            name="Test LSP",
            command=["test-lsp", "--stdio"],
            languages=["test", "tst"],
            workspace_folders=["/test/workspace"],
        )

    @pytest.mark.asyncio
    async def test_start_connection(self, lsp_config):
        """Test starting an LSP connection."""
        connection = LSPConnection(lsp_config)

        # Mock subprocess
        mock_process = MagicMock()
        mock_process.stdin = AsyncMock()
        mock_process.stdout = AsyncMock()
        mock_process.stderr = AsyncMock()
        mock_process.returncode = None

        with patch("asyncio.create_subprocess_exec", return_value=mock_process):
            # Mock the entire initialize flow
            with patch.object(connection, "_initialize") as mock_init:
                # Make _initialize complete successfully
                async def init_success():
                    connection._capabilities = {
                        "textDocumentSync": 1,
                        "hoverProvider": True,
                        "definitionProvider": True,
                    }
                    connection._initialized = True

                mock_init.side_effect = init_success

                # Patch the reader loop to prevent infinite loop
                with patch.object(connection, "_read_loop"):
                    await connection.start()

        assert connection.process is not None
        assert connection._initialized is True
        assert connection._capabilities is not None
        assert "textDocumentSync" in connection._capabilities

    @pytest.mark.asyncio
    async def test_request_timeout(self, lsp_config):
        """Test request timeout handling."""
        connection = LSPConnection(lsp_config)
        connection._initialized = True
        connection._writer = AsyncMock()

        # Don't handle any responses
        with patch.object(connection.endpoint, "handle_message"):
            with pytest.raises(RuntimeError, match="timed out"):
                await connection.request("test/method", timeout=0.1)

    @pytest.mark.asyncio
    async def test_handle_diagnostics(self, lsp_config):
        """Test handling diagnostic notifications."""
        connection = LSPConnection(lsp_config)

        # Send diagnostic notification
        params = {
            "uri": "file:///test.py",
            "diagnostics": [
                {
                    "range": {
                        "start": {"line": 0, "character": 0},
                        "end": {"line": 0, "character": 10},
                    },
                    "severity": 1,
                    "message": "Test error",
                }
            ],
        }

        await connection._handle_diagnostics(params)

        # Check diagnostics stored
        diagnostics = connection.get_diagnostics("file:///test.py")
        assert "file:///test.py" in diagnostics
        assert len(diagnostics["file:///test.py"]) == 1
        assert diagnostics["file:///test.py"][0]["message"] == "Test error"

    @pytest.mark.asyncio
    async def test_shutdown(self, lsp_config):
        """Test shutting down connection."""
        connection = LSPConnection(lsp_config)
        connection._initialized = True
        connection._writer = AsyncMock()

        # Mock process
        connection.process = MagicMock()
        connection.process.returncode = None
        connection.process.terminate = MagicMock()
        connection.process.wait = AsyncMock()

        # Mock reader task
        connection._reader_task = asyncio.create_task(asyncio.sleep(10))

        # Setup endpoint to handle shutdown response
        with patch.object(connection.endpoint, "send_request") as mock_send:
            future = asyncio.get_event_loop().create_future()
            future.set_result({})
            mock_send.return_value = ({"id": 1, "method": "shutdown"}, future)

            await connection.shutdown()

        # Check process terminated
        connection.process.terminate.assert_called_once()
        assert connection._initialized is False

    def test_is_alive(self, lsp_config):
        """Test checking if connection is alive."""
        connection = LSPConnection(lsp_config)

        # Not started
        assert not connection.is_alive

        # Started but not initialized
        connection.process = MagicMock()
        connection.process.returncode = None
        assert not connection.is_alive

        # Initialized
        connection._initialized = True
        assert connection.is_alive

        # Process died
        connection.process.returncode = 1
        assert not connection.is_alive

    @pytest.mark.asyncio
    async def test_notify(self, lsp_config):
        """Test sending notifications."""
        connection = LSPConnection(lsp_config)
        connection._initialized = True
        connection._writer = AsyncMock()

        await connection.notify(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": "file:///test.py",
                    "languageId": "python",
                    "version": 1,
                    "text": "print('hello')",
                }
            },
        )

        # Check message was sent
        connection._writer.write.assert_called()
        written_data = connection._writer.write.call_args[0][0]

        # Verify it's a notification (no id)
        assert b'"method": "textDocument/didOpen"' in written_data
        assert b'"id"' not in written_data
