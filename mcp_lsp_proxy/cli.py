"""CLI entry point for MCP-LSP proxy."""

import asyncio
import argparse
import logging
import sys
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

from .config import ProxyConfig, create_default_config
from .server import MCPLSPServer

console = Console()


def setup_logging(level: str):
    """Set up logging with rich handler."""
    logging.basicConfig(
        level=level,
        format="%(message)s",
        handlers=[RichHandler(console=console, rich_tracebacks=True)],
    )


async def async_main(args):
    """Async main function."""
    # Load configuration
    config_path = Path(args.config)

    if not config_path.exists():
        console.print(f"[red]Configuration file not found: {config_path}[/red]")

        if args.init:
            # Create default config
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(create_default_config())
            console.print(f"[green]Created default configuration at: {config_path}[/green]")
            console.print("Please edit the configuration and run again.")
            return
        else:
            console.print("Use --init to create a default configuration.")
            sys.exit(1)

    try:
        config = ProxyConfig.from_toml(config_path)
    except Exception as e:
        console.print(f"[red]Failed to load configuration: {e}[/red]")
        sys.exit(1)

    # Set up logging
    setup_logging(config.log_level)

    # Create and run server
    server = MCPLSPServer(config)

    try:
        console.print("[green]Starting MCP-LSP proxy server...[/green]")
        await server.run()
    except KeyboardInterrupt:
        console.print("\n[yellow]Shutting down...[/yellow]")
    except Exception as e:
        console.print(f"[red]Server error: {e}[/red]")
        logging.exception("Server error")
    finally:
        await server.shutdown()
        console.print("[green]Server stopped.[/green]")


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="MCP-LSP Proxy: Bridge Language Server Protocol to Model Context Protocol"
    )
    parser.add_argument(
        "--config",
        "-c",
        type=str,
        default="mcp-lsp-config.toml",
        help="Path to configuration file (default: mcp-lsp-config.toml)",
    )
    parser.add_argument("--init", action="store_true", help="Create a default configuration file")

    args = parser.parse_args()

    # Run async main
    try:
        asyncio.run(async_main(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
