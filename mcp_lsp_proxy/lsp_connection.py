"""LSP connection management and lifecycle."""

import asyncio
import asyncio.subprocess
import logging
import time
from typing import Dict, Any, Optional, List
from pathlib import Path
from dataclasses import dataclass

from .lsp_protocol import LSPProtocol, LSPMessage, JSONRPCEndpoint

logger = logging.getLogger(__name__)


@dataclass
class LSPConfig:
    """Configuration for an LSP server."""

    name: str
    command: List[str]
    languages: List[str]
    workspace_folders: Optional[List[str]] = None
    initialization_options: Optional[Dict[str, Any]] = None
    env: Optional[Dict[str, str]] = None  # Environment variables
    args: Optional[List[str]] = None  # Additional command line arguments

    # Performance settings
    request_timeout: float = 30.0
    max_restarts: int = 3
    restart_delay: float = 1.0


class LSPConnection:
    """Manages a connection to an LSP server."""

    def __init__(self, config: LSPConfig):
        self.config = config
        self.process: Optional[asyncio.subprocess.Process] = None
        self.protocol = LSPProtocol()
        self.endpoint = JSONRPCEndpoint()
        self._reader_task: Optional[asyncio.Task] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._initialized = False
        self._capabilities: Optional[Dict[str, Any]] = None
        self._diagnostics: Dict[str, List[Dict[str, Any]]] = {}

        # Health and performance tracking
        self._start_time: Optional[float] = None
        self._restart_count = 0
        self._last_request_time: Optional[float] = None
        self._request_count = 0
        self._error_count = 0

        # Request rate limiting
        self._request_semaphore = asyncio.Semaphore(50)  # Max concurrent requests

        # Register built-in handlers
        self._register_handlers()

    def _register_handlers(self):
        """Register handlers for LSP notifications."""
        self.endpoint.register_notification_handler(
            "textDocument/publishDiagnostics", self._handle_diagnostics
        )

        self.endpoint.register_notification_handler("window/logMessage", self._handle_log_message)

    async def _handle_diagnostics(self, params: Dict[str, Any]):
        """Handle diagnostic notifications."""
        uri = params.get("uri", "")
        diagnostics = params.get("diagnostics", [])
        self._diagnostics[uri] = diagnostics
        logger.debug(f"Received {len(diagnostics)} diagnostics for {uri}")

    async def _handle_log_message(self, params: Dict[str, Any]):
        """Handle log messages from LSP."""
        level = params.get("type", 4)  # 1=error, 2=warning, 3=info, 4=log
        message = params.get("message", "")

        if level == 1:
            logger.error(f"LSP [{self.config.name}]: {message}")
        elif level == 2:
            logger.warning(f"LSP [{self.config.name}]: {message}")
        else:
            logger.info(f"LSP [{self.config.name}]: {message}")

    async def start(self):
        """Start the LSP server process."""
        try:
            self._start_time = time.time()
            
            # Build command with additional args
            command = list(self.config.command)
            if self.config.args:
                command.extend(self.config.args)
            
            # Prepare environment variables
            import os
            env = os.environ.copy()
            if self.config.env:
                env.update(self.config.env)

            self.process = await asyncio.create_subprocess_exec(
                *command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )

            self._writer = self.process.stdin

            # Start reader task to handle any messages during initialization
            self._reader_task = asyncio.create_task(self._read_loop(self.process.stdout))
            
            # Give the process a moment to start
            await asyncio.sleep(0.1)
            
            # Initialize LSP
            await self._initialize()

            logger.info(f"Started LSP server: {self.config.name}")

        except Exception as e:
            self._error_count += 1
            logger.error(f"Failed to start LSP server {self.config.name}: {e}")
            raise

    async def _read_loop(self, reader: asyncio.StreamReader):
        """Read messages from LSP server."""
        while True:
            try:
                message = await self.protocol.read_message(reader)
                if message is None:
                    logger.warning(f"LSP server {self.config.name} closed connection")
                    break

                # Handle the message
                response = await self.endpoint.handle_message(message.content)

                # Send response if needed
                if response:
                    await self._send_message(response)

            except Exception as e:
                logger.error(f"Error reading from LSP {self.config.name}: {e}")
                break

    async def _send_message(self, content: Dict[str, Any]):
        """Send a message to the LSP server."""
        if not self._writer:
            raise RuntimeError("LSP connection not started")

        message = LSPMessage({}, content)
        await LSPProtocol.write_message(self._writer, message)

    async def _initialize(self):
        """Initialize the LSP server."""
        # Prepare initialization params
        root_uri = None
        workspace_folders = None
        if self.config.workspace_folders:
            # Use resolve() for proper cross-platform URI generation
            root_path = Path(self.config.workspace_folders[0]).resolve()
            root_uri = root_path.as_uri()
            # gopls prefers workspaceFolders over rootUri
            workspace_folders = [
                {"uri": root_uri, "name": root_path.name}
            ]

        params = {
            "processId": None,
            "clientInfo": {"name": "mcp-lsp-proxy", "version": "0.1.0"},
            "rootUri": root_uri,
            "workspaceFolders": workspace_folders,
            "capabilities": {
                "textDocument": {
                    "synchronization": {
                        "dynamicRegistration": True,
                        "willSave": True,
                        "willSaveWaitUntil": True,
                        "didSave": True,
                    },
                    "completion": {
                        "dynamicRegistration": True,
                        "completionItem": {
                            "snippetSupport": True,
                            "commitCharactersSupport": True,
                            "documentationFormat": ["markdown", "plaintext"],
                        },
                    },
                    "hover": {
                        "dynamicRegistration": True,
                        "contentFormat": ["markdown", "plaintext"],
                    },
                    "signatureHelp": {"dynamicRegistration": True},
                    "definition": {"dynamicRegistration": True, "linkSupport": True},
                    "references": {"dynamicRegistration": True},
                    "documentHighlight": {"dynamicRegistration": True},
                    "documentSymbol": {
                        "dynamicRegistration": True,
                        "hierarchicalDocumentSymbolSupport": True,
                    },
                    "codeAction": {
                        "dynamicRegistration": True,
                        "codeActionLiteralSupport": {
                            "codeActionKind": {
                                "valueSet": [
                                    "quickfix",
                                    "refactor",
                                    "refactor.extract",
                                    "refactor.inline",
                                    "refactor.rewrite",
                                    "source",
                                    "source.organizeImports",
                                ]
                            }
                        },
                    },
                    "codeLens": {"dynamicRegistration": True},
                    "formatting": {"dynamicRegistration": True},
                    "rangeFormatting": {"dynamicRegistration": True},
                    "rename": {"dynamicRegistration": True, "prepareSupport": True},
                    "publishDiagnostics": {
                        "relatedInformation": True,
                        "tagSupport": {
                            "valueSet": [1, 2]  # Unnecessary, Deprecated
                        },
                    },
                },
                "workspace": {
                    "applyEdit": True,
                    "workspaceEdit": {
                        "documentChanges": True,
                        "resourceOperations": ["create", "rename", "delete"],
                    },
                    "symbol": {"dynamicRegistration": True},
                    "executeCommand": {"dynamicRegistration": True},
                    "configuration": True,
                    "workspaceFolders": True,
                },
            },
        }

        if self.config.initialization_options:
            params["initializationOptions"] = self.config.initialization_options

        # Send initialize request
        request, future = await self.endpoint.send_request("initialize", params)
        await self._send_message(request)

        # Wait for response
        try:
            result = await asyncio.wait_for(future, timeout=30.0)
            self._capabilities = result.get("capabilities", {})
            logger.info(
                f"LSP {self.config.name} initialized with capabilities: {list(self._capabilities.keys())}"
            )

            # Send initialized notification
            notification = self.endpoint.create_notification("initialized", {})
            await self._send_message(notification)

            self._initialized = True

        except asyncio.TimeoutError:
            raise RuntimeError(f"LSP {self.config.name} initialization timeout")
        except Exception as e:
            raise RuntimeError(f"LSP {self.config.name} initialization failed: {e}")

    async def shutdown(self):
        """Shutdown the LSP server."""
        if not self._initialized:
            return

        try:
            # Send shutdown request
            request, future = await self.endpoint.send_request("shutdown")
            await self._send_message(request)

            # Wait for response
            await asyncio.wait_for(future, timeout=5.0)

            # Send exit notification
            notification = self.endpoint.create_notification("exit")
            await self._send_message(notification)

        except Exception as e:
            logger.error(f"Error during LSP shutdown: {e}")

        finally:
            # Force terminate if still running
            if self.process and self.process.returncode is None:
                self.process.terminate()
                try:
                    await asyncio.wait_for(self.process.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    self.process.kill()

            # Cancel reader task
            if self._reader_task:
                self._reader_task.cancel()
                try:
                    await self._reader_task
                except asyncio.CancelledError:
                    pass

            self._initialized = False
            logger.info(f"LSP server {self.config.name} shut down")

    async def restart(self) -> bool:
        """Restart the LSP connection."""
        if self._restart_count >= self.config.max_restarts:
            logger.error(f"Max restart attempts reached for {self.config.name}")
            return False

        logger.info(f"Restarting LSP server: {self.config.name}")

        try:
            # Shutdown current connection
            await self.shutdown()

            # Wait before restarting
            await asyncio.sleep(self.config.restart_delay)

            # Increment restart counter
            self._restart_count += 1

            # Start again
            await self.start()

            logger.info(f"Successfully restarted {self.config.name}")
            return True

        except Exception as e:
            logger.error(f"Failed to restart {self.config.name}: {e}")
            return False

    async def request(
        self, method: str, params: Optional[Dict[str, Any]] = None, timeout: Optional[float] = None
    ) -> Any:
        """Send a request to the LSP server."""
        if not self._initialized:
            raise RuntimeError(f"LSP {self.config.name} not initialized")

        # Rate limiting
        async with self._request_semaphore:
            self._request_count += 1
            self._last_request_time = time.time()

            # Use configured timeout if not specified
            if timeout is None:
                timeout = self.config.request_timeout

            try:
                request, future = await self.endpoint.send_request(method, params)
                await self._send_message(request)

                return await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError:
                self._error_count += 1
                raise RuntimeError(f"LSP request {method} timed out after {timeout}s")
            except Exception:
                self._error_count += 1
                raise

    async def notify(self, method: str, params: Optional[Dict[str, Any]] = None):
        """Send a notification to the LSP server."""
        if not self._initialized:
            raise RuntimeError(f"LSP {self.config.name} not initialized")

        notification = self.endpoint.create_notification(method, params)
        await self._send_message(notification)

    def get_diagnostics(self, uri: Optional[str] = None) -> Dict[str, List[Dict[str, Any]]]:
        """Get current diagnostics."""
        if uri:
            return {uri: self._diagnostics.get(uri, [])}
        return self._diagnostics.copy()

    @property
    def capabilities(self) -> Dict[str, Any]:
        """Get server capabilities."""
        return self._capabilities or {}


    def get_stats(self) -> Dict[str, Any]:
        """Get connection statistics."""
        uptime = time.time() - self._start_time if self._start_time else 0
        return {
            "name": self.config.name,
            "uptime_seconds": uptime,
            "restart_count": self._restart_count,
            "request_count": self._request_count,
            "error_count": self._error_count,
            "last_request_time": self._last_request_time,
            "is_alive": self.is_alive,
            "capabilities_count": len(self._capabilities) if self._capabilities else 0,
            "diagnostics_files": len(self._diagnostics),
        }

    @property
    def is_alive(self) -> bool:
        """Check if the LSP server is running."""
        return self.process is not None and self.process.returncode is None and self._initialized

    @property
    def should_restart(self) -> bool:
        """Check if the connection should be restarted."""
        if not self.config.enable_security:
            return False

        # Restart if error rate is too high
        if self._request_count > 100 and self._error_count / self._request_count > 0.1:
            return True

        # Restart if it's been dead for too long
        if not self.is_alive and self._restart_count < self.config.max_restarts:
            return True

        return False
