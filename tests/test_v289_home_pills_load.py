"""v289: phone Home pills stay under CW skeleton during load; SW v289."""
import os
import re


def test_sw_v289_or_newer():
    root = os.path.join(os.path.dirname(__file__), '..')
    sw = open(os.path.join(root, 'static', 'sw.js')).read()
    stamp = open(os.path.join(root, 'static', 'sw-stamp.json')).read()
    m = re.search(r"CACHE_VERSION = 'media-kiosk-v(\d+)'", sw)
    assert m and int(m.group(1)) >= 289
    assert f'"cache_version": "media-kiosk-v{m.group(1)}"' in stamp
