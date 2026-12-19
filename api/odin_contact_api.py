from flask import Blueprint, g, request
from flask_restful import Api, Resource
from api.authorize import token_required
from api.request_body import json_object
from __init__ import db
from model import account_types
from model.odin_message import (NOTE_MAX, STATUSES, TOPICS, OdinMessage, checked_message, checked_pilot,
                                contact_allowed, triage_messages)
from model.odin_pilot import OdinPilot

# The longest search the triage takes; anything longer is cut, not refused
SEARCH_MAX = 100

odin_contact_api = Blueprint('odin_contact_api', __name__, url_prefix='/api/odin')
api = Api(odin_contact_api)


def _status_counts(messages):
    """How many messages in the whole inbox are new, handled and spam."""
    return {f'{status}_count': sum(1 for message in messages if message['status'] == status) for status in STATUSES}


def _visitor_address():
    """The visitor's address. On the class server Nginx is the only way in, and it sets X-Real-IP
    to the address it was reached from (nginx_odin_api.conf), so that is the visitor's. On a
    laptop there is no Nginx and the request's own address is the visitor's."""
    return request.headers.get('X-Real-IP') or request.remote_addr or 'unknown'


class OdinContactAPI:
    """
    The contact form. A visitor needs no account to send a message; an Admin reads every message
    and marks each one handled.
    """

    class _Contact(Resource):
        def post(self):
            ''' Saves one message from the contact form: name, email, message and an optional topic.
            A pilot request (topic pilot) also gives the organization and, if the visitor says,
            the kind of organization, about how many athletes and when the season starts, and
            makes a request in the admin page's Pilot requests too. '''
            body = dict(json_object())
            pilot_keys = {'organization', 'kind', 'athletes', 'season'}
            pilot_body = {key: body.pop(key) for key in list(body) if key in pilot_keys}
            values, errors = checked_message(body)
            details = None
            if body.get('topic') == 'pilot':
                details, pilot_errors = checked_pilot(pilot_body)
                if pilot_errors:
                    errors = {**(errors or {}), **pilot_errors}
            elif pilot_body:
                errors = {**(errors or {}), next(iter(sorted(pilot_body))): 'is only for a pilot request'}
            if errors:
                return {'message': 'The message could not be sent. Check the notes beside the fields.', 'errors': errors}, 400
            # Counted only once the message is usable, so a visitor fixing a typo is not held back
            if not contact_allowed(_visitor_address()):
                return {'message': 'Too many messages were sent from here. Try again in an hour, or call or email us.'}, 429, {'Retry-After': '3600'}
            message = OdinMessage.save(values)
            if details is not None:
                pilot = OdinPilot(name=values['name'], email=values['email'], message=values['message'], **details)
                db.session.add(pilot)
                try:
                    db.session.commit()
                except Exception:
                    db.session.rollback()
                    raise
            return {'message': 'Thank you. Your message was sent.', 'id': message.id}, 201

    class _Messages(Resource):
        @token_required(account_types.admin_role())
        def get(self):
            ''' Every message, newest first, and how many are new, handled and spam '''
            messages = [message.read() for message in OdinMessage.newest_first()]
            return {**_status_counts(messages), 'messages': messages}

        @token_required(account_types.admin_role())
        def put(self):
            ''' Changes one message's status, topic or note: {"id": 3, "status": "handled"},
            {"id": 3, "topic": "press"} or {"id": 3, "note": "Called back"}, or several at once '''
            body = json_object()
            message_id = body.get('id')
            errors = {}
            if isinstance(message_id, bool) or not isinstance(message_id, int):
                errors['id'] = 'must be the number of a message'
            changes = [key for key in ('status', 'topic', 'note') if key in body]
            if not changes:
                errors['status'] = 'send a status, a topic or a note to change'
            if 'status' in body and body['status'] not in STATUSES:
                errors['status'] = f"must be one of {', '.join(STATUSES)}"
            if 'topic' in body and body['topic'] not in TOPICS:
                errors['topic'] = f"must be one of {', '.join(TOPICS)}"
            # An empty note clears it
            if 'note' in body and (not isinstance(body['note'], str) or len(body['note']) > NOTE_MAX):
                errors['note'] = f'must be text of up to {NOTE_MAX} characters'
            unknown = sorted(set(body) - {'id', 'status', 'topic', 'note'})
            if unknown:
                errors[unknown[0]] = 'cannot be changed here'
            if errors:
                return {'message': 'The message could not be updated.', 'errors': errors}, 400
            message = db.session.get(OdinMessage, message_id)
            if message is None:
                return {'message': 'No message has that number.'}, 404
            if 'topic' in body or 'note' in body:
                note = body.get('note')
                message.file(topic=body.get('topic'), note=note.strip() if note is not None else None)
            if 'status' in body:
                # The Admin who marked it, so another Admin knows who answered
                message.mark(body['status'], admin=g.current_user.uid)
            return message.read()

        @token_required(account_types.admin_role())
        def delete(self):
            ''' Deletes one message marked spam, for good: {"id": 3}. Any other message is kept '''
            body = json_object()
            message_id = body.get('id')
            if isinstance(message_id, bool) or not isinstance(message_id, int) or set(body) != {'id'}:
                return {'message': 'The message could not be deleted.', 'errors': {'id': 'send only the number of a message'}}, 400
            message = db.session.get(OdinMessage, message_id)
            if message is None:
                return {'message': 'No message has that number.'}, 404
            if message.status != 'spam':
                return {'message': 'Only a message marked spam can be deleted.'}, 400
            message.remove()
            return {'message': 'The message was deleted.', 'id': message_id}

    class _Triage(Resource):
        @token_required(account_types.admin_role())
        def get(self):
            ''' The messages that match ?search=&topic=&status=, newest first, with each topic's
            count and the whole inbox's new, handled and spam counts. Spam shows only when asked for '''
            search = request.args.get('search', '').strip()[:SEARCH_MAX]
            topic = request.args.get('topic', 'all')
            status = request.args.get('status', 'all')
            errors = {}
            if topic != 'all' and topic not in TOPICS:
                errors['topic'] = f"must be all or one of {', '.join(TOPICS)}"
            if status != 'all' and status not in STATUSES:
                errors['status'] = f"must be all or one of {', '.join(STATUSES)}"
            if errors:
                return {'message': 'The messages could not be filtered.', 'errors': errors}, 400
            messages = [m.read() for m in OdinMessage.newest_first()]
            results, counts = triage_messages(messages, search, topic, status)
            return {'messages': results, 'counts': counts, **_status_counts(messages)}, 200, {'Cache-Control': 'no-store'}

    api.add_resource(_Contact, '/contact')
    api.add_resource(_Messages, '/messages')
    api.add_resource(_Triage, '/messages/triage')
