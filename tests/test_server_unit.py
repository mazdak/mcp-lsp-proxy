"""Unit tests for MultiLSP server implementation."""

import pytest
from unittest.mock import AsyncMock, patch, MagicMock

from mcp_lsp_proxy.config import Config, LSPServerConfig, ProxyConfig
from mcp_lsp_proxy.server import MCPMultiLSPServer, WorkspaceManager


class TestWorkspaceManager:
    """Test WorkspaceManager functionality."""
    
    def test_uri_to_path(self):
        """Test URI to path conversion."""
        manager = WorkspaceManager()
        
        # Test file:// URI
        assert manager._uri_to_path("file:///Users/test/file.py") == "/Users/test/file.py"
        
        # Test with encoded spaces
        assert manager._uri_to_path("file:///Users/test/my%20file.py") == "/Users/test/my file.py"
        
        # Test non-file URI
        assert manager._uri_to_path("https://example.com") is None
    
    def test_find_workspace_with_markers(self, tmp_path):
        """Test workspace detection with language markers."""
        manager = WorkspaceManager()
        
        # Create test structure
        project_dir = tmp_path / "project"
        project_dir.mkdir()
        (project_dir / "go.mod").touch()
        
        sub_dir = project_dir / "sub"
        sub_dir.mkdir()
        test_file = sub_dir / "test.go"
        test_file.touch()
        
        # Test finding Go workspace
        workspace = manager.find_workspace(f"file://{test_file}", "go")
        assert workspace == str(project_dir)
        
        # Test caching
        assert f"file://{test_file}" in manager.workspace_cache
    
    def test_find_workspace_without_markers(self, tmp_path):
        """Test workspace detection without markers."""
        manager = WorkspaceManager()
        
        test_file = tmp_path / "test.py"
        test_file.touch()
        
        # Should return parent directory
        workspace = manager.find_workspace(f"file://{test_file}", "python")
        assert workspace == str(tmp_path)


