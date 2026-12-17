"""Home card Phase-1 metadata pre-hydration tests (Plex XML + disk meta_cache batch lookup)."""
import xml.etree.ElementTree as ET
from pathlib import Path

from flask import Flask

from app import home_rails, meta_cache


def test_plex_movie_card_carries_phase1_metadata():
    el = ET.fromstring(
        '<Video ratingKey="42" type="movie" title="The Matrix" year="1999" '
        'duration="8160000" contentRating="R" thumb="/library/metadata/42/thumb/1" '
        'art="/library/metadata/42/art/1">'
        '<Genre tag="Action"/><Genre tag="Sci-Fi"/><Genre tag="Thriller"/>'
        '</Video>'
    )
    with Flask(__name__).app_context():
        card = home_rails._card(el)
    assert card is not None
    assert card['duration_ms'] == 8160000
    assert card['content_rating'] == 'R'
    assert card['genres'] == ['Action', 'Sci-Fi']


def test_plex_show_card_carries_phase1_metadata():
    el = ET.fromstring(
        '<Directory ratingKey="99" type="show" title="Andor" year="2022" '
        'contentRating="TV-14" studio="Disney+" childCount="2" '
        'thumb="/library/metadata/99/thumb/1" art="/library/metadata/99/art/1">'
        '<Genre tag="Sci-Fi"/><Genre tag="Drama"/>'
        '</Directory>'
    )
    with Flask(__name__).app_context():
        card = home_rails._card(el)
    assert card is not None
    assert card['content_rating'] == 'TV-14'
    assert card['network'] == 'Disney+'
    assert card['seasons_count'] == 2
    assert card['genres'] == ['Sci-Fi', 'Drama']


def test_with_meta_hydrates_from_disk_meta_cache_without_network(tmp_path: Path, monkeypatch):
    store = meta_cache.MetaCache(tmp_path / 'meta.db')
    store.put('tmdb:movie:603', {
        'runtime': 136,
        'genres': [{'name': 'Action'}, {'name': 'Science Fiction'}, {'name': 'Drama'}],
        'backdrop_path': '/matrix-bd.jpg',
        'release_dates': {
            'results': [{'iso_3166_1': 'US', 'release_dates': [{'certification': 'R'}]}],
        },
    })
    store.put('tmdb:tv:1396', {
        'number_of_seasons': 5,
        'first_air_date': '2008-01-20',
        'genres': [{'name': 'Drama'}],
        'networks': [{'name': 'AMC'}],
        'backdrop_path': '/bb-bd.jpg',
        'content_ratings': {'results': [{'iso_3166_1': 'US', 'rating': 'TV-MA'}]},
    })
    monkeypatch.setattr(meta_cache, 'store', lambda: store)

    cards = [
        {'key': 'tmdb-movie-603', 'type': 'movie', 'title': 'The Matrix', 'subtitle': '1999', 'tmdb_id': 603},
        {'key': 'tmdb-tv-1396', 'type': 'tv', 'title': 'Breaking Bad', 'subtitle': '2008', 'tmdb_id': 1396},
        {'key': 'tmdb-movie-999', 'type': 'movie', 'title': 'Uncached', 'subtitle': '2024', 'tmdb_id': 999},
    ]
    out = home_rails.with_meta(cards)

    assert out[0]['duration_ms'] == 136 * 60_000
    assert out[0]['genres'] == ['Action', 'Science Fiction']
    assert out[0]['content_rating'] == 'R'
    assert out[0]['backdrop_path'] == '/matrix-bd.jpg'

    assert out[1]['seasons_count'] == 5
    assert out[1]['network'] == 'AMC'
    assert out[1]['content_rating'] == 'TV-MA'
    assert out[1]['genres'] == ['Drama']
    assert out[1]['backdrop_path'] == '/bb-bd.jpg'

    # Uncached card is returned untouched
    assert out[2] == cards[2]
