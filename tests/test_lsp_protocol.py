"""Tests for LSP protocol implementation."""

import pytest
from unittest.mock import AsyncMock

from mcp_lsp_proxy.lsp_protocol import LSPProtocol, LSPMessage, JSONRPCEndpoint


class TestLSPMessage:
    """Test LSPMessage class."""

    def test_to_bytes(self):
        """Test converting message to bytes."""
        message = LSPMessage(
            headers={"Content-Type": "application/vscode-jsonrpc; charset=utf-8"},
            content={"jsonrpc": "2.0", "id": 1, "method": "test"},
        )

        result = message.to_bytes()

        # Check it contains headers
        assert b"Content-Length: " in result
        assert b"Content-Type: application/vscode-jsonrpc; charset=utf-8" in result

        # Check it contains content
        assert b'"jsonrpc": "2.0"' in result
        assert b'"id": 1' in result
        assert b'"method": "test"' in result


class TestLSPProtocol:
    """Test LSPProtocol class."""

    @pytest.mark.asyncio
    async def test_read_message_simple(self):
        """Test reading a simple message."""
        protocol = LSPProtocol()

        # Create a mock reader with test data
        content = '{"jsonrpc":"2.0","id":1,"method":"test"}'
        headers = f"Content-Length: {len(content)}\r\n\r\n"
        data = (headers + content).encode("utf-8")

        reader = AsyncMock()
        reader.read.side_effect = [data, b""]  # Return data then EOF

        message = await protocol.read_message(reader)

        assert message is not None
        assert message.headers["Content-Length"] == str(len(content))
        assert message.content == {"jsonrpc": "2.0", "id": 1, "method": "test"}

    @pytest.mark.asyncio
    async def test_read_message_chunked(self):
        """Test reading a message that arrives in chunks."""
        protocol = LSPProtocol()

        content = '{"jsonrpc":"2.0","id":1,"method":"test"}'
        headers = f"Content-Length: {len(content)}\r\n\r\n"
        full_data = (headers + content).encode("utf-8")

        # Split data into chunks
        chunk1 = full_data[:20]
        chunk2 = full_data[20:]

        reader = AsyncMock()
        reader.read.side_effect = [chunk1, chunk2, b""]

        message = await protocol.read_message(reader)

        assert message is not None
        assert message.content == {"jsonrpc": "2.0", "id": 1, "method": "test"}

    @pytest.mark.asyncio
    async def test_write_message(self):
        """Test writing a message."""
        writer = AsyncMock()

        message = LSPMessage(headers={}, content={"jsonrpc": "2.0", "id": 1, "result": "test"})

        await LSPProtocol.write_message(writer, message)

        # Check that data was written
        writer.write.assert_called_once()
        written_data = writer.write.call_args[0][0]

        # Verify headers
        assert b"Content-Length: " in written_data
        assert b"\r\n\r\n" in written_data

        # Verify content
        assert b'"jsonrpc": "2.0"' in written_data
        assert b'"result": "test"' in written_data


class TestJSONRPCEndpoint:
    """Test JSONRPCEndpoint class."""

    def test_create_request(self):
        """Test creating a request."""
        endpoint = JSONRPCEndpoint()

        request = endpoint.create_request("test/method", {"param": "value"})

        assert request["jsonrpc"] == "2.0"
        assert request["id"] == 1
        assert request["method"] == "test/method"
        assert request["params"] == {"param": "value"}

        # Test ID increments
        request2 = endpoint.create_request("another/method")
        assert request2["id"] == 2

    def test_create_response(self):
        """Test creating a response."""
        endpoint = JSONRPCEndpoint()

        response = endpoint.create_response(42, {"result": "data"})

        assert response["jsonrpc"] == "2.0"
        assert response["id"] == 42
        assert response["result"] == {"result": "data"}

    def test_create_error_response(self):
        """Test creating an error response."""
        endpoint = JSONRPCEndpoint()

        response = endpoint.create_error_response(
            42, -32601, "Method not found", {"method": "unknown"}
        )

        assert response["jsonrpc"] == "2.0"
        assert response["id"] == 42
        assert response["error"]["code"] == -32601
        assert response["error"]["message"] == "Method not found"
        assert response["error"]["data"] == {"method": "unknown"}

    def test_create_notification(self):
        """Test creating a notification."""
        endpoint = JSONRPCEndpoint()

        notification = endpoint.create_notification(
            "textDocument/didOpen", {"textDocument": {"uri": "file:///test.py"}}
        )

        assert notification["jsonrpc"] == "2.0"
        assert notification["method"] == "textDocument/didOpen"
        assert notification["params"]["textDocument"]["uri"] == "file:///test.py"
        assert "id" not in notification

    @pytest.mark.asyncio
    async def test_send_request_and_handle_response(self):
        """Test request/response correlation."""
        endpoint = JSONRPCEndpoint()

        # Send request
        request, future = await endpoint.send_request("test/method", {"param": 1})

        assert request["id"] == 1
        assert not future.done()

        # Handle response
        response = {"jsonrpc": "2.0", "id": 1, "result": {"data": "test"}}
        endpoint.handle_response(response)

        # Check future completed
        assert future.done()
        result = await future
        assert result == {"data": "test"}

    @pytest.mark.asyncio
    async def test_handle_error_response(self):
        """Test handling error responses."""
        endpoint = JSONRPCEndpoint()

        request, future = await endpoint.send_request("test/method")

        # Handle error response
        error_response = {
            "jsonrpc": "2.0",
            "id": 1,
            "error": {"code": -32601, "message": "Method not found"},
        }
        endpoint.handle_response(error_response)

        # Check future has exception
        assert future.done()
        with pytest.raises(Exception) as exc_info:
            await future
        assert "LSP Error -32601: Method not found" in str(exc_info.value)

    @pytest.mark.asyncio
    async def test_notification_handler(self):
        """Test notification handlers."""
        endpoint = JSONRPCEndpoint()

        # Register handler
        handler_called = False
        received_params = None

        async def handler(params):
            nonlocal handler_called, received_params
            handler_called = True
            received_params = params

        endpoint.register_notification_handler("test/notification", handler)

        # Handle notification
        notification = {"jsonrpc": "2.0", "method": "test/notification", "params": {"data": "test"}}

        result = await endpoint.handle_message(notification)

        assert result is None  # Notifications don't return responses
        assert handler_called
        assert received_params == {"data": "test"}

    @pytest.mark.asyncio
    async def test_request_handler(self):
        """Test request handlers."""
        endpoint = JSONRPCEndpoint()

        # Register handler
        async def handler(params):
            return {"result": params["value"] * 2}

        endpoint.register_request_handler("test/double", handler)

        # Handle request
        request = {"jsonrpc": "2.0", "id": 10, "method": "test/double", "params": {"value": 21}}

        response = await endpoint.handle_message(request)

        assert response is not None
        assert response["id"] == 10
        assert response["result"] == {"result": 42}

    @pytest.mark.asyncio
    async def test_unknown_method(self):
        """Test handling unknown methods."""
        endpoint = JSONRPCEndpoint()

        request = {"jsonrpc": "2.0", "id": 5, "method": "unknown/method", "params": {}}

        response = await endpoint.handle_message(request)

        assert response is not None
        assert response["id"] == 5
        assert "error" in response
        assert response["error"]["code"] == -32601
        assert "Method not found" in response["error"]["message"]
