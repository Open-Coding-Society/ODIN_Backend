"""Exercise pilot intake and the follow-up queue in a temporary SQLite database."""
from datetime import date, timedelta
from pathlib import Path
import secrets
import sys
import tempfile
from unittest.mock import patch, Mock
import requests

from sqlalchemy import create_engine

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from __init__ import app, db


def verify(directory):
    with app.app_context():
        db.engines[None] = create_engine(f'sqlite:///{directory}/test.db')
    import main  # registers routes and models
    from model.user import User
    from model import account_types

    password = 'Aa1!' + secrets.token_urlsafe(20)
    with app.app_context():
        db.create_all()
        for uid, role in [('pilot_admin', account_types.admin_role()), ('pilot_member', 'User')]:
            user = User(name=uid, uid=uid, password=password, role=role)
            db.session.add(user)
            db.session.commit()
            user.activate()

    guest, admin, member = (app.test_client() for _ in range(3))
    for client, uid in [(admin, 'pilot_admin'), (member, 'pilot_member')]:
        client.post('/login', data={'username': uid, 'password': password})
    path = '/api/odin/pilots'
    assert guest.get(path).status_code == 401
    assert member.get(path).status_code == 403
    assert guest.post(path, json={}).status_code == 400
    payload = dict(name='Test Trainer', organization='Example School', email='trainer@example.com',
                   message='Can our trainers arrange a pilot?')
    response = guest.post(path, json=payload)
    assert response.status_code == 201, response.data
    key = response.json['id']
    assert admin.get(path).json['attention'] == [key]
    item = f'{path}/{key}'
    assert member.put(item, json={'status': 'closed'}).status_code == 403
    assert admin.put(item, json={'status': 'contacted'}).status_code == 400
    for offset, expected in [(3, []), (0, [key]), (-1, [key])]:
        due = date.today() + timedelta(days=offset)
        assert admin.put(item, json={'status': 'contacted', 'follow_up': due.isoformat()}).status_code == 200
        assert admin.get(path).json['attention'] == expected
    assert admin.put(item, json={'status': 'closed'}).status_code == 200
    result = admin.get(path).json
    assert result['attention'] == [] and result['requests'][0]['status'] == 'closed'

    # No OCS identity supplied by the browser is trusted. Email stays usable offline.
    assert guest.get('/api/odin/chat/account').status_code == 401
    assert guest.post(path, json={**payload, 'reply_channel': 'chat'}).status_code == 401
    assert admin.post(item + '/chat').status_code == 400
    guest.set_cookie('jwt_java_spring', 'test-ocs-cookie')
    good_person = Mock(status_code=200)
    good_person.json.return_value = {'id': 77, 'uid': 'requester', 'name': 'Requester'}
    with patch('api.odin_pilots_api.contact_allowed', return_value=True), patch('api.odin_pilots_api.requests.request') as remote:
        remote.return_value = good_person
        assert guest.get('/api/odin/chat/account').json['id'] == 77
        assert guest.post(path, json={**payload, 'reply_channel': 'chat', 'ocs_person_id': 999}).status_code == 400
        reply = guest.post(path, json={**payload, 'reply_channel': 'chat'})
        assert reply.status_code == 201, reply.data
        chat_item = path + '/' + str(reply.json['id'])
        row = next(r for r in admin.get(path).json['requests'] if r['id'] == reply.json['id'])
        assert row['ocs_person_id'] == 77  # not the forged browser value
        assert guest.post(chat_item + '/chat').status_code == 401
        assert member.post(chat_item + '/chat').status_code == 403
        assert admin.post(chat_item + '/chat').status_code == 401
        admin.set_cookie('jwt_java_spring', 'test-admin-ocs-cookie')
        admin_person = Mock(status_code=200)
        admin_person.json.return_value = {'id': 88, 'uid': 'admin', 'name': 'Admin'}
        conversation = Mock(status_code=200)
        conversation.json.return_value = {'id': 123}
        remote.side_effect = [admin_person, conversation]
        opened = admin.post(chat_item + '/chat')
        assert opened.status_code == 200, opened.data
        assert opened.json['url'] == 'https://pages.opencodingsociety.com/dm?dm=123'
        call = remote.call_args
        assert call.kwargs['json'] == {'otherPersonIds': [77]}
        assert call.kwargs['cookies'] == {'jwt_java_spring': 'test-admin-ocs-cookie'}
        assert call.kwargs['allow_redirects'] is False
        remote.side_effect = requests.Timeout()
        assert guest.post(path, json={**payload, 'reply_channel': 'chat'}).status_code == 503
        assert guest.post(path, json=payload).status_code == 201
        remote.side_effect = None
        remote.return_value = Mock(status_code=401)
        assert guest.post(path, json={**payload, 'reply_channel': 'chat'}).status_code == 401



if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        verify(directory)
    print('PASS: intake, admin access, scheduling, overdue follow-up and closure, verified OCS identity, admin chat access and email fallback')
