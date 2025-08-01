"""Unit tests for the CLI module."""

import pytest
from unittest.mock import patch, MagicMock, AsyncMock
from pathlib import Path
import sys
import gc
import inspect
from argparse import Namespace

from mcp_lsp_proxy.cli import setup_logging, create_default_config, main
# Import async_main only when needed to avoid potential issues


def safe_coro_mock(coro):
    """Mock for asyncio.run that safely handles coroutines."""
    # Check if it's actually a coroutine
    if inspect.iscoroutine(coro):
        # Close it to avoid the warning
        coro.close()
    return True


class TestSetupLogging:
    """Test the setup_logging function."""
    
    def test_setup_logging_debug(self):
        """Test setting up logging with DEBUG level."""
        with patch('logging.basicConfig') as mock_basic_config:
            setup_logging("DEBUG")
            mock_basic_config.assert_called_once_with(
                level="DEBUG",
                format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
            )
    
    def test_setup_logging_info(self):
        """Test setting up logging with INFO level."""
        with patch('logging.basicConfig') as mock_basic_config:
            setup_logging("INFO")
            mock_basic_config.assert_called_once_with(
                level="INFO",
                format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
            )
    
    def test_setup_logging_warning(self):
        """Test setting up logging with WARNING level."""
        with patch('logging.basicConfig') as mock_basic_config:
            setup_logging("WARNING")
            mock_basic_config.assert_called_once_with(
                level="WARNING",
                format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
            )
    
    def test_setup_logging_error(self):
        """Test setting up logging with ERROR level."""
        with patch('logging.basicConfig') as mock_basic_config:
            setup_logging("ERROR")
            mock_basic_config.assert_called_once_with(
                level="ERROR",
                format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
            )


class TestCreateDefaultConfig:
    """Test the create_default_config function."""
    
    def test_create_default_config_success(self):
        """Test creating default config file successfully."""
        test_path = Path("/tmp/test_config.toml")
        
        with patch.object(Path, 'write_text') as mock_write:
            with patch.object(Path, 'mkdir') as mock_mkdir:
                create_default_config(test_path)
        
        mock_mkdir.assert_called_once_with(parents=True, exist_ok=True)
        mock_write.assert_called_once()
        written_content = mock_write.call_args[0][0]
        
        # Verify key sections are written
        assert "[proxy]" in written_content
        assert "log_level = " in written_content
        assert "timeout = " in written_content
        assert "[lsp.python]" in written_content
        assert "[lsp.typescript]" in written_content
        assert "[lsp.go]" in written_content
    
    def test_create_default_config_io_error(self):
        """Test handling IO error when creating config."""
        test_path = Path("/tmp/test_config.toml")
        
        with patch.object(Path, 'write_text', side_effect=IOError("Permission denied")):
            with pytest.raises(IOError, match="Permission denied"):
                create_default_config(test_path)


class TestAsyncMain:
    """Test the async_main function."""
    
    def teardown_method(self):
        """Force garbage collection after each test to detect unclosed coroutines."""
        gc.collect()
    
    @pytest.mark.asyncio
    async def test_async_main_init_mode(self):
        """Test async_main with --init flag."""
        # Import async_main locally to avoid module-level issues
        from mcp_lsp_proxy.cli import async_main
        
        args = Namespace(init=True, config="test_config.toml")
        
        with patch('mcp_lsp_proxy.cli.create_default_config') as mock_create_config:
            await async_main(args)
            mock_create_config.assert_called_once_with(Path("test_config.toml"))
    
    @pytest.mark.asyncio
    async def test_async_main_normal_mode_config_exists(self):
        """Test async_main with existing config file."""
        # Import async_main locally
        from mcp_lsp_proxy.cli import async_main
        
        args = Namespace(init=False, config="test_config.toml")
        
        mock_config = MagicMock()
        mock_config.proxy.log_level = "INFO"
        
        mock_server = AsyncMock()
        
        with patch('mcp_lsp_proxy.cli.Path') as mock_path_class:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_class.return_value = mock_path
            
            with patch('mcp_lsp_proxy.cli.Config.from_toml', return_value=mock_config):
                with patch('mcp_lsp_proxy.cli.setup_logging') as mock_setup_logging:
                    with patch('mcp_lsp_proxy.cli.MCPMultiLSPServer', return_value=mock_server):
                        await async_main(args)
            
            mock_path.exists.assert_called_once()
            mock_setup_logging.assert_called_once_with("INFO")
            mock_server.run.assert_called_once()
    
    @pytest.mark.asyncio
    async def test_async_main_config_not_found(self, capfd):
        """Test async_main when config file doesn't exist."""
        # Import async_main locally
        from mcp_lsp_proxy.cli import async_main
        
        args = Namespace(init=False, config="nonexistent.toml")
        
        with patch('mcp_lsp_proxy.cli.Path') as mock_path_class:
            mock_path = MagicMock()
            mock_path.exists.return_value = False
            mock_path_class.return_value = mock_path
            
            with pytest.raises(SystemExit) as exc_info:
                await async_main(args)
            
            assert exc_info.value.args[0] == 1
            captured = capfd.readouterr()
            assert "Configuration file not found" in captured.out
    
    @pytest.mark.asyncio
    async def test_async_main_invalid_config(self, capfd):
        """Test async_main with invalid config file."""
        # Import async_main locally
        from mcp_lsp_proxy.cli import async_main
        
        args = Namespace(init=False, config="invalid.toml")
        
        with patch('mcp_lsp_proxy.cli.Path') as mock_path_class:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_class.return_value = mock_path
            
            with patch('mcp_lsp_proxy.cli.Config.from_toml', side_effect=ValueError("Invalid TOML")):
                with pytest.raises(SystemExit) as exc_info:
                    await async_main(args)
                
                assert exc_info.value.args[0] == 1
                captured = capfd.readouterr()
                assert "Error loading configuration" in captured.out
    
    @pytest.mark.asyncio
    async def test_async_main_server_error(self):
        """Test async_main when server fails to start."""
        # Import async_main locally
        from mcp_lsp_proxy.cli import async_main
        
        args = Namespace(init=False, config="test_config.toml")
        
        mock_config = MagicMock()
        mock_config.proxy.log_level = "INFO"
        
        mock_server = AsyncMock()
        mock_server.run.side_effect = RuntimeError("Server failed")
        
        with patch('mcp_lsp_proxy.cli.Path') as mock_path_class:
            mock_path = MagicMock()
            mock_path.exists.return_value = True
            mock_path_class.return_value = mock_path
            
            with patch('mcp_lsp_proxy.cli.Config.from_toml', return_value=mock_config):
                with patch('mcp_lsp_proxy.cli.setup_logging'):
                    with patch('mcp_lsp_proxy.cli.MCPMultiLSPServer', return_value=mock_server):
                        with pytest.raises(SystemExit) as exc_info:
                            await async_main(args)
                        
                        assert exc_info.value.args[0] == 1


