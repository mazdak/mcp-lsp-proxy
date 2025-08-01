# MCP-LSP Proxy

A Model Context Protocol (MCP) server that proxies multiple Language Server Protocol (LSP) servers, making code intelligence features accessible to AI assistants.

**Requirements**: Python 3.11+

## Features

- **Multi-LSP Support**: Connect to multiple LSP servers simultaneously
- **Automatic Language Detection**: Routes requests to appropriate LSP based on file extension
- **Core LSP Features**:
  - Go to Definition
  - Find References
  - Hover Information
  - Diagnostics (errors/warnings)
  - Document Symbols
  - Document Formatting
- **TOML Configuration**: Simple configuration format
- **Async Architecture**: Efficient handling of multiple concurrent requests

## Installation

Using uv (recommended):

```bash
# Install in development mode
uv sync --extra dev

# Or install globally
uv tool install mcp-lsp-proxy
```

Using pip:

```bash
pip install mcp-lsp-proxy
```

## Configuration

Create a `mcp-lsp-config.toml` file:

```toml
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

# TypeScript/JavaScript LSP
[lsp.typescript]
name = "TypeScript LSP"
command = ["typescript-language-server", "--stdio"]
languages = ["typescript", "javascript", "ts", "js", "tsx", "jsx"]

# Go LSP (gopls)
[lsp.go]
name = "gopls"
command = ["gopls"]
languages = ["go"]
# Optional: additional arguments
# args = ["-remote=auto"]
# Optional: environment variables  
# env = { GOPROXY = "https://proxy.golang.org" }

# Add more LSP servers as needed
```

### Advanced Configuration

Each LSP server configuration supports:
- `command`: The command to run the LSP server
- `languages`: List of language identifiers or file extensions
- `workspace_folders`: Optional list of workspace folders
- `initialization_options`: LSP-specific initialization options
- `args`: Additional command line arguments
- `env`: Environment variables to set

Example with all options:
```toml
[lsp.go]
name = "gopls"
command = ["gopls", "serve"]
languages = ["go"]
args = ["-remote=auto", "-logfile=/tmp/gopls.log"]
env = { GOPROXY = "https://proxy.golang.org" }
workspace_folders = ["/path/to/go/project"]
```

To create a default configuration:

```bash
mcp-lsp-proxy --init
```

## Usage

### Standalone Server

```bash
# Run with default config
mcp-lsp-proxy

# Run with custom config
mcp-lsp-proxy --config /path/to/config.toml
```

### With Claude Desktop

