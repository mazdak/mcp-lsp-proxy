"""Configuration for MultiLSP-based MCP-LSP proxy."""

import tomllib
from pathlib import Path
from typing import Dict, List
from pydantic import BaseModel, Field


class LSPServerConfig(BaseModel):
    """Configuration for a language in MultiLSP."""
    name: str
    languages: List[str]
    # MultiLSP handles command and workspace internally


class ProxyConfig(BaseModel):
    """Global proxy configuration."""
    log_level: str = "INFO"
    timeout: float = 30.0


class Config(BaseModel):
    """Main configuration class."""
    proxy: ProxyConfig = Field(default_factory=ProxyConfig)
    lsp: Dict[str, LSPServerConfig] = Field(default_factory=dict)
    
    @classmethod
    def from_toml(cls, path: Path) -> "Config":
        """Load configuration from TOML file."""
        with open(path, "rb") as f:
            data = tomllib.load(f)
        
        # Parse proxy config
        proxy_config = ProxyConfig(**data.get("proxy", {}))
        
        # Parse LSP servers
        lsp_servers = {}
        if "lsp" in data:
            for server_id, server_data in data["lsp"].items():
                # Extract required fields explicitly
                name = server_data.get("name", f"{server_id} LSP")
                languages = server_data.get("languages", [])
                lsp_servers[server_id] = LSPServerConfig(
                    name=name,
                    languages=languages,
                    **{k: v for k, v in server_data.items() if k not in ["name", "languages"]}
                )
        
        return cls(proxy=proxy_config, lsp=lsp_servers)