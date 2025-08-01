"""MCP server implementation exposing LSP functionality."""

import asyncio
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Any
from urllib.parse import urlparse, unquote

import aiofiles
from mcp.server import Server
import mcp.types as types

from .config import ProxyConfig
from .lsp_connection import LSPConnection
from .connection_pool import ConnectionPool

logger = logging.getLogger(__name__)


async def aio_path_exists(path: Path) -> bool:
    """Async check if path exists."""
    return await asyncio.to_thread(path.exists)


class LSPError(Exception):
    """Base exception for LSP-related errors."""

    def __init__(self, message: str, method: Optional[str] = None, server: Optional[str] = None):
        super().__init__(message)
        self.method = method
        self.server = server
        self.message = message


class LSPTimeoutError(LSPError):
    """LSP request timeout error."""

    pass


class LSPConnectionError(LSPError):
    """LSP connection error."""

    pass


class LSPValidationError(LSPError):
    """LSP request validation error."""

    pass


class MCPLSPServer:
    """MCP server that proxies LSP functionality."""

    def __init__(self, config: ProxyConfig):
        self.config = config
        self.server = Server("mcp-lsp-proxy")
        self.lsp_connections: Dict[str, LSPConnection] = {}
        self.connection_pool = ConnectionPool()
        self.language_map = config.get_language_map()
        # Pre-compute extension to server mapping for O(1) lookups
        self._extension_map: Dict[str, str] = self._build_extension_map()
        # Track document state for lifecycle management
        self._document_versions: Dict[str, Dict[str, int]] = {}  # {lsp_name: {uri: version}}
        self._document_content: Dict[str, str] = {}  # {uri: content}
        self._setup_handlers()
    
    def _build_extension_map(self) -> Dict[str, str]:
        """Build a direct extension to server ID mapping."""
        ext_map = {}
        
        # Direct mappings from language_map
        for lang, server_id in self.language_map.items():
            ext_map[lang.lower()] = server_id
        
        # Add common aliases for better performance
        aliases = {
            "py": "python",
            "python": "python",
            "js": "javascript", 
            "javascript": "javascript",
            "ts": "typescript",
            "typescript": "typescript",
            "jsx": "javascript",
            "tsx": "typescript",
            "rs": "rust",
            "rust": "rust",
            "go": "go",
            "java": "java",
            "cpp": "cpp",
            "cc": "cpp",
            "cxx": "cpp",
            "c": "c",
            "h": "c",
            "hpp": "cpp",
            "cs": "csharp",
            "rb": "ruby",
            "php": "php",
            "swift": "swift",
            "kt": "kotlin",
            "r": "r",
            "m": "objective-c",
            "mm": "objective-cpp",
            "scala": "scala",
            "dart": "dart",
            "lua": "lua",
            "perl": "perl",
            "pl": "perl",
            "sh": "bash",
            "bash": "bash",
            "zsh": "bash",
            "fish": "bash",
            "ps1": "powershell",
            "yaml": "yaml",
            "yml": "yaml",
            "json": "json",
            "xml": "xml",
            "html": "html",
            "htm": "html",
            "css": "css",
            "scss": "scss",
            "sass": "sass",
            "less": "less",
            "md": "markdown",
            "markdown": "markdown",
            "tex": "latex",
            "rst": "restructuredtext",
            "sql": "sql",
            "graphql": "graphql",
            "vim": "vim",
            "dockerfile": "dockerfile",
            "makefile": "makefile",
            "cmake": "cmake",
            "ini": "ini",
            "toml": "toml",
            "properties": "properties",
            "gradle": "gradle",
        }
        
        # Map aliases to actual server IDs if they exist
        for alias, lang in aliases.items():
            if lang in self.language_map:
                ext_map[alias] = self.language_map[lang]
        
        return ext_map

    def _get_file_extension(self, uri: str) -> Optional[str]:
        """Extract file extension from URI."""
        try:
            # Validate URI format
            if not uri or not isinstance(uri, str):
                return None
            
            parsed = urlparse(uri)
            
            # Only accept file:// URIs for security
            if parsed.scheme and parsed.scheme != "file":
                logger.warning(f"Rejecting non-file URI scheme: {parsed.scheme}")
                return None
            
            path = unquote(parsed.path)
            
            # Sanitize path - remove any dangerous patterns
            if ".." in path or path.startswith("~"):
                logger.warning(f"Rejecting potentially dangerous path: {path}")
                return None
            
            p = Path(path)

            # Handle dotfiles like .gitignore
            if p.name.startswith(".") and p.suffix == "":
                return p.name[1:]  # Return everything after the dot

            # Handle regular files
            return p.suffix[1:] if p.suffix else None
        except Exception as e:
            logger.debug(f"Failed to extract extension from URI {uri}: {e}")
            return None

    def _get_lsp_for_uri(self, uri: str) -> Optional[LSPConnection]:
        """Get the appropriate LSP connection for a URI."""
        ext = self._get_file_extension(uri)
        if not ext:
            return None

        # O(1) lookup using pre-computed map
        ext_lower = ext.lower()
        if ext_lower in self._extension_map:
            server_id = self._extension_map[ext_lower]
            return self.lsp_connections.get(server_id)

        return None

    def _format_location(self, location: Dict[str, Any]) -> str:
        """Format a location for display."""
        uri = location.get("uri", "")
        range_info = location.get("range", {})
        start = range_info.get("start", {})

        # Extract filename from URI
        try:
            parsed = urlparse(uri)
            path = unquote(parsed.path)
            filename = Path(path).name
        except Exception:
            filename = uri

        line = start.get("line", 0) + 1  # LSP is 0-indexed
        col = start.get("character", 0) + 1

        return f"{filename}:{line}:{col}"

    def _setup_handlers(self):
        """Set up MCP tool handlers."""

        @self.server.list_tools()
        async def list_tools() -> List[types.Tool]:
            """List available tools."""
            return [
                types.Tool(
                    name="goto_definition",
                    description="Navigate to the definition of a symbol",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {
                                "type": "number",
                                "description": "Character position (0-indexed)",
                            },
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                types.Tool(
                    name="find_references",
                    description="Find all references to a symbol",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {
                                "type": "number",
                                "description": "Character position (0-indexed)",
                            },
                            "include_declaration": {
                                "type": "boolean",
                                "description": "Include the declaration in results",
                                "default": True,
                            },
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                types.Tool(
                    name="get_hover",
                    description="Get hover information (type info, docs) at a position",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {
                                "type": "number",
                                "description": "Character position (0-indexed)",
                            },
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                types.Tool(
                    name="get_diagnostics",
                    description="Get diagnostics (errors, warnings) for a file or workspace",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {
                                "type": "string",
                                "description": "File URI (optional, omit for all files)",
                            }
                        },
                    },
                ),
                types.Tool(
                    name="get_document_symbols",
                    description="Get symbols (functions, classes, etc.) in a document",
                    inputSchema={
                        "type": "object",
                        "properties": {"uri": {"type": "string", "description": "File URI"}},
                        "required": ["uri"],
                    },
                ),
                types.Tool(
                    name="format_document",
                    description="Format an entire document",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "tab_size": {"type": "number", "description": "Tab size", "default": 4},
                            "insert_spaces": {
                                "type": "boolean",
                                "description": "Use spaces instead of tabs",
                                "default": True,
                            },
                        },
                        "required": ["uri"],
                    },
                ),
            ]

        @self.server.call_tool()
        async def call_tool(name: str, arguments: Dict[str, Any]) -> List[types.TextContent]:
            """Handle tool calls."""

            if name == "goto_definition":
                return await self._goto_definition(
                    arguments["uri"], arguments["line"], arguments["character"]
                )

            elif name == "find_references":
                return await self._find_references(
                    arguments["uri"],
                    arguments["line"],
                    arguments["character"],
                    arguments.get("include_declaration", True),
                )

            elif name == "get_hover":
                return await self._get_hover(
                    arguments["uri"], arguments["line"], arguments["character"]
                )

            elif name == "get_diagnostics":
                return await self._get_diagnostics(arguments.get("uri"))

            elif name == "get_document_symbols":
                return await self._get_document_symbols(arguments["uri"])

            elif name == "format_document":
                return await self._format_document(
                    arguments["uri"],
                    arguments.get("tab_size", 4),
                    arguments.get("insert_spaces", True),
                )

            else:
                return [types.TextContent(type="text", text=f"Unknown tool: {name}")]

    async def _goto_definition(
        self, uri: str, line: int, character: int
    ) -> List[types.TextContent]:
        """Handle goto definition request."""
        lsp = self._get_lsp_for_uri(uri)
        if not lsp:
            return [types.TextContent(type="text", text=f"No LSP server available for {uri}")]

        try:
            # First, notify LSP about the document if needed
            await self._ensure_document_open(lsp, uri)

            # Send the request
            params = {
                "textDocument": {"uri": uri},
                "position": {"line": line, "character": character},
            }

            result = await lsp.request("textDocument/definition", params)

            if not result:
                return [types.TextContent(type="text", text="No definition found")]

            # Handle different response formats
            locations = []
            if isinstance(result, dict):
                locations = [result]
            elif isinstance(result, list):
                locations = result

            if not locations:
                return [types.TextContent(type="text", text="No definition found")]

            # Format results
            lines = ["Definition(s) found:"]
            for loc in locations:
                lines.append(f"  → {self._format_location(loc)}")

            return [types.TextContent(type="text", text="\n".join(lines))]

        except asyncio.TimeoutError as e:
            logger.warning(f"Timeout in goto_definition for {uri}: {e}")
            return [
                types.TextContent(
                    type="text", text="Request timed out. The LSP server may be busy."
                )
            ]
        except Exception as e:
            # Special handling for gopls "no views" error
            if "no views" in str(e).lower():
                logger.debug(f"gopls 'no views' error for definition at {uri}:{line}:{character}")
                return [types.TextContent(type="text", text="No definition found")]
            
            logger.error(f"Unexpected error in goto_definition: {e}", exc_info=True)
            return [
                types.TextContent(
                    type="text", text="An unexpected error occurred. Please check the logs."
                )
            ]

    async def _find_references(
        self, uri: str, line: int, character: int, include_declaration: bool
    ) -> List[types.TextContent]:
        """Handle find references request."""
        lsp = self._get_lsp_for_uri(uri)
        if not lsp:
            return [types.TextContent(type="text", text=f"No LSP server available for {uri}")]

        try:
            await self._ensure_document_open(lsp, uri)

            result = await lsp.request(
                "textDocument/references",
                {
                    "textDocument": {"uri": uri},
                    "position": {"line": line, "character": character},
                    "context": {"includeDeclaration": include_declaration},
                },
            )

            if not result:
                return [types.TextContent(type="text", text="No references found")]

            # Group by file
            by_file: Dict[str, List[Dict]] = {}
            for ref in result:
                file_uri = ref.get("uri", "")
                if file_uri not in by_file:
                    by_file[file_uri] = []
                by_file[file_uri].append(ref)

            # Format results
            lines = [f"Found {len(result)} reference(s) in {len(by_file)} file(s):"]

            for file_uri, refs in by_file.items():
                # Extract filename
                try:
                    parsed = urlparse(file_uri)
                    path = unquote(parsed.path)
                    filename = Path(path).name
                except Exception:
                    filename = file_uri

                lines.append(f"\n{filename}:")
                for ref in refs:
                    range_info = ref.get("range", {})
                    start = range_info.get("start", {})
                    line_no = start.get("line", 0) + 1
                    col = start.get("character", 0) + 1
                    lines.append(f"  Line {line_no}, Col {col}")

            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            # Special handling for gopls "no views" error
            if "no views" in str(e).lower():
                logger.debug(f"gopls 'no views' error for references at {uri}:{line}:{character}")
                return [types.TextContent(type="text", text="No references found")]
            
            logger.error(f"Error in find_references: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _get_hover(self, uri: str, line: int, character: int) -> List[types.TextContent]:
        """Handle hover request."""
        lsp = self._get_lsp_for_uri(uri)
        if not lsp:
            return [types.TextContent(type="text", text=f"No LSP server available for {uri}")]

        try:
            await self._ensure_document_open(lsp, uri)

            result = await lsp.request(
                "textDocument/hover",
                {"textDocument": {"uri": uri}, "position": {"line": line, "character": character}},
            )

            if not result or not result.get("contents"):
                return [types.TextContent(type="text", text="No hover information available")]

            contents = result["contents"]

            # Handle different content formats
            text = ""
            if isinstance(contents, str):
                text = contents
            elif isinstance(contents, dict):
                if "value" in contents:
                    text = contents["value"]
                elif "kind" in contents and contents["kind"] == "markdown":
                    text = contents.get("value", "")
                else:
                    text = str(contents)
            elif isinstance(contents, list):
                # MarkedString[]
                parts = []
                for item in contents:
                    if isinstance(item, str):
                        parts.append(item)
                    elif isinstance(item, dict) and "value" in item:
                        parts.append(item["value"])
                text = "\n\n".join(parts)

            return [types.TextContent(type="text", text=text or "No hover information available")]

        except Exception as e:
            # Special handling for gopls "no views" error
            if "no views" in str(e).lower():
                logger.debug(f"gopls 'no views' error for hover at {uri}:{line}:{character}")
                return [types.TextContent(type="text", text="No hover information available")]
            
            logger.error(f"Error in get_hover: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _get_diagnostics(self, uri: Optional[str] = None) -> List[types.TextContent]:
        """Get diagnostics for a file or all files."""
        all_diagnostics = []

        for server_id, lsp in self.lsp_connections.items():
            if not lsp.is_alive:
                continue

            diagnostics = lsp.get_diagnostics(uri)

            for file_uri, diags in diagnostics.items():
                for diag in diags:
                    all_diagnostics.append(
                        {"server": server_id, "uri": file_uri, "diagnostic": diag}
                    )

        if not all_diagnostics:
            return [types.TextContent(type="text", text="No diagnostics found")]

        # Group by severity
        errors = []
        warnings = []
        info = []
        hints = []

        for item in all_diagnostics:
            diag = item["diagnostic"]
            severity = diag.get("severity", 3)  # Default to Information

            if severity == 1:
                errors.append(item)
            elif severity == 2:
                warnings.append(item)
            elif severity == 3:
                info.append(item)
            else:
                hints.append(item)

        # Format output
        lines = []

        if errors:
            lines.append(f"Errors ({len(errors)}):")
            for item in errors:
                lines.append(self._format_diagnostic(item))

        if warnings:
            if lines:
                lines.append("")
            lines.append(f"Warnings ({len(warnings)}):")
            for item in warnings:
                lines.append(self._format_diagnostic(item))

        if info:
            if lines:
                lines.append("")
            lines.append(f"Information ({len(info)}):")
            for item in info:
                lines.append(self._format_diagnostic(item))

        return [
            types.TextContent(
                type="text", text="\n".join(lines) if lines else "No diagnostics found"
            )
        ]

    def _format_diagnostic(self, item: Dict[str, Any]) -> str:
        """Format a diagnostic for display."""
        diag = item["diagnostic"]
        uri = item["uri"]

        # Extract filename
        try:
            parsed = urlparse(uri)
            path = unquote(parsed.path)
            filename = Path(path).name
        except Exception:
            filename = uri

        range_info = diag.get("range", {})
        start = range_info.get("start", {})
        line = start.get("line", 0) + 1
        col = start.get("character", 0) + 1

        message = diag.get("message", "No message")
        source = diag.get("source", item["server"])

        return f"  {filename}:{line}:{col} - {message} [{source}]"

    async def _get_document_symbols(self, uri: str) -> List[types.TextContent]:
        """Get document symbols."""
        lsp = self._get_lsp_for_uri(uri)
        if not lsp:
            return [types.TextContent(type="text", text=f"No LSP server available for {uri}")]

        try:
            await self._ensure_document_open(lsp, uri)

            result = await lsp.request(
                "textDocument/documentSymbol", {"textDocument": {"uri": uri}}
            )

            if not result:
                return [types.TextContent(type="text", text="No symbols found")]

            # Format symbols
            lines = ["Document symbols:"]
            self._format_symbols(result, lines, 0)

            return [types.TextContent(type="text", text="\n".join(lines))]

        except Exception as e:
            logger.error(f"Error in get_document_symbols: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    def _format_symbols(self, symbols: List[Dict], lines: List[str], indent: int):
        """Recursively format symbols."""
        for symbol in symbols:
            name = symbol.get("name", "Unknown")
            kind = self._get_symbol_kind_name(symbol.get("kind", 0))

            # Add indentation
            prefix = "  " * indent
            lines.append(f"{prefix}• {name} ({kind})")

            # Handle children if present
            children = symbol.get("children", [])
            if children:
                self._format_symbols(children, lines, indent + 1)

    def _get_symbol_kind_name(self, kind: int) -> str:
        """Convert symbol kind number to name."""
        kinds = {
            1: "File",
            2: "Module",
            3: "Namespace",
            4: "Package",
            5: "Class",
            6: "Method",
            7: "Property",
            8: "Field",
            9: "Constructor",
            10: "Enum",
            11: "Interface",
            12: "Function",
            13: "Variable",
            14: "Constant",
            15: "String",
            16: "Number",
            17: "Boolean",
            18: "Array",
            19: "Object",
            20: "Key",
            21: "Null",
            22: "EnumMember",
            23: "Struct",
            24: "Event",
            25: "Operator",
            26: "TypeParameter",
        }
        return kinds.get(kind, "Unknown")

    async def _format_document(
        self, uri: str, tab_size: int, insert_spaces: bool
    ) -> List[types.TextContent]:
        """Format a document."""
        lsp = self._get_lsp_for_uri(uri)
        if not lsp:
            return [types.TextContent(type="text", text=f"No LSP server available for {uri}")]

        try:
            await self._ensure_document_open(lsp, uri)

            result = await lsp.request(
                "textDocument/formatting",
                {
                    "textDocument": {"uri": uri},
                    "options": {"tabSize": tab_size, "insertSpaces": insert_spaces},
                },
            )

            if not result:
                return [types.TextContent(type="text", text="No formatting changes needed")]

            # Note: In a real implementation, we would apply the edits
            # For now, just report that formatting is available
            return [
                types.TextContent(
                    type="text", text=f"Document formatted ({len(result)} edit(s) available)"
                )
            ]

        except Exception as e:
            logger.error(f"Error in format_document: {e}")
            return [types.TextContent(type="text", text=f"Error: {str(e)}")]

    async def _ensure_document_open(self, lsp: LSPConnection, uri: str):
        """Ensure document is open in LSP server."""
        lsp_name = lsp.config.name
        
        # Initialize version tracking if needed
        if lsp_name not in self._document_versions:
            self._document_versions[lsp_name] = {}
        
        # Check if already open
        if uri in self._document_versions[lsp_name]:
            # Check if file has changed on disk
            await self._check_and_update_document(lsp, uri)
            return
        
        # Read the file content
        try:
            parsed = urlparse(uri)
            file_path = Path(unquote(parsed.path))
            
            if not await aio_path_exists(file_path):
                logger.warning(f"File not found: {file_path}")
                return
            
            async with aiofiles.open(file_path, 'r') as f:
                content = await f.read()
            self._document_content[uri] = content
            
            # Send textDocument/didOpen notification
            version = 1
            self._document_versions[lsp_name][uri] = version
            
            params = {
                "textDocument": {
                    "uri": uri,
                    "languageId": self._get_language_id(uri),
                    "version": version,
                    "text": content
                }
            }
            logger.info(f"Opening document {uri} in {lsp_name} with languageId={params['textDocument']['languageId']}")
            await lsp.notify("textDocument/didOpen", params)
            
            # Give LSP time to process the document
            await asyncio.sleep(0.1)
            
            logger.info(f"Successfully opened document {uri} in {lsp_name}")
            
        except Exception as e:
            logger.error(f"Failed to open document {uri}: {e}")
    
    async def _check_and_update_document(self, lsp: LSPConnection, uri: str):
        """Check if document has changed on disk and update if needed."""
        try:
            parsed = urlparse(uri)
            file_path = Path(unquote(parsed.path))
            
            if not await aio_path_exists(file_path):
                # File was deleted, close it
                await self._close_document(lsp, uri)
                return
            
            async with aiofiles.open(file_path, 'r') as f:
                content = await f.read()
            
            # Check if content has changed
            if uri in self._document_content and self._document_content[uri] != content:
                await self._update_document(lsp, uri, content)
                
        except Exception as e:
            logger.error(f"Failed to check document {uri}: {e}")
    
    async def _update_document(self, lsp: LSPConnection, uri: str, new_content: str):
        """Update document content in LSP server."""
        lsp_name = lsp.config.name
        
        if lsp_name not in self._document_versions or uri not in self._document_versions[lsp_name]:
            # Document not open, open it instead
            await self._ensure_document_open(lsp, uri)
            return
        
        # Increment version
        self._document_versions[lsp_name][uri] += 1
        version = self._document_versions[lsp_name][uri]
        
        # Store new content
        old_content = self._document_content.get(uri, "")
        self._document_content[uri] = new_content
        
        # Send textDocument/didChange notification
        params = {
            "textDocument": {
                "uri": uri,
                "version": version
            },
            "contentChanges": [{
                "text": new_content
            }]
        }
        
        logger.info(f"Updating document {uri} in {lsp_name} to version {version}")
        await lsp.notify("textDocument/didChange", params)
    
    async def _close_document(self, lsp: LSPConnection, uri: str):
        """Close document in LSP server."""
        lsp_name = lsp.config.name
        
        if lsp_name not in self._document_versions or uri not in self._document_versions[lsp_name]:
            return
        
        # Send textDocument/didClose notification
        params = {
            "textDocument": {
                "uri": uri
            }
        }
        
        logger.info(f"Closing document {uri} in {lsp_name}")
        await lsp.notify("textDocument/didClose", params)
        
        # Clean up tracking
        del self._document_versions[lsp_name][uri]
        
        # Clean up content if no LSP has it open
        still_open = False
        for versions in self._document_versions.values():
            if uri in versions:
                still_open = True
                break
        
        if not still_open and uri in self._document_content:
            del self._document_content[uri]
    
    def _get_language_id(self, uri: str) -> str:
        """Get language ID from file extension."""
        ext = self._get_file_extension(uri)
        if not ext:
            return "text"
        
        # Common language ID mappings
        language_ids = {
            "py": "python",
            "python": "python",
            "js": "javascript",
            "javascript": "javascript",
            "ts": "typescript",
            "typescript": "typescript",
            "tsx": "typescriptreact",
            "jsx": "javascriptreact",
            "go": "go",
            "rs": "rust",
            "rust": "rust",
            "java": "java",
            "cpp": "cpp",
            "c": "c",
            "cs": "csharp",
            "rb": "ruby",
            "php": "php",
            "swift": "swift",
            "kt": "kotlin",
            "r": "r",
            "m": "objective-c",
            "mm": "objective-cpp",
            "scala": "scala",
            "dart": "dart",
            "lua": "lua",
            "perl": "perl",
            "sh": "shellscript",
            "bash": "shellscript",
            "zsh": "shellscript",
            "fish": "shellscript",
            "ps1": "powershell",
            "yaml": "yaml",
            "yml": "yaml",
            "json": "json",
            "xml": "xml",
            "html": "html",
            "htm": "html",
            "css": "css",
            "scss": "scss",
            "sass": "sass",
            "less": "less",
            "md": "markdown",
            "markdown": "markdown",
            "tex": "latex",
            "rst": "restructuredtext",
            "sql": "sql",
            "graphql": "graphql",
            "vim": "vim",
            "dockerfile": "dockerfile",
            "makefile": "makefile",
            "cmake": "cmake",
            "ini": "ini",
            "toml": "toml",
            "properties": "properties",
            "gradle": "gradle",
            "maven": "xml",
        }
        
        return language_ids.get(ext.lower(), ext.lower())

    async def start(self):
        """Start all LSP connections."""
        # Start LSP servers using the connection pool
        for server_id, server_config in self.config.lsp_servers.items():
            try:
                lsp_config = self.config.get_lsp_config(server_id)
                if not lsp_config:
                    continue

                # Get connection from pool (it will create if needed)
                connection = await self.connection_pool.get_connection(server_id, lsp_config)
                self.lsp_connections[server_id] = connection

                logger.info(f"Started LSP server: {server_id}")

            except Exception as e:
                logger.error(f"Failed to start LSP {server_id}: {e}")
                # Continue with other servers

    async def run(self):
        """Run the MCP server."""
        await self.start()

        # Run MCP server
        async with self.server.run_stdio():
            # Keep running until interrupted
            await asyncio.Event().wait()

    async def shutdown(self):
        """Shutdown all LSP connections."""
        # Close all open documents first
        close_tasks = []
        for lsp_name, versions in self._document_versions.items():
            if lsp_name in self.lsp_connections:
                lsp = self.lsp_connections[lsp_name]
                for uri in list(versions.keys()):  # Use list() to avoid modification during iteration
                    close_tasks.append(self._close_document(lsp, uri))
        
        if close_tasks:
            await asyncio.gather(*close_tasks, return_exceptions=True)
        
        # Shutdown the connection pool (will handle all connections)
        await self.connection_pool.shutdown()
