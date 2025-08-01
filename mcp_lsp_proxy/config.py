"""Configuration management for MCP-LSP proxy."""

import tomllib
import logging
from pathlib import Path
from typing import Dict, List, Optional
from pydantic import BaseModel, Field, field_validator

from .lsp_connection import LSPConfig

logger = logging.getLogger(__name__)


class LSPServerConfig(BaseModel):
    """Configuration for a single LSP server."""

    name: str
    command: List[str]
    languages: List[str]
    workspace_folders: Optional[List[str]] = None
    initialization_options: Optional[Dict] = None
    env: Optional[Dict[str, str]] = None  # Environment variables
    args: Optional[List[str]] = None  # Additional command line arguments

    @field_validator("command")
    def validate_command(cls, v):
        if not v:
            raise ValueError("Command must not be empty")
        return v

    @field_validator("languages")
    def validate_languages(cls, v):
        if not v:
            raise ValueError("At least one language must be specified")

        # Validate language names
        for lang in v:
            if not isinstance(lang, str) or not lang.strip():
                raise ValueError(f"Invalid language identifier: {lang}")
            if len(lang) > 50:  # Reasonable limit
                raise ValueError(f"Language identifier too long: {lang}")

        return v

    @field_validator("workspace_folders")
    def validate_workspace_folders_field(cls, v):
        if v is None:
            return v
        # Just ensure they're valid paths
        for folder in v:
            if not isinstance(folder, str):
                raise ValueError(f"Workspace folder must be a string, got {type(folder)}")
        return v

    @field_validator("initialization_options")
    def validate_initialization_options_field(cls, v):
        # Just pass through - LSP server will validate
        return v


class ProxyConfig(BaseModel):
    """Main configuration for the MCP-LSP proxy."""

    lsp_servers: Dict[str, LSPServerConfig] = Field(default_factory=dict)
    log_level: str = "INFO"
    timeout: float = 30.0
    auto_restart: bool = True
    max_restart_attempts: int = 3

    @classmethod
    def from_toml(cls, path: Path) -> "ProxyConfig":
        """Load configuration from TOML file."""
        with open(path, "rb") as f:
            data = tomllib.load(f)

        # Parse LSP servers
        lsp_servers = {}
        if "lsp" in data:
            for server_id, server_data in data["lsp"].items():
                lsp_servers[server_id] = LSPServerConfig(**server_data)

        # Get global settings with validation
        global_config = data.get("proxy", {})

        # Validate numeric limits
        if "timeout" in global_config and global_config["timeout"] <= 0:
            raise ValueError("Timeout must be positive")
        if "max_restart_attempts" in global_config and global_config["max_restart_attempts"] < 0:
            raise ValueError("Max restart attempts must be non-negative")
        if (
            "max_concurrent_requests" in global_config
            and global_config["max_concurrent_requests"] <= 0
        ):
            raise ValueError("Max concurrent requests must be positive")
        if "cache_ttl_seconds" in global_config and global_config["cache_ttl_seconds"] < 0:
            raise ValueError("Cache TTL must be non-negative")

        return cls(lsp_servers=lsp_servers, **global_config)

    def get_lsp_config(self, server_id: str) -> Optional[LSPConfig]:
        """Get LSP configuration by server ID."""
        if server_id not in self.lsp_servers:
            return None

        server = self.lsp_servers[server_id]
        return LSPConfig(
            name=server.name,
            command=server.command,
            languages=server.languages,
            workspace_folders=server.workspace_folders,
            initialization_options=server.initialization_options,
            env=server.env,
            args=server.args,
        )

    def get_language_map(self) -> Dict[str, str]:
        """Build a map from language/extension to server ID."""
        language_map = {}

        for server_id, server in self.lsp_servers.items():
            for lang in server.languages:
                if lang in language_map:
                    # Multiple servers for same language - log warning
                    import logging

                    logging.warning(
                        f"Language '{lang}' is handled by multiple servers: "
                        f"{language_map[lang]} and {server_id}. Using {server_id}."
                    )
                language_map[lang] = server_id

        return language_map


def create_default_config() -> str:
    """Create a default configuration file content."""
    return """# MCP-LSP Proxy Configuration

# Global proxy settings
[proxy]
log_level = "INFO"
timeout = 30.0
auto_restart = true
max_restart_attempts = 3

# Python LSP
[lsp.python]
name = "Python LSP"
command = ["pylsp", "--stdio"]
languages = ["python", "py"]
# workspace_folders = ["/path/to/workspace"]  # Optional

# TypeScript/JavaScript LSP
[lsp.typescript]
name = "TypeScript LSP"
# Update path if installed elsewhere
command = ["typescript-language-server", "--stdio"]
# Or use full path: command = ["/Users/username/.bun/bin/typescript-language-server", "--stdio"]
languages = ["typescript", "javascript", "ts", "js", "tsx", "jsx"]

# Rust LSP
[lsp.rust]
name = "Rust Analyzer"
command = ["rust-analyzer"]
languages = ["rust", "rs"]

# Go LSP
[lsp.go]
name = "gopls"
# Update path if installed elsewhere
command = ["gopls", "serve"]
# Or use full path: command = ["/Users/username/go/bin/gopls", "serve"]
languages = ["go"]
# Optional: additional command line arguments
# args = ["-debug", "localhost:8080"]
# Optional: environment variables
# env = { GOPROXY = "https://proxy.golang.org", GONOSUMDB = "github.com/mycompany/*" }

# Add more LSP servers as needed
"""
