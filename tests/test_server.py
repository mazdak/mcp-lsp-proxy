"""Tests for MCP server implementation."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from mcp_lsp_proxy.server import MCPLSPServer
from mcp_lsp_proxy.config import ProxyConfig, LSPServerConfig


class TestMCPLSPServer:
    """Test MCPLSPServer class."""

    @pytest.fixture
    def config(self):
        """Create test configuration."""
        return ProxyConfig(
            lsp_servers={
                "python": LSPServerConfig(
                    name="Python LSP", command=["pylsp"], languages=["python", "py"]
                ),
                "typescript": LSPServerConfig(
                    name="TypeScript LSP",
                    command=["tsls"],
                    languages=["typescript", "ts", "javascript", "js"],
                ),
            }
        )

    @pytest.fixture
    def server(self, config):
        """Create test server."""
        return MCPLSPServer(config)

    def test_get_file_extension(self, server):
        """Test extracting file extensions from URIs."""
        assert server._get_file_extension("file:///path/to/test.py") == "py"
        assert server._get_file_extension("file:///path/to/test.ts") == "ts"
        assert server._get_file_extension("file:///path/to/test") is None
        assert server._get_file_extension("file:///path/to/.gitignore") == "gitignore"

        # Test URL encoding
        assert server._get_file_extension("file:///path/to/test%20file.py") == "py"

    def test_get_lsp_for_uri(self, server):
        """Test getting LSP connection for URI."""
        # Create mock connections
        python_conn = MagicMock()
        ts_conn = MagicMock()
        server.lsp_connections = {"python": python_conn, "typescript": ts_conn}

        # Test direct extension match
        assert server._get_lsp_for_uri("file:///test.py") == python_conn
        assert server._get_lsp_for_uri("file:///test.ts") == ts_conn
        assert server._get_lsp_for_uri("file:///test.js") == ts_conn

        # Test unknown extension
        assert server._get_lsp_for_uri("file:///test.unknown") is None

    def test_format_location(self, server):
        """Test formatting location for display."""
        location = {
            "uri": "file:///path/to/test.py",
            "range": {"start": {"line": 9, "character": 4}, "end": {"line": 9, "character": 10}},
        }

        result = server._format_location(location)
        assert result == "test.py:10:5"  # Line and col are 1-indexed

    @pytest.mark.asyncio
    async def test_goto_definition(self, server):
        """Test goto definition tool."""
        # Mock LSP connection
        mock_lsp = AsyncMock()
        mock_lsp.request.return_value = [
            {
                "uri": "file:///path/to/definition.py",
                "range": {
                    "start": {"line": 19, "character": 0},
                    "end": {"line": 19, "character": 10},
                },
            }
        ]

        with patch.object(server, "_get_lsp_for_uri", return_value=mock_lsp):
            with patch.object(server, "_ensure_document_open"):
                result = await server._goto_definition("file:///test.py", 5, 10)

        assert len(result) == 1
        assert "Definition(s) found:" in result[0].text
        assert "definition.py:20:1" in result[0].text

        # Verify LSP was called correctly
        mock_lsp.request.assert_called_once_with(
            "textDocument/definition",
            {"textDocument": {"uri": "file:///test.py"}, "position": {"line": 5, "character": 10}},
        )

    @pytest.mark.asyncio
    async def test_goto_definition_no_result(self, server):
        """Test goto definition with no results."""
        mock_lsp = AsyncMock()
        mock_lsp.request.return_value = None

        with patch.object(server, "_get_lsp_for_uri", return_value=mock_lsp):
            with patch.object(server, "_ensure_document_open"):
                result = await server._goto_definition("file:///test.py", 5, 10)

        assert "No definition found" in result[0].text

    @pytest.mark.asyncio
    async def test_find_references(self, server):
        """Test find references tool."""
        mock_lsp = AsyncMock()
        mock_lsp.request.return_value = [
            {
                "uri": "file:///path/to/file1.py",
                "range": {
                    "start": {"line": 10, "character": 5},
                    "end": {"line": 10, "character": 15},
                },
            },
            {
                "uri": "file:///path/to/file1.py",
                "range": {
                    "start": {"line": 20, "character": 10},
                    "end": {"line": 20, "character": 20},
                },
            },
            {
                "uri": "file:///path/to/file2.py",
                "range": {
                    "start": {"line": 5, "character": 0},
                    "end": {"line": 5, "character": 10},
                },
            },
        ]

        with patch.object(server, "_get_lsp_for_uri", return_value=mock_lsp):
            with patch.object(server, "_ensure_document_open"):
                result = await server._find_references("file:///test.py", 5, 10, True)

        text = result[0].text
        assert "Found 3 reference(s) in 2 file(s)" in text
        assert "file1.py:" in text
        assert "file2.py:" in text
        assert "Line 11, Col 6" in text  # First reference in file1
        assert "Line 21, Col 11" in text  # Second reference in file1
        assert "Line 6, Col 1" in text  # Reference in file2

    @pytest.mark.asyncio
    async def test_get_hover(self, server):
        """Test get hover tool."""
        mock_lsp = AsyncMock()
        mock_lsp.request.return_value = {
            "contents": {
                "kind": "markdown",
                "value": "```python\ndef test_function(arg: str) -> bool\n```\n\nTest function documentation",
            }
        }

        with patch.object(server, "_get_lsp_for_uri", return_value=mock_lsp):
            with patch.object(server, "_ensure_document_open"):
                result = await server._get_hover("file:///test.py", 5, 10)

        assert "def test_function" in result[0].text
        assert "Test function documentation" in result[0].text

    @pytest.mark.asyncio
    async def test_get_diagnostics(self, server):
        """Test get diagnostics tool."""
        # Mock LSP connections with diagnostics
        python_lsp = MagicMock()
        python_lsp.is_alive = True
        python_lsp.get_diagnostics.return_value = {
            "file:///test.py": [
                {
                    "range": {
                        "start": {"line": 5, "character": 0},
                        "end": {"line": 5, "character": 10},
                    },
                    "severity": 1,  # Error
                    "message": "Undefined variable 'x'",
                    "source": "pylsp",
                }
            ]
        }

        server.lsp_connections = {"python": python_lsp}

        result = await server._get_diagnostics()

        text = result[0].text
        assert "Errors (1):" in text
        assert "test.py:6:1" in text
        assert "Undefined variable 'x'" in text
        assert "[pylsp]" in text  # The source is 'pylsp', not 'python'

    @pytest.mark.asyncio
    async def test_get_document_symbols(self, server):
        """Test get document symbols tool."""
        mock_lsp = AsyncMock()
        mock_lsp.request.return_value = [
            {
                "name": "MyClass",
                "kind": 5,  # Class
                "children": [
                    {
                        "name": "__init__",
                        "kind": 6,  # Method
                        "children": [],
                    },
                    {
                        "name": "my_method",
                        "kind": 6,  # Method
                        "children": [],
                    },
                ],
            },
            {
                "name": "my_function",
                "kind": 12,  # Function
                "children": [],
            },
        ]

        with patch.object(server, "_get_lsp_for_uri", return_value=mock_lsp):
            with patch.object(server, "_ensure_document_open"):
                result = await server._get_document_symbols("file:///test.py")

        text = result[0].text
        assert "Document symbols:" in text
        assert "• MyClass (Class)" in text
        assert "  • __init__ (Method)" in text
        assert "  • my_method (Method)" in text
        assert "• my_function (Function)" in text

    @pytest.mark.asyncio
    async def test_start(self, server):
        """Test starting the server."""
        # Mock connection pool's get_connection method
        mock_conn1 = AsyncMock()
        mock_conn2 = AsyncMock()
        
        # Mock the pool to return different connections for each server
        async def mock_get_connection(server_id, config):
            if server_id == "python":
                return mock_conn1
            elif server_id == "typescript":
                return mock_conn2
            return None
        
        server.connection_pool.get_connection = mock_get_connection

        await server.start()

        # Check connections created and stored
        assert len(server.lsp_connections) == 2
        assert server.lsp_connections["python"] == mock_conn1
        assert server.lsp_connections["typescript"] == mock_conn2

    @pytest.mark.asyncio
    async def test_shutdown(self, server):
        """Test shutting down the server."""
        # Create mock connections
        conn1 = AsyncMock()
        conn1.is_alive = True
        conn2 = AsyncMock()
        conn2.is_alive = True

        server.lsp_connections = {"python": conn1, "typescript": conn2}
        
        # Mock connection pool shutdown
        server.connection_pool.shutdown = AsyncMock()

        await server.shutdown()

        # Verify connection pool shutdown was called
        server.connection_pool.shutdown.assert_called_once()
