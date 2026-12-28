"""Settings > Connectors: Web Push (owner only), and one device's own switch.

GET  /api/settings/connectors/webpush
PUT  /api/settings/connectors/webpush        {enabled?, vapid_email?}
POST /api/settings/connectors/webpush/test  send a test push (mocked in tests)
POST /api/push/unsubscribe  {endpoint}       the owner or the service key (SmartHome's phone app)
POST /api/push/test         {endpoint}       the same; reaches that device only

Same notifications.web_push.* keys as prod Services > Web Push Notifications.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Tuple

from flask import Blueprint, jsonify, request

from app.route_helpers import no_store, throttled

logger = logging.getLogger(__name__)

bp = Blueprint('webpush_connector', __name__)
_cfg: Dict[str, Any] = {}

EMAIL_MAX = 320
_tests: Dict[Tuple[Any, str], list] = {}


def init(*, settings, owner_or_error: Callable) -> None:
    _cfg.update(settings=settings, owner_or_error=owner_or_error)


def view() -> Dict[str, Any]:
    s = _cfg['settings']
    email = str(s.get('notifications.web_push.vapid_email') or '').strip()
    return {
        'enabled': bool(s.get('notifications.web_push.enabled')),
        'vapid_email': email,
    }


def _clean_email(raw: Any) -> Optional[str]:
    if raw is None:
        return ''
    if not isinstance(raw, str):
        return None
    v = raw.strip()
    if len(v) > EMAIL_MAX:
        return None
    if any(ord(c) < 32 or ord(c) == 127 for c in v):
        return None
    return v


@bp.route('/api/settings/connectors/webpush', methods=['GET'])
def webpush_get():
    _user, err = _cfg['owner_or_error']()
    if err:
        return err
    return no_store(jsonify(view()))


@bp.route('/api/settings/connectors/webpush', methods=['PUT'])
def webpush_save():
    _user, err = _cfg['owner_or_error']()
    if err:
        return err
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        return no_store(jsonify({'error': 'Invalid'}), 400)
    patch: Dict[str, Any] = {}
    if 'enabled' in body:
        if not isinstance(body['enabled'], bool):
            return no_store(jsonify({'error': 'Invalid', 'fields': {'enabled': 'Invalid'}}), 400)
        patch['enabled'] = body['enabled']
    if 'vapid_email' in body:
        email = _clean_email(body.get('vapid_email'))
        if email is None:
            return no_store(jsonify({'error': 'Invalid', 'fields': {'vapid_email': 'Invalid'}}), 400)
        patch['vapid_email'] = email
    if not patch:
        return no_store(jsonify(view()))
    ok, problems = _cfg['settings'].update({'notifications': {'web_push': patch}})
    if not ok:
        logger.warning('Web Push settings rejected (%d problems)', len(problems))
        return no_store(jsonify({'error': "Couldn't save"}), 400)
    logger.info('Web Push connector saved (enabled=%s)', view().get('enabled'))
    return no_store(jsonify(view()))


@bp.route('/api/settings/connectors/webpush/test', methods=['POST'])
def webpush_test():
    user, err = _cfg['owner_or_error']()
    if err:
        return err
    if throttled(_tests, user.get('id'), 'webpush-test'):
        return no_store(jsonify({'ok': False, 'error': 'Rate limited'}))
    try:
        from app.push_service import send_push_notification, get_subscription_count
        count = get_subscription_count()
        if count == 0:
            return no_store(jsonify({'ok': False, 'error': 'No subscribers'}))
        # Prod Services test copy.
        sent = send_push_notification(
            title='Test Movie (2025) added!',
            body='Tap to view details',
            tag='test',
            url='/',
        )
        if not sent:
            return no_store(jsonify({'ok': False, 'error': 'Push disabled'}))
        return no_store(jsonify({'ok': True, 'message': f'Sent to {count} subscriber(s)'}))
    except Exception as e:
        logger.warning('Web Push test failed (%s)', type(e).__name__)
        return no_store(jsonify({'ok': False, 'error': 'Unexpected response'}))


def _device_or_error():
    """(endpoint, None) of the subscription a companion or the owner names; else (None, error response)."""
    from app import start_flow
    if not start_flow.service_key_request():
        _user, err = _cfg['owner_or_error']()
        if err:
            return None, err
    body = request.get_json(silent=True)
    endpoint = body.get('endpoint') if isinstance(body, dict) else None
    if not isinstance(endpoint, str) or not endpoint:
        return None, no_store(jsonify({'ok': False, 'error': 'Invalid'}), 400)
    return endpoint, None


@bp.route('/api/push/unsubscribe', methods=['POST'])
def push_unsubscribe():
    endpoint, err = _device_or_error()
    if err:
        return err
    from app.push_service import remove_subscription
    try:
        return no_store(jsonify({'ok': True, 'removed': remove_subscription(endpoint)}))
    except OSError as e:
        logger.error('Push unsubscribe failed (%s)', type(e).__name__)
        return no_store(jsonify({'ok': False, 'error': "Couldn't save"}), 500)


@bp.route('/api/push/test', methods=['POST'])
def push_test_device():
    endpoint, err = _device_or_error()
    if err:
        return err
    if throttled(_tests, 'device', 'webpush-test'):
        return no_store(jsonify({'ok': False, 'error': 'Rate limited'}), 429)
    from app.push_service import send_push_to_device
    if not send_push_to_device(endpoint, 'Notifications are on', 'This phone will hear when something is added.', tag='test'):
        return no_store(jsonify({'ok': False, 'error': 'Not subscribed'}), 404)
    return no_store(jsonify({'ok': True}))
