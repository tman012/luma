"""v295: Recently added TV — one card per show (never episode rating_key)."""
import os
import re
import xml.etree.ElementTree as ET

from app import home_rails


def test_sw_v295_or_newer():
    root = os.path.join(os.path.dirname(__file__), '..')
    sw = open(os.path.join(root, 'static', 'sw.js')).read()
    stamp = open(os.path.join(root, 'static', 'sw-stamp.json')).read()
    m = re.search(r"CACHE_VERSION = 'media-kiosk-v(\d+)'", sw)
    assert m and int(m.group(1)) >= 295
    assert f'"cache_version": "media-kiosk-v{m.group(1)}"' in stamp


def test_home_rails_one_card_per_show_bluey_flood(test_app):
    # 52 Bluey episodes + 1 Andor → 2 cards, Bluey once
    vids = []
    for i in range(52):
        vids.append(
            f'<Video ratingKey="{100+i}" type="episode" title="Ep{i}" '
            f'grandparentTitle="Bluey" grandparentRatingKey="695" '
            f'parentIndex="1" index="{i+1}" '
            f'grandparentThumb="/library/metadata/695/thumb/1" addedAt="{1000+i}"/>'
        )
    vids.append(
        '<Video ratingKey="9001" type="episode" title="Kassa" '
        'grandparentTitle="Andor" grandparentRatingKey="900" '
        'parentIndex="1" index="1" '
        'grandparentThumb="/library/metadata/900/thumb/1" addedAt="2000"/>'
    )
    root = ET.fromstring(f'<MediaContainer>{"".join(vids)}</MediaContainer>')
    with test_app.app_context():
        items = home_rails._items(root)
        assert len(items) == 53
        out = home_rails._one_card_per_show(items)
    titles = [c['title'] for c in out]
    assert titles.count('Bluey') == 1
    assert 'Andor' in titles
    assert len(out) == 2
    # Document order: first Bluey kept, then Andor when first seen.
    assert out[0]['title'] == 'Bluey'
    assert out[1]['title'] == 'Andor'


def test_home_rails_missing_grandparent_rating_key_same_title(test_app):
    vids = [
        f'<Video ratingKey="{100+i}" type="episode" title="Ep{i}" '
        f'grandparentTitle="Bluey" parentIndex="1" index="{i+1}"/>'
        for i in range(10)
    ]
    root = ET.fromstring(f'<MediaContainer>{"".join(vids)}</MediaContainer>')
    with test_app.app_context():
        out = home_rails._one_card_per_show(home_rails._items(root))
    assert len(out) == 1
    assert out[0]['title'] == 'Bluey'
