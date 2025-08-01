"""
MCP-LSP Proxy Server using MultiLSP backend.

This module provides a Model Context Protocol (MCP) server that uses Microsoft's
MultiLSP library to provide Language Server Protocol (LSP) functionality.
"""

import asyncio
import logging
import os
from pathlib import Path
from typing import Dict, List, Optional, Any
from urllib.parse import urlparse, unquote

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import TextContent, Tool
from multilspy import LanguageServer
from multilspy.multilspy_config import MultilspyConfig
from multilspy.multilspy_logger import MultilspyLogger

from .config import Config


logger = logging.getLogger(__name__)


class WorkspaceManager:
    """Manages workspace detection and caching."""
    
    def __init__(self) -> None:
        self.workspace_cache: Dict[str, str] = {}
        self.workspace_markers = {
            "go": ["go.mod"],
            "python": ["pyproject.toml", "setup.py", "requirements.txt"],
            "typescript": ["package.json", "tsconfig.json"],
            "javascript": ["package.json"],
            "rust": ["Cargo.toml"],
            "java": ["pom.xml", "build.gradle"],
        }
    
    def find_workspace(self, file_uri: str, language: str) -> str:
        """Find the workspace root for a given file URI."""
        if file_uri in self.workspace_cache:
            return self.workspace_cache[file_uri]
        
        # Convert URI to path
        path = self._uri_to_path(file_uri)
        if not path:
            return os.getcwd()
        
        # Look for language-specific markers
        markers = self.workspace_markers.get(language, [])
        for parent in Path(path).parents:
            for marker in markers:
                if (parent / marker).exists():
                    workspace = str(parent)
                    self.workspace_cache[file_uri] = workspace
                    return workspace
        
        # Default to parent directory of the file
        workspace = str(Path(path).parent)
        self.workspace_cache[file_uri] = workspace
        return workspace
    
    def _uri_to_path(self, uri: str) -> Optional[str]:
        """Convert file:// URI to local path."""
        if not uri.startswith("file://"):
            return None
        
        parsed = urlparse(uri)
        path = unquote(parsed.path)
        
        # Handle Windows paths
        if parsed.netloc and os.name == 'nt':
            path = f"{parsed.netloc}{path}"
        
        return path


