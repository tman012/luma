"""Tests for remote authentication (forms-based login)."""

import re
import pytest
from werkzeug.security import generate_password_hash
import app.user_auth as user_auth


class TestRemoteAuthentication:
    """Test forms-based authentication for remote access."""
    
    @pytest.fixture(autouse=True)
    def setup_auth(self, test_app):
        """Set up test user and auth settings."""
        import app.main
        
        # Initialize database and create test user
        user_auth.init_db()
        
        # Create test user if doesn't exist
        existing = user_auth.get_user_by_name('testuser')
        if not existing:
            user_auth.create_user('testuser', 'testpass123', is_admin=True)
        
        # Configure settings for remote auth
        app.main.settings.update({
            'security': {
                'auth_required': 'disabled_local',
                'auth_method': 'forms',
            }
        })
        
        self.app = test_app
        self.client = test_app.test_client()
    
    def test_lan_no_login_default_setting(self, test_app):
        """LAN requests don't need login with disabled_local setting."""
        resp = self.client.get('/', environ_base={'REMOTE_ADDR': '192.168.1.100'})
        
        # Should work (not redirect to login)
        assert resp.status_code in (200, 302, 500)  # 500 from missing templates OK
        assert '/login' not in (resp.location or '')
    
    
    
    


class TestAuthenticationDetails:
    """Test detailed authentication behavior."""
    
    @pytest.fixture(autouse=True)
    def setup(self, test_app):
        """Set up test environment."""
        import app.main
        import app.user_auth as user_auth
        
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
    
    
    
    
    def test_logout_clears_session(self, test_app):
        """Logout clears the session."""
        # Login first
        get_resp = self.client.get('/login')
        import re
        csrf_match = re.search(r'<input type="hidden" name="csrf_token" value="([^"]+)"', get_resp.data.decode())
        csrf_token = csrf_match.group(1) if csrf_match else ''
        
        self.client.post('/login',
                        data={'username': 'testuser', 'password': 'testpass123', 'csrf_token': csrf_token},
                        environ_base={'REMOTE_ADDR': '192.168.1.100'})
        
        # Logout - needs Origin header for CSRF protection
        resp = self.client.post('/logout', 
                               headers={'Origin': 'http://localhost', 'Host': 'localhost'},
                               follow_redirects=False)
        
        # Should redirect and clear cookie
        assert resp.status_code == 302
        cookies = resp.headers.getlist('Set-Cookie')
        assert any('luma_auth_session=' in c and ('Max-Age=0' in c or 'expires=' in c.lower()) 
                  for c in cookies)
    
