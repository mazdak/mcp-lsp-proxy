"""Integration tests for MultiLSP-based MCP-LSP proxy."""

import pytest
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from mcp_lsp_proxy.config import Config
from mcp_lsp_proxy.server import MCPMultiLSPServer


@pytest.fixture
def test_config():
    """Create test configuration."""
    return Config.from_toml(Path("tests/test_config.toml"))


@pytest.fixture
def go_workspace():
    """Path to Go test workspace."""
    return Path("tests/test_go_workspace").absolute()


@pytest.mark.asyncio
async def test_multilspy_server_initialization(test_config):
    """Test that MultiLSP server initializes correctly."""
    server = MCPMultiLSPServer(test_config)
    assert server is not None
    assert server.extension_map.get("go") == "go"
    assert server.extension_map.get("py") == "python"




@pytest.mark.asyncio
async def test_multilspy_goto_definition(go_workspace):
    """Test goto_definition with Go code using MultiLSP."""
    # Create server parameters
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            # Initialize session
            await session.initialize()
            
            # Test goto_definition
            test_file = f"file://{go_workspace}/main.go"
            result = await session.call_tool(
                "goto_definition",
                arguments={
                    "uri": test_file,
                    "line": 34,  # calc.Add call
                    "character": 13
                }
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            assert "Definition" in text or "found" in text


@pytest.mark.asyncio
async def test_multilspy_find_references(go_workspace):
    """Test find_references with Go code using MultiLSP."""
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            
            test_file = f"file://{go_workspace}/main.go"
            result = await session.call_tool(
                "find_references",
                arguments={
                    "uri": test_file,
                    "line": 19,  # Add method definition
                    "character": 21
                }
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            assert "reference" in text.lower()


@pytest.mark.asyncio
async def test_multilspy_hover(go_workspace):
    """Test hover information with Go code using MultiLSP."""
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            
            test_file = f"file://{go_workspace}/main.go"
            result = await session.call_tool(
                "get_hover",
                arguments={
                    "uri": test_file,
                    "line": 34,
                    "character": 13
                }
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            # MultiLSP returns markdown formatted hover info
            assert "Add" in text or "func" in text


@pytest.mark.asyncio
async def test_multilspy_completions(go_workspace):
    """Test code completions with MultiLSP."""
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            
            test_file = f"file://{go_workspace}/main.go"
            result = await session.call_tool(
                "get_completions",
                arguments={
                    "uri": test_file,
                    "line": 34,
                    "character": 10  # After "calc."
                }
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            assert "completion" in text.lower() or "available" in text.lower()


@pytest.mark.asyncio
async def test_multilspy_document_symbols(go_workspace):
    """Test document symbols with Go code using MultiLSP."""
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            
            test_file = f"file://{go_workspace}/main.go"
            result = await session.call_tool(
                "get_document_symbols",
                arguments={"uri": test_file}
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            assert "Document symbols:" in text
            # Should find our Go symbols
            assert "Person" in text
            assert "Calculator" in text
            assert "Add" in text
            assert "main" in text


@pytest.mark.asyncio  
async def test_multilspy_workspace_symbols():
    """Test workspace symbol search with MultiLSP."""
    server_params = StdioServerParameters(
        command="uv",
        args=["run", "python", "-m", "mcp_lsp_proxy.cli", "--config", "tests/test_config.toml"],
        env={"PATH": f"{Path.home()}/.local/bin:{Path.home()}/go/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin"}
    )
    
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            
            # First open a file to establish workspace
            test_file = f"file://{Path('tests/test_go_workspace').absolute()}/main.go"
            await session.call_tool(
                "get_hover",
                arguments={
                    "uri": test_file,
                    "line": 0,
                    "character": 0
                }
            )
            
            # Now search for symbols
            result = await session.call_tool(
                "search_workspace_symbols",
                arguments={
                    "query": "Add"
                }
            )
            
            assert result is not None
            assert len(result.content) > 0
            text = result.content[0].text
            assert "symbol" in text.lower() or "Add" in text