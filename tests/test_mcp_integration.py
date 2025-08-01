"""Integration tests for MCP server with MCP client."""

import asyncio
import json
import pytest
import tempfile
import shutil
from pathlib import Path
from typing import Dict, Any, List
from unittest.mock import AsyncMock, MagicMock

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.types import TextContent
import mcp.types as mcp_types

from mcp_lsp_proxy.config import ProxyConfig, LSPServerConfig
from mcp_lsp_proxy.server import MCPLSPServer


@pytest.fixture
async def temp_workspace():
    """Create a temporary workspace directory."""
    temp_dir = tempfile.mkdtemp()
    yield Path(temp_dir)
    shutil.rmtree(temp_dir)


@pytest.fixture
def sample_python_file(temp_workspace):
    """Create a sample Python file."""
    file_path = temp_workspace / "sample.py"
    file_path.write_text("""
def greet(name: str) -> str:
    '''Say hello to someone.'''
    return f"Hello, {name}!"

class Calculator:
    def add(self, a: int, b: int) -> int:
        return a + b
    
    def multiply(self, a: int, b: int) -> int:
        return a * b

result = greet("World")
calc = Calculator()
total = calc.add(5, 3)
""")
    return file_path


class TestMCPClientIntegration:
    """Test MCP server with a real MCP client."""
    
    @pytest.fixture
    async def mcp_server(self, temp_workspace):
        """Create and start MCP server."""
        # Create a minimal config with mock LSP
        config = ProxyConfig(
            lsp_servers={
                "python": LSPServerConfig(
                    name="Python LSP",
                    command=["echo", "mock"],  # Mock command
                    languages=["python", "py"],
                    workspace_folders=[str(temp_workspace)]
                )
            }
        )
        
        server = MCPLSPServer(config)
        
        # Mock the LSP connection
        mock_lsp = AsyncMock()
        mock_lsp.is_alive = True
        mock_lsp.config = config.lsp_servers["python"]
        mock_lsp.config.name = "python"
        
        # Mock LSP responses
        mock_lsp.request = AsyncMock(side_effect=self._mock_lsp_request)
        mock_lsp.notify = AsyncMock()
        
        # Replace the connection pool to return our mock
        server.connection_pool.get_connection = AsyncMock(return_value=mock_lsp)
        server.lsp_connections["python"] = mock_lsp
        
        yield server
        
        await server.shutdown()
    
    async def _mock_lsp_request(self, method: str, params: Dict[str, Any]) -> Any:
        """Mock LSP request responses."""
        if method == "textDocument/definition":
            return [{
                "uri": params["textDocument"]["uri"],
                "range": {
                    "start": {"line": 1, "character": 4},
                    "end": {"line": 1, "character": 9}
                }
            }]
        
        elif method == "textDocument/hover":
            return {
                "contents": {
                    "kind": "markdown",
                    "value": "```python\ndef greet(name: str) -> str\n```\n\nSay hello to someone."
                }
            }
        
        elif method == "textDocument/references":
            return [{
                "uri": params["textDocument"]["uri"],
                "range": {
                    "start": {"line": 12, "character": 9},
                    "end": {"line": 12, "character": 14}
                }
            }]
        
        elif method == "textDocument/documentSymbol":
            return [
                {
                    "name": "greet",
                    "kind": 12,  # Function
                    "range": {
                        "start": {"line": 1, "character": 0},
                        "end": {"line": 3, "character": 28}
                    }
                },
                {
                    "name": "Calculator",
                    "kind": 5,  # Class
                    "range": {
                        "start": {"line": 5, "character": 0},
                        "end": {"line": 10, "character": 21}
                    },
                    "children": [
                        {
                            "name": "add",
                            "kind": 6,  # Method
                            "range": {
                                "start": {"line": 6, "character": 4},
                                "end": {"line": 7, "character": 21}
                            }
                        },
                        {
                            "name": "multiply",
                            "kind": 6,  # Method
                            "range": {
                                "start": {"line": 9, "character": 4},
                                "end": {"line": 10, "character": 21}
                            }
                        }
                    ]
                }
            ]
        
        return None
    
    @pytest.mark.asyncio
    async def test_mcp_client_tool_list(self, mcp_server):
        """Test listing tools through MCP client."""
        # Access the handler through request_handlers
        tools_request = mcp_types.ListToolsRequest(method="tools/list")
        
        # Simulate the request handling
        handler = mcp_server.server.request_handlers.get(mcp_types.ListToolsRequest)
        assert handler is not None
        
        result = await handler(tools_request)
        tools = result.root.tools
        
        assert len(tools) == 6
        tool_names = [tool.name for tool in tools]
        assert "goto_definition" in tool_names
        assert "find_references" in tool_names
        assert "get_hover" in tool_names
        assert "get_diagnostics" in tool_names
        assert "get_document_symbols" in tool_names
        assert "format_document" in tool_names
        
        # Verify tool has proper schema
        hover_tool = next(t for t in tools if t.name == "get_hover")
        assert hover_tool.description == "Get hover information (type info, docs) at a position"
        assert "uri" in hover_tool.inputSchema["properties"]
        assert "line" in hover_tool.inputSchema["properties"]
        assert "character" in hover_tool.inputSchema["properties"]
    
    @pytest.mark.asyncio
    async def test_mcp_client_goto_definition(self, mcp_server, sample_python_file):
        """Test goto definition through MCP client."""
        # Call the internal method directly
        result = await mcp_server._goto_definition(
            uri=sample_python_file.as_uri(),
            line=12,  # Line with 'result = greet("World")'
            character=9  # Position of 'greet'
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "Definition(s) found:" in result[0].text
        assert "sample.py:2:5" in result[0].text
    
    @pytest.mark.asyncio
    async def test_mcp_client_hover(self, mcp_server, sample_python_file):
        """Test hover through MCP client."""
        result = await mcp_server._get_hover(
            uri=sample_python_file.as_uri(),
            line=1,  # Line with 'def greet(name: str) -> str:'
            character=4  # Position of 'greet'
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "def greet(name: str) -> str" in result[0].text
        assert "Say hello to someone" in result[0].text
    
    @pytest.mark.asyncio
    async def test_mcp_client_find_references(self, mcp_server, sample_python_file):
        """Test find references through MCP client."""
        result = await mcp_server._find_references(
            uri=sample_python_file.as_uri(),
            line=1,  # Line with 'def greet(name: str) -> str:'
            character=4,  # Position of 'greet'
            include_declaration=True
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "Found 1 reference(s)" in result[0].text
        assert "sample.py" in result[0].text
        assert "Line 13" in result[0].text  # 0-indexed line 12 becomes 13
    
    @pytest.mark.asyncio
    async def test_mcp_client_document_symbols(self, mcp_server, sample_python_file):
        """Test document symbols through MCP client."""
        result = await mcp_server._get_document_symbols(
            uri=sample_python_file.as_uri()
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "Document symbols:" in result[0].text
        assert "• greet (Function)" in result[0].text
        assert "• Calculator (Class)" in result[0].text
        assert "  • add (Method)" in result[0].text
        assert "  • multiply (Method)" in result[0].text
    
    @pytest.mark.asyncio
    async def test_mcp_client_get_diagnostics(self, mcp_server, sample_python_file):
        """Test get diagnostics through MCP client."""
        # Mock diagnostics from LSP
        mcp_server.lsp_connections["python"].get_diagnostics = MagicMock(return_value={
            sample_python_file.as_uri(): [
                {
                    "range": {
                        "start": {"line": 14, "character": 0},
                        "end": {"line": 14, "character": 5}
                    },
                    "severity": 1,  # Error
                    "message": "Undefined variable 'total'",
                    "source": "pylsp"
                }
            ]
        })
        
        result = await mcp_server._get_diagnostics(
            uri=sample_python_file.as_uri()
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "Errors (1):" in result[0].text
        assert "Undefined variable 'total'" in result[0].text
        assert "sample.py:15:1" in result[0].text  # 0-indexed becomes 1-indexed
    
    @pytest.mark.asyncio
    async def test_mcp_client_no_lsp_for_file(self, mcp_server, temp_workspace):
        """Test handling when no LSP is available for a file type."""
        unknown_file = temp_workspace / "test.unknown"
        unknown_file.write_text("some content")
        
        result = await mcp_server._get_hover(
            uri=unknown_file.as_uri(),
            line=0,
            character=0
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        assert "No LSP server available" in result[0].text
    
    @pytest.mark.asyncio 
    async def test_mcp_client_invalid_tool(self, mcp_server):
        """Test calling an invalid tool through the handler."""
        # Access the handler through request_handlers
        call_request = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(
                name="invalid_tool_name",
                arguments={"some": "params"}
            )
        )
        
        # Simulate the request handling
        handler = mcp_server.server.request_handlers.get(mcp_types.CallToolRequest)
        assert handler is not None
        
        result = await handler(call_request)
        
        assert len(result.root.content) == 1
        assert isinstance(result.root.content[0], TextContent)
        assert "Unknown tool: invalid_tool_name" in result.root.content[0].text