class TestMain:
    """Test the main entry point function."""
    
    def teardown_method(self):
        """Force garbage collection after each test."""
        gc.collect()
    
    def test_main_success(self):
        """Test successful main execution."""
        test_args = ['mcp-lsp-proxy', '--config', 'test.toml']
        
        with patch.object(sys, 'argv', test_args):
            with patch('mcp_lsp_proxy.cli.asyncio.run', side_effect=safe_coro_mock) as mock_run:
                main()
                
                # Verify asyncio.run was called
                mock_run.assert_called_once()
    
    def test_main_keyboard_interrupt(self):
        """Test handling KeyboardInterrupt."""
        test_args = ['mcp-lsp-proxy']
        
        def mock_run_keyboard_interrupt(coro):
            """Mock that closes coroutine then raises KeyboardInterrupt."""
            if inspect.iscoroutine(coro):
                coro.close()
            raise KeyboardInterrupt()
        
        with patch.object(sys, 'argv', test_args):
            # KeyboardInterrupt should be raised after closing coroutine
            with patch('mcp_lsp_proxy.cli.asyncio.run', side_effect=mock_run_keyboard_interrupt):
                # Should exit cleanly without raising
                main()  # Now it catches KeyboardInterrupt
    
    def test_main_exception(self, capfd):
        """Test handling general exceptions."""
        test_args = ['mcp-lsp-proxy']
        
        def mock_run_exception(coro):
            """Mock that closes coroutine then raises exception."""
            if inspect.iscoroutine(coro):
                coro.close()
            raise RuntimeError("Test error")
        
        with patch.object(sys, 'argv', test_args):
            with patch('mcp_lsp_proxy.cli.asyncio.run', side_effect=mock_run_exception):
                with pytest.raises(SystemExit) as exc_info:
                    main()
                
                assert exc_info.value.args[0] == 1
                captured = capfd.readouterr()
                assert "Error: Test error" in captured.err
    
    def test_main_init_flag(self):
        """Test main with --init flag."""
        test_args = ['mcp-lsp-proxy', '--init']
        
        # Use the same approach as resq-agent - simple lambda that returns True
        with patch.object(sys, 'argv', test_args):
            with patch('mcp_lsp_proxy.cli.asyncio.run', side_effect=safe_coro_mock) as mock_run:
                main()
                mock_run.assert_called_once()
    
    def test_main_custom_config(self):
        """Test main with custom config path."""
        test_args = ['mcp-lsp-proxy', '--config', '/custom/path.toml']
        
        with patch.object(sys, 'argv', test_args):
            with patch('mcp_lsp_proxy.cli.asyncio.run', side_effect=safe_coro_mock) as mock_run:
                main()
                mock_run.assert_called_once()
    
    def test_main_help(self):
        """Test main with --help flag."""
        test_args = ['mcp-lsp-proxy', '--help']
        
        with patch.object(sys, 'argv', test_args):
            with pytest.raises(SystemExit) as exc_info:
                main()
            
            # argparse exits with 0 for help
            assert exc_info.value.args[0] == 0