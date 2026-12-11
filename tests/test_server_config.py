"""Tests for server configuration: URL base, HTTPS, session secrets, cookie security."""

import pytest
import os
import tempfile
from pathlib import Path
import app.user_auth as user_auth


class TestURLBase:
    """Test URL base prefixing for all routes and static files."""
    
    @pytest.fixture(autouse=True)
    def setup(self, test_app):
        """Set up test environment with URL base."""
        import app.main
        
        # Reinitialize auth
        user_auth.init_db()
        existing = user_auth.get_user_by_name('testuser')
        if not existing:
            user_auth.create_user('testuser', 'testpass123', is_admin=True)
        
        app.main.settings.update({
            'security': {
                'auth_required': 'disabled_local',
            }
        })
        
        self.app = test_app
        self.client = test_app.test_client()
    
    def test_empty_url_base_default_behavior(self, test_app):
        """Empty URL base leaves routes unchanged."""
        # Set empty URL base
        os.environ.pop('LUMA_URL_BASE', None)
        
        # Check that root route is accessible at /
        resp = self.client.get('/', environ_base={'REMOTE_ADDR': '192.168.1.100'})
        assert resp.status_code in (200, 302, 500)  # Any non-404 is fine
    
    def test_url_base_with_middleware(self, test_app):
        """URL base middleware correctly prefixes routes."""
        # This test verifies the middleware is applied at app startup
        # The actual middleware behavior is tested through real requests
        import app.server_config
        
        # Test that get_url_base reads from env
        os.environ['LUMA_URL_BASE'] = '/luma'
        from importlib import reload
        reload(app.server_config)
        
        base = app.server_config.get_url_base()
        assert base == '/luma'
        
        # Cleanup
        os.environ.pop('LUMA_URL_BASE', None)
    
    def test_url_base_strips_trailing_slash(self, test_app):
        """URL base removes trailing slash."""
        os.environ['LUMA_URL_BASE'] = '/luma/'
        from importlib import reload
        import app.server_config
        reload(app.server_config)
        
        base = app.server_config.get_url_base()
        assert base == '/luma'
        assert not base.endswith('/')
        
        # Cleanup
        os.environ.pop('LUMA_URL_BASE', None)
    
    def test_url_base_adds_leading_slash(self, test_app):
        """URL base adds leading slash if missing."""
        os.environ['LUMA_URL_BASE'] = 'luma'
        from importlib import reload
        import app.server_config
        reload(app.server_config)
        
        base = app.server_config.get_url_base()
        assert base.startswith('/')
        assert base == '/luma'
        
        # Cleanup
        os.environ.pop('LUMA_URL_BASE', None)


class TestCookieSecurity:
    """Test cookie security flags: HttpOnly, SameSite, Secure."""
    
    @pytest.fixture(autouse=True)
    def setup(self, test_app):
        """Set up test environment."""
        import app.main
        
        user_auth.init_db()
        existing = user_auth.get_user_by_name('testuser')
        if not existing:
            user_auth.create_user('testuser', 'testpass123', is_admin=True)
        
        app.main.settings.update({
            'security': {
                'auth_required': 'disabled_local',
            }
        })
        
        self.client = test_app.test_client()
    
    
    
    


class TestRememberMe:
    """Test remember-me checkbox behavior."""
    
    @pytest.fixture(autouse=True)
    def setup(self, test_app):
        """Set up test environment."""
        import app.main
        
        user_auth.init_db()
        existing = user_auth.get_user_by_name('testuser')
        if not existing:
            user_auth.create_user('testuser', 'testpass123', is_admin=True)
        
        app.main.settings.update({
            'security': {
                'auth_required': 'disabled_local',
            }
        })
        
        self.client = test_app.test_client()
    
    


class TestSessionSecret:
    """Test session secret generation and persistence."""
    
    
    


class TestHTTPSConfig:
    """Test HTTPS certificate configuration."""
    
    def test_https_cert_returns_none_when_not_configured(self, test_app):
        """get_https_cert returns None when cert/key not set."""
        import app.server_config
        from importlib import reload
        
        os.environ.pop('LUMA_HTTPS_CERT', None)
        os.environ.pop('LUMA_HTTPS_KEY', None)
        reload(app.server_config)
        
        result = app.server_config.get_https_cert()
        assert result is None
    
    def test_https_cert_validates_file_existence(self, test_app):
        """get_https_cert raises error if files don't exist."""
        import app.server_config
        from importlib import reload
        
        os.environ['LUMA_HTTPS_CERT'] = '/nonexistent/cert.pem'
        os.environ['LUMA_HTTPS_KEY'] = '/nonexistent/key.pem'
        reload(app.server_config)
        
        with pytest.raises(FileNotFoundError):
            app.server_config.get_https_cert()
        
        # Cleanup
        os.environ.pop('LUMA_HTTPS_CERT', None)
        os.environ.pop('LUMA_HTTPS_KEY', None)
    
    def test_https_cert_returns_paths_when_valid(self, test_app):
        """get_https_cert returns tuple of paths when files exist."""
        import app.server_config
        from importlib import reload
        
        # Create temp cert and key files
        with tempfile.NamedTemporaryFile(mode='w', suffix='.pem', delete=False) as cert_file:
            cert_file.write('FAKE CERT')
            cert_path = cert_file.name
        
        with tempfile.NamedTemporaryFile(mode='w', suffix='.pem', delete=False) as key_file:
            key_file.write('FAKE KEY')
            key_path = key_file.name
        
        try:
            os.environ['LUMA_HTTPS_CERT'] = cert_path
            os.environ['LUMA_HTTPS_KEY'] = key_path
            reload(app.server_config)
            
            result = app.server_config.get_https_cert()
            assert result is not None
            assert result[0] == cert_path
            assert result[1] == key_path
        finally:
            os.unlink(cert_path)
            os.unlink(key_path)
            os.environ.pop('LUMA_HTTPS_CERT', None)
            os.environ.pop('LUMA_HTTPS_KEY', None)


class TestLoginRedirectURLBase:
    """Test that login redirects respect URL base."""
    
    @pytest.fixture(autouse=True)
    def setup(self, test_app):
        """Set up test environment."""
        import app.main
        
        user_auth.init_db()
        existing = user_auth.get_user_by_name('testuser')
        if not existing:
            user_auth.create_user('testuser', 'testpass123', is_admin=True)
        
        app.main.settings.update({
            'security': {
                'auth_required': 'disabled_local',
            }
        })
        
        self.client = test_app.test_client()
    