class TestMCPMultiLSPServer:
    """Test MCPMultiLSPServer functionality."""
    
    @pytest.fixture
    def config(self):
        """Create test configuration."""
        return Config(
            proxy=ProxyConfig(log_level="INFO", timeout=30.0),
            lsp={
                "go": LSPServerConfig(name="Go LSP", languages=["go"]),
                "python": LSPServerConfig(name="Python LSP", languages=["python", "py"]),
            }
        )
    
    @pytest.fixture
    def server(self, config):
        """Create test server."""
        return MCPMultiLSPServer(config)
    
    def test_extension_map_building(self, server):
        """Test extension to language mapping."""
        assert server.extension_map["go"] == "go"
        assert server.extension_map["py"] == "python"
        assert server.extension_map["python"] == "python"
    
    def test_get_language_from_uri(self, server):
        """Test language detection from URI."""
        assert server._get_language_from_uri("file:///test/main.go") == "go"
        assert server._get_language_from_uri("file:///test/script.py") == "python"
        assert server._get_language_from_uri("file:///test/unknown.xyz") is None
    
    def test_uri_to_relative_path(self, server):
        """Test converting URI to relative path."""
        # Test relative path
        result = server._uri_to_relative_path(
            "file:///workspace/src/main.go",
            "/workspace"
        )
        assert result == "src/main.go"
        
        # Test non-relative path
        result = server._uri_to_relative_path(
            "file:///other/main.go",
            "/workspace"
        )
        assert result == "/other/main.go"
    
    def test_format_location(self, server):
        """Test location formatting."""
        # Test with relative path
        location = {
            "relativePath": "src/main.go",
            "range": {
                "start": {"line": 10, "character": 5}
            }
        }
        assert server._format_location(location) == "src/main.go:11:6"
        
        # Test with URI
        location = {
            "uri": "file:///test/main.go",
            "range": {
                "start": {"line": 0, "character": 0}
            }
        }
        assert server._format_location(location) == "/test/main.go:1:1"
        
        # Test without range
        location = {"relativePath": "src/main.go"}
        assert server._format_location(location) == "src/main.go"
    
    @pytest.mark.asyncio
    async def test_get_language_server_caching(self, server):
        """Test language server caching."""
        with patch("mcp_lsp_proxy.server.LanguageServer") as mock_ls:
            mock_instance = MagicMock()
            mock_ls.create.return_value = mock_instance
            
            # First call should create
            result1 = await server._get_language_server("file:///test/main.go")
            assert mock_ls.create.call_count == 1
            
            # Second call should use cache
            result2 = await server._get_language_server("file:///test/main.go")
            assert mock_ls.create.call_count == 1  # Not called again
            assert result1 == result2
    
    @pytest.mark.asyncio
    async def test_get_language_server_no_language(self, server):
        """Test handling of unknown file types."""
        result = await server._get_language_server("file:///test/unknown.xyz")
        assert result is None
    
    @pytest.mark.asyncio
    async def test_goto_definition_no_lsp(self, server):
        """Test goto_definition when no LSP is available."""
        with patch.object(server, '_get_language_server', return_value=None):
            result = await server._goto_definition("file:///test.xyz", 0, 0)
            assert len(result) == 1
            assert result[0].text == "No language server available for this file type"
    
    @pytest.mark.asyncio
    async def test_find_references_with_results(self, server):
        """Test find_references with mock results."""
        mock_lsp = AsyncMock()
        # Create a proper async context manager mock
        mock_lsp.start_server = MagicMock()
        mock_lsp.start_server.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_lsp.start_server.return_value.__aexit__ = AsyncMock(return_value=None)
        
        mock_lsp.request_references.return_value = [
            {"relativePath": "main.go", "range": {"start": {"line": 10, "character": 5}}},
            {"relativePath": "main.go", "range": {"start": {"line": 20, "character": 10}}},
            {"relativePath": "util.go", "range": {"start": {"line": 5, "character": 0}}},
        ]
        
        with patch.object(server, '_get_language_server', return_value=mock_lsp):
            with patch.object(server, '_get_language_from_uri', return_value="go"):
                result = await server._find_references("file:///test/main.go", 10, 5)
                
                assert len(result) == 1
                text = result[0].text
                assert "Found 3 reference(s) in 2 file(s)" in text
                assert "main.go:" in text
                assert "util.go:" in text
    
    @pytest.mark.asyncio
    async def test_get_hover_with_markdown(self, server):
        """Test hover with markdown content."""
        mock_lsp = AsyncMock()
        # Create a proper async context manager mock
        mock_lsp.start_server = MagicMock()
        mock_lsp.start_server.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_lsp.start_server.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_lsp.request_hover.return_value = {
            "contents": {
                "kind": "markdown",
                "value": "```go\nfunc Add(a, b int) int\n```\n\nAdds two integers"
            }
        }
        
        with patch.object(server, '_get_language_server', return_value=mock_lsp):
            with patch.object(server, '_get_language_from_uri', return_value="go"):
                result = await server._get_hover("file:///test/main.go", 10, 5)
                
                assert len(result) == 1
                assert "func Add(a, b int) int" in result[0].text
    
    @pytest.mark.asyncio
    async def test_get_completions_with_items(self, server):
        """Test completions with mock items."""
        mock_lsp = AsyncMock()
        # Create a proper async context manager mock
        mock_lsp.start_server = MagicMock()
        mock_lsp.start_server.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_lsp.start_server.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_lsp.request_completions.return_value = {
            "items": [
                {"label": "Add", "kind": "Method", "detail": "func (c Calculator) Add(a, b int) int"},
                {"label": "Subtract", "kind": "Method", "detail": "func (c Calculator) Subtract(a, b int) int"},
            ]
        }
        
        with patch.object(server, '_get_language_server', return_value=mock_lsp):
            with patch.object(server, '_get_language_from_uri', return_value="go"):
                result = await server._get_completions("file:///test/main.go", 10, 5)
                
                assert len(result) == 1
                text = result[0].text
                assert "Available completions:" in text
                assert "• Add (Method)" in text
                assert "• Subtract (Method)" in text
    
    @pytest.mark.asyncio
    async def test_search_workspace_symbols(self, server):
        """Test workspace symbol search."""
        mock_lsp = AsyncMock()
        # Create a proper async context manager mock
        mock_lsp.start_server = MagicMock()
        mock_lsp.start_server.return_value.__aenter__ = AsyncMock(return_value=None)
        mock_lsp.start_server.return_value.__aexit__ = AsyncMock(return_value=None)
        mock_lsp.request_workspace_symbol.return_value = [
            {
                "name": "AddNumbers",
                "kind": "Function",
                "location": {
                    "uri": "file:///workspace/math.go",
                    "range": {"start": {"line": 10, "character": 0}}
                }
            }
        ]
        
        # Pre-populate language server cache
        server.language_servers[("go", "/workspace")] = mock_lsp
        
        result = await server._search_workspace_symbols("Add", "/workspace")
        
        assert len(result) == 1
        text = result[0].text
        assert "Found 1 symbol(s) matching 'Add'" in text
        assert "AddNumbers (Function)" in text


class TestConfig:
    """Test configuration loading."""
    
    def test_from_toml(self, tmp_path):
        """Test loading configuration from TOML."""
        config_file = tmp_path / "test.toml"
        config_file.write_text("""
[proxy]
log_level = "DEBUG"
timeout = 60.0

[lsp.go]
name = "Go LSP"
languages = ["go"]

[lsp.python]
name = "Python LSP"
languages = ["python", "py"]
""")
        
        config = Config.from_toml(config_file)
        
        assert config.proxy.log_level == "DEBUG"
        assert config.proxy.timeout == 60.0
        assert len(config.lsp) == 2
        assert config.lsp["go"].name == "Go LSP"
        assert config.lsp["python"].languages == ["python", "py"]
    
    def test_default_proxy_config(self):
        """Test default proxy configuration."""
        config = Config()
        assert config.proxy.log_level == "INFO"
        assert config.proxy.timeout == 30.0
        assert config.lsp == {}