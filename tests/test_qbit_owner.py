"""Luma's own grabs are known by their qBittorrent tag (LUMA_QBIT_TAG, default 'luma-movies')."""

import pytest

from app import qbit_owner


@pytest.mark.parametrize('raw,expect', [('', 'luma-movies'), ('qa-box', 'qa-box'), ('bad,tag', 'luma-movies'),
                                        ('x' * 65, 'luma-movies'), (' spaced name ', 'spaced name'),
                                        ('luma', 'luma-movies'), ('Radarr', 'luma-movies'), ('sonarr', 'luma-movies')])
def test_tag_name(monkeypatch, raw, expect):
    monkeypatch.setenv('LUMA_QBIT_TAG', raw)
    assert qbit_owner.tag_name() == expect


def test_is_luma_torrent_shapes():
    assert qbit_owner.is_luma_torrent({'tags': 'a,luma-movies'})
    assert qbit_owner.is_luma_torrent({'tags': ['LUMA-MOVIES']})
    assert not qbit_owner.is_luma_torrent({'category': ' Luma-Movies '})   # only the tag counts
    assert not qbit_owner.is_luma_torrent({'tags': '', 'category': 'luma-movies'})
    assert not qbit_owner.is_luma_torrent({'tags': 'luma-moviesing', 'category': 'luma'})
    assert not qbit_owner.is_luma_torrent({})
    assert not qbit_owner.is_luma_torrent(None)
