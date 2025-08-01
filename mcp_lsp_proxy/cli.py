"""CLI entry point for MCP-LSP proxy with MultiLSP backend."""

import asyncio
import argparse
import logging
import sys
from pathlib import Path

from .config import Config
from .server import MCPMultiLSPServer


def setup_logging(level: str) -> None:
    """Set up logging."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )


async def async_main(args) -> None:
    """Async main function."""
    # Load configuration
    config_path = Path(args.config)

    if args.init:
        # Create default config
        create_default_config(config_path)
        return

    if not config_path.exists():
        print(f"Configuration file not found: {config_path}")
        print("Run with --init to create a default configuration")
        sys.exit(1)

    try:
        config = Config.from_toml(config_path)
    except Exception as e:
        print(f"Error loading configuration: {e}")
        sys.exit(1)

    # Set up logging
    setup_logging(config.proxy.log_level)

    # Create and run server
    server = MCPMultiLSPServer(config)
    
    try:
        await server.run()
    except KeyboardInterrupt:
        logging.info("Server stopped by user")
    except Exception as e:
        logging.error(f"Server error: {e}")
        sys.exit(1)


def create_default_config(path: Path) -> None:
    """Create a default configuration file."""
    config_content = '''# MCP-LSP Proxy Configuration (MultiLSP backend)

[proxy]
log_level = "INFO"
timeout = 30.0

# Python Language Server
[lsp.python]
name = "Python LSP"
languages = ["python", "py"]

# TypeScript/JavaScript Language Server
[lsp.typescript]
name = "TypeScript LSP"
languages = ["typescript", "javascript", "ts", "js", "tsx", "jsx"]

# Go Language Server
[lsp.go]
name = "Go LSP"
languages = ["go"]

# Rust Language Server
[lsp.rust]
name = "Rust LSP"
languages = ["rust", "rs"]

# Java Language Server
[lsp.java]
name = "Java LSP"
languages = ["java"]

# C# Language Server
[lsp.csharp]
name = "C# LSP"
languages = ["cs"]

# Ruby Language Server
[lsp.ruby]
name = "Ruby LSP"
languages = ["rb", "ruby"]

# Add more language servers as needed
'''
    
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(config_content)
    print(f"Created default configuration at: {path}")


def main() -> None:
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="MCP-LSP Proxy Server with MultiLSP backend",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  mcp-lsp-proxy                    # Run with default config
  mcp-lsp-proxy --init             # Create default configuration
  mcp-lsp-proxy --config my.toml   # Use custom config file
        """,
    )

    parser.add_argument(
        "--config",
        type=str,
        default="mcp-lsp-config.toml",
        help="Path to configuration file (default: mcp-lsp-config.toml)",
    )
    parser.add_argument(
        "--init",
        action="store_true",
        help="Create a default configuration file and exit",
    )

    args = parser.parse_args()

    # Run async main
    try:
        asyncio.run(async_main(args))
    except KeyboardInterrupt:
        pass  # Exit cleanly
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()