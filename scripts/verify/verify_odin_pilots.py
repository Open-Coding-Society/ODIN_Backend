"""Exercise pilot intake and the follow-up queue in a temporary SQLite database."""
from datetime import date, timedelta
from pathlib import Path
import secrets
import sys
import tempfile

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


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as directory:
        verify(directory)
    print('PASS: intake, admin access, scheduling, overdue follow-up and closure')