class MCPMultiLSPServer:
    """MCP server that proxies LSP requests using MultiLSP."""
    
    def __init__(self, config: Config):
        self.config = config
        self.server = Server("mcp-lsp-proxy")
        self.multilspy_logger = MultilspyLogger()
        self.workspace_manager = WorkspaceManager()
        
        # Cache of language servers by (language, workspace) tuple
        self.language_servers: Dict[tuple[str, str], LanguageServer] = {}
        
        # Map extensions to languages
        self.extension_map = self._build_extension_map()
        
        # Set up logging
        log_level = getattr(logging, config.proxy.log_level.upper())
        logging.basicConfig(level=log_level)
        
        # Register handlers
        self._register_handlers()
    
    def _build_extension_map(self) -> Dict[str, str]:
        """Build a map from file extensions to language identifiers."""
        ext_map = {}
        
        # MultiLSP language names
        language_mapping = {
            "python": "python",
            "py": "python",
            "typescript": "typescript",
            "ts": "typescript",
            "javascript": "javascript",
            "js": "javascript",
            "tsx": "typescript",
            "jsx": "javascript",
            "go": "go",
            "rust": "rust",
            "rs": "rust",
            "java": "java",
            "cs": "csharp",
            "rb": "ruby",
            "dart": "dart",
            "kt": "kotlin",
            "cpp": "cpp",
            "c": "c",
            "h": "c",
            "hpp": "cpp",
        }
        
        # Build extension map from config
        for server_id, server_config in self.config.lsp.items():
            for lang in server_config.languages:
                if lang in language_mapping:
                    ext_map[lang] = language_mapping[lang]
        
        return ext_map
    
    def _get_language_from_uri(self, uri: str) -> Optional[str]:
        """Determine language from file URI."""
        path = Path(uri)
        ext = path.suffix.lstrip(".")
        
        if not ext:
            ext = path.name  # Handle files like "Dockerfile"
        
        return self.extension_map.get(ext)
    
    async def _with_timeout(self, coro, operation_name: str):
        """Execute a coroutine with timeout from config."""
        try:
            return await asyncio.wait_for(coro, timeout=self.config.proxy.timeout)
        except asyncio.TimeoutError:
            logger.error(f"Timeout ({self.config.proxy.timeout}s) in {operation_name}")
            raise Exception(f"Operation timed out after {self.config.proxy.timeout} seconds")
    
    async def _get_language_server(self, uri: str) -> Optional[LanguageServer]:
        """Get or create a language server for the given file."""
        language = self._get_language_from_uri(uri)
        if not language:
            logger.warning(f"No language server configured for {uri}")
            return None
        
        workspace = self.workspace_manager.find_workspace(uri, language)
        cache_key = (language, workspace)
        
        if cache_key not in self.language_servers:
            try:
                # Create MultiLSP config
                config = MultilspyConfig.from_dict({
                    "code_language": language,
                })
                
                # Ensure PATH includes necessary directories
                import os
                current_path = os.environ.get('PATH', '')
                if '/opt/homebrew/bin' not in current_path:
                    os.environ['PATH'] = f"/opt/homebrew/bin:{current_path}"
                
                # Create language server
                lsp = LanguageServer.create(
                    config,
                    self.multilspy_logger,
                    workspace
                )
                
                self.language_servers[cache_key] = lsp
                logger.info(f"Created {language} language server for workspace {workspace}")
                
            except Exception as e:
                logger.error(f"Failed to create {language} language server: {e}")
                return None
        
        return self.language_servers[cache_key]
    
    def _uri_to_relative_path(self, uri: str, workspace: str) -> str:
        """Convert file:// URI to relative path from workspace."""
        path = self.workspace_manager._uri_to_path(uri)
        if not path:
            return uri
        
        try:
            return str(Path(path).relative_to(workspace))
        except ValueError:
            # Not relative to workspace
            return path
    
    def _format_location(self, location: Dict[str, Any]) -> str:
        """Format a location dict for display."""
        if 'relativePath' in location:
            path = location['relativePath']
        elif 'uri' in location:
            path = self.workspace_manager._uri_to_path(location['uri']) or location['uri']
        else:
            path = "unknown"
        
        if 'range' in location:
            start = location['range']['start']
            line = start['line'] + 1
            col = start['character'] + 1
            return f"{path}:{line}:{col}"
        
        return path
    
    def _register_handlers(self) -> None:
        """Register MCP handlers."""
        
        @self.server.list_tools()
        async def list_tools() -> List[Tool]:
            """List available tools."""
            return [
                Tool(
                    name="goto_definition",
                    description="Navigate to the definition of a symbol",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {"type": "number", "description": "Character position (0-indexed)"},
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                Tool(
                    name="find_references",
                    description="Find all references to a symbol",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {"type": "number", "description": "Character position (0-indexed)"},
                            "include_declaration": {
                                "type": "boolean",
                                "description": "Include the declaration in results",
                                "default": True,
                            },
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                Tool(
                    name="get_hover",
                    description="Get hover information (type info, docs) at a position",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {"type": "number", "description": "Character position (0-indexed)"},
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                Tool(
                    name="get_document_symbols",
                    description="Get symbols (functions, classes, etc.) in a document",
                    inputSchema={
                        "type": "object",
                        "properties": {"uri": {"type": "string", "description": "File URI"}},
                        "required": ["uri"],
                    },
                ),
                Tool(
                    name="get_completions",
                    description="Get code completions at a position",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "uri": {"type": "string", "description": "File URI"},
                            "line": {"type": "number", "description": "Line number (0-indexed)"},
                            "character": {"type": "number", "description": "Character position (0-indexed)"},
                        },
                        "required": ["uri", "line", "character"],
                    },
                ),
                Tool(
                    name="search_workspace_symbols",
                    description="Search for symbols across the workspace",
                    inputSchema={
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "Search query"},
                            "workspace": {"type": "string", "description": "Workspace path (optional)"},
                        },
                        "required": ["query"],
                    },
                ),
            ]
        
        @self.server.call_tool()
        async def call_tool(name: str, arguments: Dict[str, Any]) -> List[TextContent]:
            """Handle tool calls."""
            if name == "goto_definition":
                return await self._goto_definition(
                    arguments["uri"],
                    arguments["line"],
                    arguments["character"]
                )
            elif name == "find_references":
                return await self._find_references(
                    arguments["uri"],
                    arguments["line"],
                    arguments["character"],
                    arguments.get("include_declaration", True)
                )
            elif name == "get_hover":
                return await self._get_hover(
                    arguments["uri"],
                    arguments["line"],
                    arguments["character"]
                )
            elif name == "get_document_symbols":
                return await self._get_document_symbols(arguments["uri"])
            elif name == "get_completions":
                return await self._get_completions(
                    arguments["uri"],
                    arguments["line"],
                    arguments["character"]
                )
            elif name == "search_workspace_symbols":
                return await self._search_workspace_symbols(
                    arguments["query"],
                    arguments.get("workspace")
                )
            else:
                return [TextContent(
                    type="text",
                    text=f"Unknown tool: {name}"
                )]
    
    async def _goto_definition(self, uri: str, line: int, character: int) -> List[TextContent]:
        """Navigate to the definition of a symbol."""
        lsp = await self._get_language_server(uri)
        if not lsp:
            return [TextContent(
                type="text",
                text="No language server available for this file type"
            )]
        
        language = self._get_language_from_uri(uri)
        if not language:
            return [TextContent(type="text", text="Could not determine file language")]
        workspace = self.workspace_manager.find_workspace(uri, language)
        relative_path = self._uri_to_relative_path(uri, workspace)
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_definition(relative_path, line, character),
                    "goto_definition"
                )
                
                if not result:
                    return [TextContent(type="text", text="No definition found")]
                
                if isinstance(result, list):
                    locations = [self._format_location(loc) for loc in result]
                    text = "Definition(s) found:\n" + "\n".join(f"  → {loc}" for loc in locations)
                else:
                    text = f"Definition found: {result}"
                
                return [TextContent(type="text", text=text)]
                
        except Exception as e:
            logger.error(f"Error in goto_definition: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def _find_references(
        self, 
        uri: str, 
        line: int, 
        character: int,
        include_declaration: bool = True
    ) -> List[TextContent]:
        """Find all references to a symbol."""
        lsp = await self._get_language_server(uri)
        if not lsp:
            return [TextContent(
                type="text",
                text="No language server available for this file type"
            )]
        
        language = self._get_language_from_uri(uri)
        if not language:
            return [TextContent(type="text", text="Could not determine file language")]
        workspace = self.workspace_manager.find_workspace(uri, language)
        relative_path = self._uri_to_relative_path(uri, workspace)
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_references(relative_path, line, character),
                    "find_references"
                )
                
                if not result:
                    return [TextContent(type="text", text="No references found")]
                
                # Group by file
                files: Dict[str, List[Dict]] = {}
                for ref in result:
                    file_path = ref.get('relativePath', self._format_location(ref))
                    if file_path not in files:
                        files[file_path] = []
                    files[file_path].append(ref)
                
                text_parts = [f"Found {len(result)} reference(s) in {len(files)} file(s):\n"]
                
                for file_path, refs in sorted(files.items()):
                    text_parts.append(f"\n{file_path}:")
                    for ref in refs:
                        if 'range' in ref:
                            start = ref['range']['start']
                            line = start['line'] + 1
                            col = start['character'] + 1
                            text_parts.append(f"  Line {line}, Col {col}")
                
                return [TextContent(type="text", text="".join(text_parts))]
                
        except Exception as e:
            logger.error(f"Error in find_references: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def _get_hover(self, uri: str, line: int, character: int) -> List[TextContent]:
        """Get hover information at a position."""
        lsp = await self._get_language_server(uri)
        if not lsp:
            return [TextContent(
                type="text",
                text="No language server available for this file type"
            )]
        
        language = self._get_language_from_uri(uri)
        if not language:
            return [TextContent(type="text", text="Could not determine file language")]
        workspace = self.workspace_manager.find_workspace(uri, language)
        relative_path = self._uri_to_relative_path(uri, workspace)
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_hover(relative_path, line, character),
                    "get_hover"
                )
                
                if not result:
                    return [TextContent(type="text", text="No hover information available")]
                
                # Extract content from hover result
                if isinstance(result, dict) and 'contents' in result:
                    contents = result['contents']
                    if isinstance(contents, dict):
                        if 'value' in contents:
                            text = contents['value']
                        elif 'kind' in contents and contents['kind'] == 'markdown':
                            text = contents.get('value', str(contents))
                        else:
                            text = str(contents)
                    else:
                        text = str(contents)
                else:
                    text = str(result)
                
                return [TextContent(type="text", text=text)]
                
        except Exception as e:
            logger.error(f"Error in get_hover: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def _get_document_symbols(self, uri: str) -> List[TextContent]:
        """Get symbols in a document."""
        logger.debug(f"Getting document symbols for: {uri}")
        
        lsp = await self._get_language_server(uri)
        if not lsp:
            logger.warning(f"No language server available for {uri}")
            return [TextContent(
                type="text",
                text="No language server available for this file type"
            )]
        
        language = self._get_language_from_uri(uri)
        if not language:
            logger.warning(f"Could not determine language for {uri}")
            return [TextContent(type="text", text="Could not determine file language")]
        workspace = self.workspace_manager.find_workspace(uri, language)
        relative_path = self._uri_to_relative_path(uri, workspace)
        
        logger.debug(f"Requesting document symbols for {relative_path} in workspace {workspace}")
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_document_symbols(relative_path),
                    "get_document_symbols"
                )
                
                logger.debug(f"Document symbols request completed, result type: {type(result)}")
                
                if not result:
                    logger.debug("No symbols returned from LSP")
                    return [TextContent(type="text", text="No symbols found")]
                
                # MultiLSP returns a tuple: (symbols_list, error)
                # Extract the symbols list from the tuple
                symbols = result
                if isinstance(result, tuple) and len(result) > 0:
                    symbols = result[0]
                    logger.debug(f"Extracted {len(symbols) if symbols else 0} symbols from tuple")
                
                if not symbols:
                    logger.debug("No symbols in extracted result")
                    return [TextContent(type="text", text="No symbols found")]
                
                # Format symbols
                def format_symbol(symbol: Dict, indent: int = 0) -> List[str]:
                    lines = []
                    prefix = "  " * indent + "• "
                    
                    # Handle both dict-like and object-like symbols
                    if isinstance(symbol, dict):
                        name = symbol.get('name', 'unknown')
                        kind = symbol.get('kind', '')
                    else:
                        # Try to access as attributes if not a dict
                        name = getattr(symbol, 'name', 'unknown')
                        kind = getattr(symbol, 'kind', '')
                    
                    lines.append(f"{prefix}{name} ({kind})")
                    
                    # Handle nested symbols
                    children = None
                    if isinstance(symbol, dict) and 'children' in symbol:
                        children = symbol['children']
                    elif hasattr(symbol, 'children'):
                        children = getattr(symbol, 'children', None)
                    
                    if children:
                        for child in children:
                            lines.extend(format_symbol(child, indent + 1))
                    
                    return lines
                
                text_parts = ["Document symbols:\n"]
                for symbol in symbols:
                    text_parts.extend(format_symbol(symbol))
                
                return [TextContent(type="text", text="\n".join(text_parts))]
                
        except Exception as e:
            logger.error(f"Error in get_document_symbols: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def _get_completions(self, uri: str, line: int, character: int) -> List[TextContent]:
        """Get code completions at a position."""
        lsp = await self._get_language_server(uri)
        if not lsp:
            return [TextContent(
                type="text",
                text="No language server available for this file type"
            )]
        
        language = self._get_language_from_uri(uri)
        if not language:
            return [TextContent(type="text", text="Could not determine file language")]
        workspace = self.workspace_manager.find_workspace(uri, language)
        relative_path = self._uri_to_relative_path(uri, workspace)
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_completions(relative_path, line, character),
                    "get_completions"
                )
                
                if not result:
                    return [TextContent(type="text", text="No completions available")]
                
                # Format completions
                text_parts = ["Available completions:\n"]
                
                # Handle different completion result formats
                items = result.get('items', []) if isinstance(result, dict) else result
                
                for item in items[:20]:  # Limit to first 20 completions
                    if isinstance(item, dict):
                        label = item.get('label', 'unknown')
                        kind = item.get('kind', '')
                        detail = item.get('detail', '')
                        
                        completion_text = f"• {label}"
                        if kind:
                            completion_text += f" ({kind})"
                        if detail:
                            completion_text += f" - {detail}"
                        
                        text_parts.append(completion_text)
                    else:
                        text_parts.append(f"• {item}")
                
                if len(items) > 20:
                    text_parts.append(f"\n... and {len(items) - 20} more")
                
                return [TextContent(type="text", text="\n".join(text_parts))]
                
        except Exception as e:
            logger.error(f"Error in get_completions: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def _search_workspace_symbols(self, query: str, workspace: Optional[str] = None) -> List[TextContent]:
        """Search for symbols across the workspace."""
        # If no workspace specified, try to use the first available one
        if not workspace and self.language_servers:
            # Get workspace from first language server
            workspace = list(self.language_servers.keys())[0][1]
        
        if not workspace:
            return [TextContent(
                type="text",
                text="No workspace available. Please open a file first."
            )]
        
        # Try to find a language server for this workspace
        lsp = None
        for (lang, ws), server in self.language_servers.items():
            if ws == workspace:
                lsp = server
                break
        
        if not lsp:
            # Create a language server for the workspace
            # Try to detect language from files in workspace
            for ext, lang in self.extension_map.items():
                if any(Path(workspace).rglob(f"*.{ext}")):
                    try:
                        config = MultilspyConfig.from_dict({"code_language": lang})
                        lsp = LanguageServer.create(config, self.multilspy_logger, workspace)
                        self.language_servers[(lang, workspace)] = lsp
                        break
                    except Exception:
                        continue
        
        if not lsp:
            return [TextContent(
                type="text",
                text="Could not create language server for workspace"
            )]
        
        try:
            async with lsp.start_server():
                result = await self._with_timeout(
                    lsp.request_workspace_symbol(query),
                    "search_workspace_symbols"
                )
                
                if not result:
                    return [TextContent(type="text", text=f"No symbols found matching '{query}'")]
                
                # Format results
                text_parts = [f"Found {len(result)} symbol(s) matching '{query}':\n"]
                
                # Group by file
                by_file: Dict[str, List[Dict]] = {}
                for symbol in result:
                    if isinstance(symbol, dict):
                        location = symbol.get('location', {})
                        uri = location.get('uri', 'unknown')
                        file_path = self.workspace_manager._uri_to_path(uri) or uri
                        
                        if file_path not in by_file:
                            by_file[file_path] = []
                        by_file[file_path].append(symbol)
                
                for file_path, symbols in sorted(by_file.items()):
                    text_parts.append(f"\n{file_path}:")
                    for symbol in symbols:
                        name = symbol.get('name', 'unknown')
                        kind = symbol.get('kind', '')
                        location = symbol.get('location', {})
                        range_info = location.get('range', {})
                        
                        if range_info:
                            start = range_info.get('start', {})
                            line = start.get('line', 0) + 1
                            col = start.get('character', 0) + 1
                            text_parts.append(f"  • {name} ({kind}) - Line {line}, Col {col}")
                        else:
                            text_parts.append(f"  • {name} ({kind})")
                
                return [TextContent(type="text", text="\n".join(text_parts))]
                
        except Exception as e:
            logger.error(f"Error in search_workspace_symbols: {e}")
            return [TextContent(type="text", text=f"Error: {str(e)}")]
    
    async def run(self) -> None:
        """Run the MCP server."""
        logger.info("MCP-LSP Proxy (MultiLSP) started")
        
        # The server will handle the communication
        try:
            async with stdio_server() as (read_stream, write_stream):
                # Create initialization options
                init_options = self.server.create_initialization_options()
                # Run the server
                await self.server.run(read_stream, write_stream, init_options)
        finally:
            # Cleanup language servers
            for lsp in self.language_servers.values():
                try:
                    # MultiLSP should handle cleanup
                    pass
                except Exception as e:
                    logger.error(f"Error cleaning up language server: {e}")