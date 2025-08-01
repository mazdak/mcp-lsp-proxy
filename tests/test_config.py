"""Tests for configuration management."""

import pytest
import tempfile
from pathlib import Path

from mcp_lsp_proxy.config import ProxyConfig, LSPServerConfig, create_default_config


class TestLSPServerConfig:
    """Test LSPServerConfig validation."""

    def test_valid_config(self):
        """Test creating a valid LSP server config."""
        config = LSPServerConfig(
            name="Test LSP", command=["test-lsp", "--stdio"], languages=["test", "tst"]
        )

        assert config.name == "Test LSP"
        assert config.command == ["test-lsp", "--stdio"]
        assert config.languages == ["test", "tst"]
        assert config.workspace_folders is None

    def test_empty_command_validation(self):
        """Test that empty command is rejected."""
        with pytest.raises(ValueError, match="Command must not be empty"):
            LSPServerConfig(name="Test LSP", command=[], languages=["test"])

    def test_empty_languages_validation(self):
        """Test that empty languages list is rejected."""
        with pytest.raises(ValueError, match="At least one language must be specified"):
            LSPServerConfig(name="Test LSP", command=["test-lsp"], languages=[])


class TestProxyConfig:
    """Test ProxyConfig class."""

    def test_from_toml(self):
        """Test loading configuration from TOML."""
        toml_content = """
[proxy]
log_level = "DEBUG"
timeout = 60.0
auto_restart = false

[lsp.python]
name = "Python LSP"
command = ["pylsp", "--stdio"]
languages = ["python", "py"]

[lsp.typescript]
name = "TypeScript LSP"
command = ["typescript-language-server", "--stdio"]
languages = ["typescript", "javascript", "ts", "js"]
"""

        with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", delete=False) as f:
            f.write(toml_content)
            f.flush()

            config = ProxyConfig.from_toml(Path(f.name))

        # Check global settings
        assert config.log_level == "DEBUG"
        assert config.timeout == 60.0
        assert config.auto_restart is False

        # Check LSP servers
        assert len(config.lsp_servers) == 2
        assert "python" in config.lsp_servers
        assert "typescript" in config.lsp_servers

        # Check Python LSP
        python_lsp = config.lsp_servers["python"]
        assert python_lsp.name == "Python LSP"
        assert python_lsp.command == ["pylsp", "--stdio"]
        assert python_lsp.languages == ["python", "py"]

    def test_get_lsp_config(self):
        """Test getting LSP configuration."""
        config = ProxyConfig(
            lsp_servers={
                "python": LSPServerConfig(
                    name="Python LSP", command=["pylsp"], languages=["python", "py"]
                )
            }
        )

        # Existing server
        lsp_config = config.get_lsp_config("python")
        assert lsp_config is not None
        assert lsp_config.name == "Python LSP"
        assert lsp_config.command == ["pylsp"]

        # Non-existing server
        assert config.get_lsp_config("nonexistent") is None

    def test_get_language_map(self):
        """Test building language map."""
        config = ProxyConfig(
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

        language_map = config.get_language_map()

        assert language_map["python"] == "python"
        assert language_map["py"] == "python"
        assert language_map["typescript"] == "typescript"
        assert language_map["ts"] == "typescript"
        assert language_map["javascript"] == "typescript"
        assert language_map["js"] == "typescript"

    def test_language_map_conflict_warning(self, caplog):
        """Test warning when multiple servers handle same language."""
        config = ProxyConfig(
            lsp_servers={
                "server1": LSPServerConfig(
                    name="Server 1", command=["server1"], languages=["python"]
                ),
                "server2": LSPServerConfig(
                    name="Server 2",
                    command=["server2"],
                    languages=["python"],  # Conflict!
                ),
            }
        )

        language_map = config.get_language_map()

        # Should use the last one
        assert language_map["python"] == "server2"

        # Should have logged a warning
        assert "handled by multiple servers" in caplog.text

    def test_create_default_config(self):
        """Test creating default configuration."""
        content = create_default_config()

        # Check it contains expected sections
        assert "[proxy]" in content
        assert "[lsp.python]" in content
        assert "[lsp.typescript]" in content
        assert "[lsp.rust]" in content
        assert "[lsp.go]" in content

        # Check it's valid TOML
        with tempfile.NamedTemporaryFile(mode="w", suffix=".toml", delete=False) as f:
            f.write(content)
            f.flush()

            # Should parse without errors
            config = ProxyConfig.from_toml(Path(f.name))
            assert len(config.lsp_servers) >= 4
