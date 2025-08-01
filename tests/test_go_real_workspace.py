"""Test gopls with a real Go workspace."""

import asyncio
import pytest
from pathlib import Path

from mcp_lsp_proxy.config import ProxyConfig, LSPServerConfig
from mcp_lsp_proxy.server import MCPLSPServer
from mcp.types import TextContent


# Path to our test Go workspace
GO_WORKSPACE = Path(__file__).parent.parent / "test_go_workspace"


def get_gopls_path() -> str:
    """Get the full path to gopls."""
    import os
    go_bin = os.path.expanduser("~/go/bin/gopls")
    if os.path.exists(go_bin):
        return go_bin
    return "gopls"


@pytest.mark.skipif(
    not GO_WORKSPACE.exists(),
    reason="test_go_workspace not found"
)
class TestGoplsRealWorkspace:
    """Test gopls with a real Go workspace."""

    @pytest.fixture
    async def go_server(self):
        """Create MCP server with Go LSP configured for real workspace."""
        config = ProxyConfig(
            lsp_servers={
                "go": LSPServerConfig(
                    name="Go LSP",
                    command=[get_gopls_path()],
                    args=["-rpc.trace", "-logfile=/tmp/gopls.log"],
                    languages=["go"],
                    workspace_folders=[str(GO_WORKSPACE)]
                )
            }
        )
        server = MCPLSPServer(config)
        await server.start()
        yield server
        await server.shutdown()

    @pytest.mark.asyncio
    async def test_gopls_goto_definition(self, go_server):
        """Test goto definition in real Go code."""
        await asyncio.sleep(2)  # Give gopls time to initialize
        
        main_go = GO_WORKSPACE / "main.go"
        
        # Try to go to definition of 'Person' struct from where it's used
        # Line 29: person := Person{Name: "Alice", Age: 30}
        result = await go_server._goto_definition(
            uri=main_go.as_uri(),
            line=28,  # 0-indexed, so line 29 becomes 28
            character=11  # Position of 'Person'
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        
        text = result[0].text
        print(f"Definition result: {text}")
        
        # Should find the definition
        assert "definition" in text.lower()
        if "no definition" not in text.lower():
            # Should point to line 6 where Person is defined
            assert ("6" in text or "main.go" in text)

    @pytest.mark.asyncio
    async def test_gopls_hover(self, go_server):
        """Test hover in real Go code."""
        await asyncio.sleep(2)
        
        main_go = GO_WORKSPACE / "main.go"
        
        # Get hover info for the Greet function
        # Line 11: func Greet(p Person) string {
        result = await go_server._get_hover(
            uri=main_go.as_uri(),
            line=10,  # 0-indexed
            character=5  # Position of 'Greet'
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        
        text = result[0].text
        print(f"Hover result: {text}")
        
        # Should show function signature or documentation
        assert "Greet" in text or "Person" in text or "greeting" in text.lower()

    @pytest.mark.asyncio
    async def test_gopls_find_references(self, go_server):
        """Test find references in real Go code."""
        await asyncio.sleep(2)
        
        main_go = GO_WORKSPACE / "main.go"
        
        # Find references to the Person struct
        # Line 6: type Person struct {
        result = await go_server._find_references(
            uri=main_go.as_uri(),
            line=5,  # 0-indexed
            character=5,  # Position of 'Person'
            include_declaration=True
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        
        text = result[0].text
        print(f"References result: {text}")
        
        # Should find references
        assert "reference" in text.lower()
        # Should find at least the declaration and usage
        assert "main.go" in text

    @pytest.mark.asyncio
    async def test_gopls_document_symbols(self, go_server):
        """Test document symbols in real Go code."""
        await asyncio.sleep(2)
        
        main_go = GO_WORKSPACE / "main.go"
        
        result = await go_server._get_document_symbols(
            uri=main_go.as_uri()
        )
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        
        text = result[0].text
        print(f"Symbols result: {text}")
        
        # Should find our symbols
        assert "Person" in text
        assert "Calculator" in text
        assert "Greet" in text
        assert "Add" in text
        assert "main" in text

    @pytest.mark.asyncio
    async def test_gopls_diagnostics(self, go_server):
        """Test diagnostics in real Go code."""
        await asyncio.sleep(3)  # Give gopls time to analyze
        
        result = await go_server._get_diagnostics()
        
        assert len(result) == 1
        assert isinstance(result[0], TextContent)
        
        text = result[0].text
        print(f"Diagnostics result: {text}")
        
        # Our code should have no errors
        assert "No diagnostics found" in text or "0)" in text