Add to your Claude Desktop configuration (`~/Library/Application Support/Claude/claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "lsp-proxy": {
      "command": "mcp-lsp-proxy",
      "args": ["--config", "/path/to/mcp-lsp-config.toml"]
    }
  }
}
```

## Available Tools

### `goto_definition`
Navigate to the definition of a symbol.

**Parameters:**
- `uri`: File URI (e.g., `file:///path/to/file.py`)
- `line`: Line number (0-indexed)
- `character`: Character position (0-indexed)

**Example output:**
```
Definition(s) found:
  → utils.py:25:5
```

### `find_references`
Find all references to a symbol.

**Parameters:**
- `uri`: File URI
- `line`: Line number (0-indexed)
- `character`: Character position (0-indexed)
- `include_declaration`: Include the declaration in results (default: true)

**Example output:**
```
Found 5 reference(s) in 3 file(s):

main.py:
  Line 15, Col 8
  Line 42, Col 12

utils.py:
  Line 25, Col 5

tests/test_main.py:
  Line 10, Col 16
  Line 35, Col 20
```

### `get_hover`
Get hover information (type info, documentation) at a position.

**Parameters:**
- `uri`: File URI
- `line`: Line number (0-indexed)
- `character`: Character position (0-indexed)

**Example output:**
```python
def process_data(items: List[Dict[str, Any]]) -> DataFrame

Process a list of items and return a pandas DataFrame.

Parameters:
- items: List of dictionaries containing item data

Returns:
- DataFrame with processed results
```

> **Design Note**: While hover is primarily designed for interactive IDE experiences, it provides valuable type signatures and documentation that help AI assistants understand code context better than just reading the source.

### `get_diagnostics`
Get diagnostics (errors, warnings) for a file or workspace.

**Parameters:**
- `uri`: File URI (optional, omit for all files)

**Example output:**
```
Errors (2):
  main.py:15:10 - Undefined variable 'x' [pylsp]
  utils.py:8:1 - Missing return statement [pylsp]

Warnings (1):
  config.py:20:5 - Unused import 'os' [pylsp]
```

### `get_document_symbols`
Get symbols (functions, classes, etc.) in a document.

**Parameters:**
- `uri`: File URI

**Example output:**
```
Document symbols:
• MyClass (Class)
  • __init__ (Method)
  • process (Method)
  • validate (Method)
• helper_function (Function)
• CONSTANTS (Variable)
```

### `format_document`
Format an entire document.

**Parameters:**
- `uri`: File URI
- `tab_size`: Tab size (default: 4)
- `insert_spaces`: Use spaces instead of tabs (default: true)

## Language Server Setup

Before using the proxy, you need to install the language servers you want to use:

### Python (pylsp)
```bash
pip install python-lsp-server[all]
```

### TypeScript/JavaScript
```bash
npm install -g typescript typescript-language-server
```

### Rust (rust-analyzer)
```bash
rustup component add rust-analyzer
```

### Go (gopls)
```bash
go install golang.org/x/tools/gopls@latest
```

### Java
Download the Java Language Server from [Eclipse JDT.LS](https://github.com/eclipse/eclipse.jdt.ls)

## Development

### Setup

```bash
# Clone the repository
git clone https://github.com/yourusername/mcp-lsp-proxy
cd mcp-lsp-proxy

# Install with dev dependencies
uv sync --extra dev
```

### Running Tests

```bash
# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=mcp_lsp_proxy

# Run specific test file
uv run pytest tests/test_server.py
```

### Code Quality

```bash
# Format code
uv run ruff format .

# Lint
uv run ruff check --fix .

# Type checking
uv run mypy .
```

## Architecture

The MCP-LSP Proxy acts as a bridge between AI assistants using the Model Context Protocol (MCP) and language servers implementing the Language Server Protocol (LSP). It multiplexes multiple LSP servers through a single MCP interface.

```
┌─────────────────┐         ┌──────────────────┐         ┌──────────────┐
│   AI Assistant  │◄────────┤  MCP-LSP Proxy   ├────────►│ LSP Servers  │
│  (MCP Client)   │  MCP    │                  │  LSP    │              │
└─────────────────┘         └──────────────────┘         └──────────────┘
```

### Core Components

1. **MCPLSPServer** (`server.py`) - Main server that exposes LSP functionality as MCP tools
   - MCP tool registration and handling
   - Request routing based on file extensions
   - Document lifecycle management

2. **LSPConnection** (`lsp_connection.py`) - Manages individual LSP connections
   - Subprocess lifecycle management
   - Request/response correlation
   - Automatic restart on failure

3. **LSPProtocol** (`lsp_protocol.py`) - Implements the LSP wire protocol
   - Message framing (Content-Length headers)
   - JSON-RPC 2.0 encoding/decoding
   - Buffered reading for efficiency

4. **Configuration** (`config.py`) - TOML-based configuration with validation

### Performance Optimizations

- **Pre-computed language mapping**: O(1) lookup for file extension to LSP server
- **Connection reuse**: Persistent LSP connections across requests
- **Async I/O**: Efficient handling of multiple concurrent requests

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch
3. Add tests for new functionality
4. Ensure all tests pass
5. Submit a pull request

## Known Limitations

### Language Server Specific

- **gopls (Go LSP)**: May return "no views" error in certain configurations. This is a known limitation of gopls when used outside traditional editor workflows. Ensure your Go workspace has proper module structure with a `go.mod` file. Real projects with proper Go module structure work fine.

### Feature Limitations  

- **Limited LSP Features**: Not all LSP features are exposed as MCP tools yet. Currently missing:
  - Code actions (refactorings, fixes)
  - Rename symbol across files
  - Workspace symbol search
  - Code completion (less useful for AI assistants)
  
- **Document Lifecycle**: Currently implements basic `textDocument/didOpen` but not:
  - `textDocument/didChange` - Live document edits
  - `textDocument/didClose` - Document cleanup
  - This means LSPs see a snapshot of files at open time, not live edits

- **File Monitoring**: The proxy doesn't actively monitor file changes. Document updates are checked when the file is accessed again.

### Performance Considerations

While the architecture includes TODOs for caching and connection pooling, these may not be necessary:
- LSP servers already cache internally
- One connection per language is typically sufficient
- Most operations are fast enough without additional caching

## Troubleshooting

### LSP server not starting
- Check that the LSP command is in your PATH
- Verify the command works when run manually: `pylsp --stdio`
- Check logs with `log_level = "DEBUG"` in configuration

### No results returned
- Ensure the file exists and is accessible
- Some LSPs require the file to be saved to disk
- Check that the file extension matches the configured languages

### Timeout errors
- Increase the timeout in configuration:
  ```toml
  [proxy]
  timeout = 60.0  # seconds
  ```

### Tips and Best Practices

1. **File URIs**: Always use proper file URIs (e.g., `file:///absolute/path/to/file.py`)
2. **0-indexed positions**: Line and character positions are 0-indexed, matching LSP specification
3. **Multiple LSPs**: You can configure multiple LSP servers for the same language; the proxy will use the last one defined
4. **Workspace folders**: Configure workspace folders in the TOML for project-aware features
5. **Performance**: The proxy maintains persistent connections to LSP servers for better performance

## Supported Language Servers

Tested and working:
- **Python**: `pylsp` (Python LSP Server)
- **TypeScript/JavaScript**: `typescript-language-server`
- **Rust**: `rust-analyzer`

Partially working:
- **Go**: `gopls` (see limitations above)

## License

MIT License - see LICENSE file for details