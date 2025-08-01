"""LSP protocol implementation for handling JSON-RPC communication."""

import asyncio
import json
import logging
from typing import Any, Dict, Optional, Callable, Tuple
from dataclasses import dataclass
from collections import defaultdict

logger = logging.getLogger(__name__)


@dataclass
class LSPMessage:
    """Represents an LSP message with headers and content."""

    headers: Dict[str, str]
    content: Dict[str, Any]

    def to_bytes(self) -> bytes:
        """Convert message to LSP wire format."""
        content_str = json.dumps(self.content)
        content_bytes = content_str.encode("utf-8")

        headers = [f"Content-Length: {len(content_bytes)}"]
        for key, value in self.headers.items():
            if key.lower() != "content-length":
                headers.append(f"{key}: {value}")

        header_str = "\r\n".join(headers) + "\r\n\r\n"
        return header_str.encode("ascii") + content_bytes


class LSPProtocol:
    """Handles LSP message framing and JSON-RPC protocol."""

    def __init__(self) -> None:
        self._buffer = bytearray()
        self._headers: Optional[Dict[str, str]] = None
        self._expected_length: Optional[int] = None

    async def read_message(self, reader: asyncio.StreamReader) -> Optional[LSPMessage]:
        """Read a complete LSP message from the stream."""
        while True:
            # Read headers if we don't have them
            if self._headers is None:
                while b"\r\n\r\n" not in self._buffer:
                    chunk = await reader.read(1024)
                    if not chunk:
                        return None
                    self._buffer.extend(chunk)

                # Parse headers
                header_end = self._buffer.index(b"\r\n\r\n")
                header_bytes = self._buffer[:header_end]
                self._buffer = self._buffer[header_end + 4 :]

                headers = {}
                for line in header_bytes.decode("ascii").split("\r\n"):
                    if line:
                        key, value = line.split(": ", 1)
                        headers[key] = value

                self._headers = headers
                self._expected_length = int(headers.get("Content-Length", "0"))

            # Read content if we have enough data
            if self._expected_length is not None and len(self._buffer) >= self._expected_length:
                content_bytes = self._buffer[: self._expected_length]
                self._buffer = self._buffer[self._expected_length :]

                try:
                    content = json.loads(content_bytes.decode("utf-8"))
                    message = LSPMessage(self._headers, content)

                    # Reset for next message
                    self._headers = None
                    self._expected_length = None

                    return message
                except json.JSONDecodeError as e:
                    logger.error(f"Failed to decode JSON: {e}")
                    self._headers = None
                    self._expected_length = None
                    continue

            # Need more data
            chunk = await reader.read(1024)
            if not chunk:
                return None
            self._buffer.extend(chunk)

    @staticmethod
    async def write_message(writer: asyncio.StreamWriter, message: LSPMessage):
        """Write an LSP message to the stream."""
        data = message.to_bytes()
        writer.write(data)
        await writer.drain()


class JSONRPCEndpoint:
    """Handles JSON-RPC request/response correlation."""

    def __init__(self):
        self._next_id = 1
        self._pending_requests: Dict[int, asyncio.Future] = {}
        self._notification_handlers: Dict[str, list[Callable]] = defaultdict(list)
        self._request_handlers: Dict[str, Callable] = {}

    def get_next_id(self) -> int:
        """Get next request ID."""
        id = self._next_id
        self._next_id += 1
        return id

    def create_request(
        self, method: str, params: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Create a JSON-RPC request."""
        request = {"jsonrpc": "2.0", "id": self.get_next_id(), "method": method}
        if params is not None:
            request["params"] = params
        return request

    def create_response(self, id: int, result: Any) -> Dict[str, Any]:
        """Create a JSON-RPC response."""
        return {"jsonrpc": "2.0", "id": id, "result": result}

    def create_error_response(
        self, id: int, code: int, message: str, data: Any = None
    ) -> Dict[str, Any]:
        """Create a JSON-RPC error response."""
        error = {"code": code, "message": message}
        if data is not None:
            error["data"] = data

        return {"jsonrpc": "2.0", "id": id, "error": error}

    def create_notification(
        self, method: str, params: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Create a JSON-RPC notification (no id)."""
        notification = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            notification["params"] = params
        return notification

    async def send_request(
        self, method: str, params: Optional[Dict[str, Any]] = None
    ) -> Tuple[Dict[str, Any], asyncio.Future]:
        """Send a request and return a tuple of (request, future)."""
        request = self.create_request(method, params)
        future = asyncio.Future()
        self._pending_requests[request["id"]] = future
        return request, future

    def handle_response(self, message: Dict[str, Any]):
        """Handle an incoming response."""
        msg_id = message.get("id")
        if msg_id in self._pending_requests:
            future = self._pending_requests.pop(msg_id)

            if "error" in message:
                future.set_exception(
                    Exception(
                        f"LSP Error {message['error']['code']}: {message['error']['message']}"
                    )
                )
            else:
                future.set_result(message.get("result"))

    def register_notification_handler(self, method: str, handler: Callable):
        """Register a handler for notifications."""
        self._notification_handlers[method].append(handler)

    def register_request_handler(self, method: str, handler: Callable):
        """Register a handler for requests."""
        self._request_handlers[method] = handler

    async def handle_message(self, message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Handle an incoming message and return response if needed."""
        if "id" in message and "method" in message:
            # This is a request
            method = message["method"]
            params = message.get("params", {})
            msg_id = message["id"]

            if method in self._request_handlers:
                try:
                    result = await self._request_handlers[method](params)
                    return self.create_response(msg_id, result)
                except Exception as e:
                    logger.error(f"Error handling request {method}: {e}")
                    return self.create_error_response(msg_id, -32603, "Internal error", str(e))
            else:
                return self.create_error_response(msg_id, -32601, f"Method not found: {method}")

        elif "id" in message:
            # This is a response
            self.handle_response(message)

        elif "method" in message:
            # This is a notification
            method = message["method"]
            params = message.get("params", {})

            for handler in self._notification_handlers.get(method, []):
                try:
                    await handler(params)
                except Exception as e:
                    logger.error(f"Error handling notification {method}: {e}")

        return None
