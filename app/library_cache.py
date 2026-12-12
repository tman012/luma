"""
Library cache: which episodes of a show Plex has, kept in SQLite for a few minutes so
opening a show doesn't ask Plex every time.
"""

import sqlite3
import logging
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional

logger = logging.getLogger(__name__)


class LibraryCache:
    """The episode ownership cache.

    Cache storage: LUMA_CACHE_DIR environment variable sets the cache root (defaults to /app/cache).
    Library cache uses the 'library' subdirectory within the root.
    """

    def __init__(self, cache_root: Optional[str] = None):
        if cache_root is None:
            from app.paths import cache_dir
            cache_root = str(cache_dir())
        # Use 'library' subdirectory within cache root
        self.cache_dir = Path(cache_root) / 'library'
        try:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError) as e:
            error_msg = (f"library_cache: LUMA_CACHE_DIR={cache_root} not writable "
                        f"(tried to create {self.cache_dir}): {e}")
            logger.error(error_msg)
            raise RuntimeError(error_msg) from e
        self.db_path = self.cache_dir / "library_cache.db"

        # Initialize database
        self._init_database()

    def _init_database(self):
        """Create the cache table"""
        try:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()

            # Create TV episode ownership cache
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS tv_episode_ownership (
                    show_key TEXT,
                    season INTEGER,
                    episode INTEGER,
                    is_owned INTEGER,
                    rating_key INTEGER,
                    runtime INTEGER,
                    cached_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (show_key, season, episode)
                )
            """)

            cursor.execute("""
                CREATE INDEX IF NOT EXISTS idx_tv_episode_show
                ON tv_episode_ownership(show_key)
            """)

            conn.commit()
            conn.close()
            logger.info("Library cache database initialized successfully")

        except Exception as e:
            logger.error(f"Failed to initialize library cache database: {e}")
            try:
                conn.close()
            except Exception:
                pass
            raise

    def get_tv_episode_ownership(self, show_key: str, max_age_seconds: int = 300) -> Dict:
        """Get cached TV episode ownership for a show.

        Returns empty dict if cache is missing or older than max_age_seconds (default 5 min).
        """
        try:
            conn = sqlite3.connect(str(self.db_path))
            conn.row_factory = sqlite3.Row
            cursor = conn.cursor()

            # Check cache freshness first
            cursor.execute("""
                SELECT MAX(cached_at) as latest
                FROM tv_episode_ownership
                WHERE show_key = ?
            """, (show_key,))
            age_row = cursor.fetchone()
            if age_row and age_row['latest']:
                cache_time = datetime.fromisoformat(age_row['latest'])
                age = (datetime.now() - cache_time).total_seconds()
                if age > max_age_seconds:
                    conn.close()
                    return {}  # Cache expired, caller will re-fetch from Plex

            cursor.execute("""
                SELECT season, episode, is_owned, rating_key, runtime
                FROM tv_episode_ownership
                WHERE show_key = ?
            """, (show_key,))

            ownership = {}
            for row in cursor.fetchall():
                key = f"s{row['season']}e{row['episode']}"
                ownership[key] = {
                    'owned': bool(row['is_owned']),
                    'rating_key': row['rating_key'],
                    'runtime': row['runtime']
                }

            conn.close()
            return ownership

        except Exception as e:
            logger.error(f"Error getting TV episode ownership: {e}")
            try:
                conn.close()
            except Exception:
                pass
            return {}

    def update_tv_episode_ownership(self, show_key: str, episodes: Dict):
        """Update TV episode ownership cache for a specific show"""
        try:
            conn = sqlite3.connect(str(self.db_path))
            cursor = conn.cursor()

            # Clear existing entries for this show
            cursor.execute("DELETE FROM tv_episode_ownership WHERE show_key = ?", (show_key,))

            # Insert new episodes
            for ep_key, ep_data in episodes.items():
                # Parse s1e1 format
                if ep_key.startswith('s') and 'e' in ep_key:
                    parts = ep_key[1:].split('e')
                    if len(parts) == 2:
                        season = int(parts[0])
                        episode = int(parts[1])

                        cursor.execute("""
                            INSERT INTO tv_episode_ownership (
                                show_key, season, episode, is_owned, rating_key, runtime
                            ) VALUES (?, ?, ?, ?, ?, ?)
                        """, (
                            show_key, season, episode,
                            1 if ep_data.get('owned') else 0,
                            ep_data.get('rating_key'),
                            ep_data.get('runtime')
                        ))

            conn.commit()
            conn.close()

            logger.info(f"Updated TV episode ownership for {show_key} with {len(episodes)} episodes")

        except Exception as e:
            logger.error(f"Error updating TV episode ownership: {e}")
            try:
                conn.close()
            except Exception:
                pass


# Global instance (lazy initialization)
_library_cache_instance = None

def _get_library_cache():
    """Get or create the global library cache instance."""
    global _library_cache_instance
    if _library_cache_instance is None:
        _library_cache_instance = LibraryCache()
    return _library_cache_instance


class _LibraryCacheLazy:
    """Lazy wrapper for library cache to defer initialization until first use."""
    def __getattr__(self, name):
        return getattr(_get_library_cache(), name)
    
    def __call__(self, *args, **kwargs):
        return _get_library_cache()(*args, **kwargs)


library_cache = _LibraryCacheLazy()
