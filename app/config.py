#!/usr/bin/env python3
"""
Configuration module for Luma
Loads configuration from environment variables
"""

import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

class Config:
    """Configuration settings for the application"""

    # TMDB API
    TMDB_API_KEY = os.environ.get('TMDB_API_KEY', '')

    # qBittorrent settings (managed via settings.json / UI)
    QBITTORRENT_URL = os.environ.get('QBITTORRENT_URL', '')
    QBITTORRENT_USER = os.environ.get('QBITTORRENT_USER', '')
    QBITTORRENT_PASS = os.environ.get('QBITTORRENT_PASS', '')

    # Media paths: what a new install's settings start with
    MOVIES_ROOT = os.environ.get('MOVIES_ROOT', '/media/movies')
    RECENT_ROOT = os.environ.get('RECENT_ROOT', '/media/recent')
    TV_ROOT = os.environ.get('TV_ROOT', '/media/tv')
    TV_4K_ROOT = os.environ.get('TV_4K_ROOT', '/media/tv-4k')
    TV_REMUX_ROOT = os.environ.get('TV_REMUX_ROOT', '/media/tv-remux')
    FULLRIPS_ROOT = os.environ.get('FULLRIPS_ROOT', '/media/fullrips')
    FOURKAY_ROOT = os.environ.get('FOURKAY_ROOT', '/media/4k')

    # Plex settings (from existing config)
    PLEX_URL = os.environ.get('PLEX_URL', '')
    PLEX_TOKEN = os.environ.get('PLEX_TOKEN', '')
    PLEX_ACCOUNT_ID = int(os.environ.get('PLEX_ACCOUNT_ID', '1'))  # Default to account 1 (server owner)

    # Database path (blank: resolved by app.paths.database_path)
    DATABASE_PATH = os.environ.get('DATABASE_PATH', '')
