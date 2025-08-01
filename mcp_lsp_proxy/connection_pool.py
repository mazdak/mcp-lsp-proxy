"""Connection pooling for LSP connections."""

import asyncio
import logging
from typing import Dict, Optional, Set, AsyncContextManager
from datetime import datetime, timedelta
from contextlib import asynccontextmanager

from .config import LSPServerConfig
from .lsp_connection import LSPConnection

logger = logging.getLogger(__name__)


class ConnectionPool:
    """Manages a pool of LSP connections with lifecycle management."""
    
    def __init__(self, max_idle_time: float = 300.0):  # 5 minutes default
        self.max_idle_time = max_idle_time
        self._connections: Dict[str, LSPConnection] = {}
        self._last_used: Dict[str, datetime] = {}
        self._active_requests: Dict[str, int] = {}  # Track active requests per connection
        self._cleanup_task: Optional[asyncio.Task] = None
        self._lock = asyncio.Lock()
    
    async def get_connection(self, server_id: str, config: LSPServerConfig) -> LSPConnection:
        """Get or create a connection for the given server configuration."""
        async with self._lock:
            # Check if we have an existing connection
            if server_id in self._connections:
                conn = self._connections[server_id]
                if conn.is_alive:
                    self._last_used[server_id] = datetime.now()
                    return conn
                else:
                    # Connection died, remove it
                    logger.warning(f"Connection {server_id} is dead, creating new one")
                    await self._remove_connection(server_id)
            
            # Create new connection
            logger.info(f"Creating new LSP connection for {server_id}")
            conn = LSPConnection(config)
            await conn.start()
            
            self._connections[server_id] = conn
            self._last_used[server_id] = datetime.now()
            self._active_requests[server_id] = 0
            
            # Start cleanup task if not running
            if self._cleanup_task is None or self._cleanup_task.done():
                self._cleanup_task = asyncio.create_task(self._cleanup_idle_connections())
            
            return conn
    
    async def return_connection(self, server_id: str):
        """Mark a connection as no longer in use."""
        async with self._lock:
            if server_id in self._active_requests:
                self._active_requests[server_id] = max(0, self._active_requests[server_id] - 1)
    
    async def acquire_connection(self, server_id: str, config: LSPServerConfig) -> LSPConnection:
        """Acquire a connection and track its usage."""
        conn = await self.get_connection(server_id, config)
        async with self._lock:
            if server_id not in self._active_requests:
                self._active_requests[server_id] = 0
            self._active_requests[server_id] += 1
        return conn
    
    @asynccontextmanager
    async def acquire(self, server_id: str, config: LSPServerConfig):
        """Context manager for acquiring and releasing a connection."""
        conn = await self.acquire_connection(server_id, config)
        try:
            yield conn
        finally:
            await self.return_connection(server_id)
    
    async def _remove_connection(self, server_id: str):
        """Remove and shutdown a connection."""
        if server_id in self._connections:
            conn = self._connections.pop(server_id)
            if conn.is_alive:
                try:
                    await conn.shutdown()
                except Exception as e:
                    logger.error(f"Error shutting down connection {server_id}: {e}")
        
        self._last_used.pop(server_id, None)
        self._active_requests.pop(server_id, None)
    
    async def _cleanup_idle_connections(self):
        """Periodically clean up idle connections."""
        while True:
            try:
                await asyncio.sleep(60)  # Check every minute
                
                now = datetime.now()
                to_remove = []
                
                async with self._lock:
                    for server_id, last_used in self._last_used.items():
                        # Don't remove connections with active requests
                        if self._active_requests.get(server_id, 0) > 0:
                            continue
                        
                        idle_time = (now - last_used).total_seconds()
                        if idle_time > self.max_idle_time:
                            to_remove.append(server_id)
                
                # Remove idle connections outside the lock
                for server_id in to_remove:
                    logger.info(f"Removing idle connection {server_id}")
                    async with self._lock:
                        await self._remove_connection(server_id)
                        
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in cleanup task: {e}")
    
    async def shutdown(self):
        """Shutdown all connections and cleanup."""
        if self._cleanup_task and not self._cleanup_task.done():
            self._cleanup_task.cancel()
            try:
                await self._cleanup_task
            except asyncio.CancelledError:
                pass
        
        # Shutdown all connections
        async with self._lock:
            shutdown_tasks = []
            for conn in self._connections.values():
                if conn.is_alive:
                    shutdown_tasks.append(conn.shutdown())
            
            if shutdown_tasks:
                await asyncio.gather(*shutdown_tasks, return_exceptions=True)
            
            self._connections.clear()
            self._last_used.clear()
            self._active_requests.clear()
    
    def get_stats(self) -> Dict[str, Dict]:
        """Get statistics about the connection pool."""
        stats = {}
        for server_id, conn in self._connections.items():
            stats[server_id] = {
                "alive": conn.is_alive,
                "last_used": self._last_used.get(server_id),
                "active_requests": self._active_requests.get(server_id, 0),
                "idle_seconds": (datetime.now() - self._last_used.get(server_id, datetime.now())).total_seconds()
            }
        return stats