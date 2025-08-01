"""Unit tests for configuration handling."""

import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
import tomllib

from mcp_lsp_proxy.config import Config, ProxyConfig, LSPServerConfig


def mock_toml_file(content: str):
    """Create a mock file object for TOML content."""
    mock_file = MagicMock()
    mock_file.read.return_value = content.encode('utf-8')
    mock_file.__enter__ = MagicMock(return_value=mock_file)
    mock_file.__exit__ = MagicMock(return_value=None)
    return mock_file


class TestConfig:
    """Test configuration loading."""
    
    def test_from_toml(self):
        """Test loading configuration from TOML file."""
        config = Config.from_toml(Path("tests/test_config.toml"))
        
        assert config.proxy.log_level == "DEBUG"
        assert config.proxy.timeout == 10.0
        
        # Check language servers
        assert "python" in config.lsp
        assert config.lsp["python"].name == "Python LSP"
        assert config.lsp["python"].languages == ["python", "py"]
    
    def test_default_proxy_config(self):
        """Test default proxy configuration."""
        proxy = ProxyConfig()
        assert proxy.log_level == "INFO"
        assert proxy.timeout == 30.0
    
    def test_from_toml_file_not_found(self):
        """Test loading config from non-existent file."""
        with pytest.raises(FileNotFoundError):
            Config.from_toml(Path("/nonexistent/path/config.toml"))
    
    def test_from_toml_invalid_toml(self):
        """Test loading invalid TOML file."""
        invalid_toml = "this is not valid toml syntax {"
        
        with patch("builtins.open", return_value=mock_toml_file(invalid_toml)):
            with pytest.raises(tomllib.TOMLDecodeError):
                Config.from_toml(Path("invalid.toml"))
    
    def test_from_toml_empty_file(self):
        """Test loading empty TOML file."""
        with patch("builtins.open", return_value=mock_toml_file("")):
            # Should work with all defaults
            config = Config.from_toml(Path("empty.toml"))
            assert config.proxy.log_level == "INFO"  # default
            assert config.proxy.timeout == 30.0  # default
            assert config.lsp == {}
    
    def test_lsp_server_config_validation(self):
        """Test LSPServerConfig validation."""
        # Valid config
        lsp = LSPServerConfig(name="Python LSP", languages=["python", "py"])
        assert lsp.name == "Python LSP"
        assert lsp.languages == ["python", "py"]
        
        # Single language
        lsp = LSPServerConfig(name="Go LSP", languages=["go"])
        assert lsp.languages == ["go"]