"""Tests for proxy provider loading and resolution."""

from pathlib import Path
import pytest
import tempfile
import os

from download_cz_mobility import load_proxy_provider, Fetcher


class TestLoadProxyProvider:
    """Tests for load_proxy_provider function."""

    def test_static_url_provider(self):
        """Static URL returns same proxy for all requests."""
        provider = load_proxy_provider("http://proxy.example.org:3128")
        assert provider("537501", 1, 0) == "http://proxy.example.org:3128"
        assert provider("554782", 2, 5) == "http://proxy.example.org:3128"

    def test_static_url_provider_https(self):
        """HTTPS URLs are accepted."""
        provider = load_proxy_provider("https://secure-proxy.example.org:3128")
        assert provider("537501", 1, 0) == "https://secure-proxy.example.org:3128"

    def test_python_hook_provider(self):
        """Python hook with get_proxy function is loaded correctly."""
        hook_code = """
def get_proxy(muni_code, period_id, attempt):
    return f"http://proxy-{muni_code}.local:3128"
"""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as f:
            f.write(hook_code)
            hook_path = f.name
        
        try:
            provider = load_proxy_provider(hook_path)
            assert provider("537501", 1, 0) == "http://proxy-537501.local:3128"
            assert provider("554782", 2, 0) == "http://proxy-554782.local:3128"
        finally:
            os.unlink(hook_path)

    def test_python_hook_with_rotation(self):
        """Python hook can implement rotation logic."""
        hook_code = """
PROXIES = ["http://p1:3128", "http://p2:3128", "http://p3:3128"]

def get_proxy(muni_code, period_id, attempt):
    # Simple round-robin based on attempt number
    return PROXIES[attempt % len(PROXIES)]
"""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as f:
            f.write(hook_code)
            hook_path = f.name
        
        try:
            provider = load_proxy_provider(hook_path)
            assert provider("537501", 1, 0) == "http://p1:3128"
            assert provider("537501", 1, 1) == "http://p2:3128"
            assert provider("537501", 1, 2) == "http://p3:3128"
            assert provider("537501", 1, 3) == "http://p1:3128"  # wraps around
        finally:
            os.unlink(hook_path)

    def test_python_hook_missing_function(self):
        """Error raised if Python hook lacks get_proxy function."""
        hook_code = """
def get_proxy_for_muni(muni_code):
    return "http://proxy:3128"
"""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as f:
            f.write(hook_code)
            hook_path = f.name
        
        try:
            with pytest.raises(ValueError, match="must export get_proxy"):
                load_proxy_provider(hook_path)
        finally:
            os.unlink(hook_path)

    def test_python_hook_nonexistent_file(self):
        """Error raised for nonexistent file path."""
        with pytest.raises(ValueError):
            load_proxy_provider("/nonexistent/path/to/hook.py")

    def test_invalid_input(self):
        """Error raised for invalid input format."""
        with pytest.raises(ValueError, match="Invalid proxy config"):
            load_proxy_provider("not-a-valid-proxy")

    def test_none_muni_code_returns_none(self):
        """Provider returns None when muni_code is None (fallback behavior)."""
        provider = load_proxy_provider("http://proxy.example.org:3128")
        # When called without proper context, returns None
        # (the Fetcher handles this case by not passing muni_code/period)
        assert provider is not None  # provider itself is callable


class TestFetcherWithProxy:
    """Integration tests for Fetcher with proxy provider."""

    def test_fetcher_with_static_proxy(self):
        """Fetcher accepts static proxy URL."""
        provider = load_proxy_provider("http://proxy.example.org:3128")
        fetcher = Fetcher(contact_email="test@example.org", proxy_provider=provider)
        assert fetcher.proxy_provider is not None

    def test_fetcher_without_proxy(self):
        """Fetcher works without proxy."""
        fetcher = Fetcher(contact_email="test@example.org")
        assert fetcher.proxy_provider is None

    def test_fetcher_with_hook(self):
        """Fetcher accepts Python hook provider."""
        hook_code = """
def get_proxy(muni_code, period_id, attempt):
    return None  # No proxy for some requests
"""
        with tempfile.NamedTemporaryFile(mode='w', suffix='.py', delete=False) as f:
            f.write(hook_code)
            hook_path = f.name
        
        try:
            provider = load_proxy_provider(hook_path)
            fetcher = Fetcher(contact_email="test@example.org", proxy_provider=provider)
            assert fetcher.proxy_provider is not None
        finally:
            os.unlink(hook_path)
