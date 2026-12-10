from datetime import date
from flask import Blueprint, request
import requests
from flask_restful import Api, Resource
from __init__ import db
from api.authorize import token_required
from api.request_body import json_object
from model import account_types
from model.odin_message import checked_message, contact_allowed
from model.odin_pilot import OdinPilot, build_follow_up_queue

odin_pilots_api = Blueprint('odin_pilots', __name__, url_prefix='/api/odin')
api = Api(odin_pilots_api)


class PilotRequests(Resource):
    def post(self):
        body = dict(json_object())
        organization = body.pop('organization', None)
        wants_chat = body.pop('reply_channel', 'email')
        if wants_chat not in ('email', 'chat'):
            return {'message': 'Choose email or OCS chat.'}, 400
        values, errors = checked_message(body)
        if not isinstance(organization, str) or not 1 <= len(organization.strip()) <= 120:
            return {'message': 'Enter an organization of up to 120 characters.'}, 400
        if errors:
            return {'message': 'Check your name, email and request.', 'errors': errors}, 400
        if not contact_allowed(request.headers.get('X-Real-IP') or request.remote_addr or 'unknown'):
            return {'message': 'Request limit reached. Please try again later.'}, 429
        person_id = None
        if wants_chat == 'chat':
            person, code = ocs_person()
            if code != 200:
                return person, code
            person_id = person['id']
        inquiry = OdinPilot(organization=organization.strip(), ocs_person_id=person_id, **values)
        db.session.add(inquiry)
        db.session.commit()
        return {'id': inquiry.id, 'reply_channel': 'chat' if person_id else 'email'}, 201

    @token_required(account_types.admin_role())
    def get(self):
        inquiries = OdinPilot.query.order_by(OdinPilot.id.desc()).all()
        return {'requests': [row.read() for row in inquiries],
                'attention': build_follow_up_queue(inquiries, date.today())}, 200, {'Cache-Control': 'no-store'}


class PilotUpdate(Resource):
    @token_required(account_types.admin_role())
    def put(self, request_id):
        body = json_object()
        status = body.get('status')
        if status not in ('new', 'contacted', 'closed'):
            return {'message': 'Choose a valid status.'}, 400
        due = None
        if status == 'contacted':
            try:
                due = date.fromisoformat(body.get('follow_up'))
            except (TypeError, ValueError):
                return {'message': 'Choose a follow-up date for a contacted request.'}, 400
        row = db.session.get(OdinPilot, request_id)
        if row is None:
            return {'message': 'Request not found.'}, 404
        row.status, row.follow_up = status, due
        db.session.commit()
        return row.read()


api.add_resource(PilotRequests, '/pilots')
api.add_resource(PilotUpdate, '/pilots/<int:request_id>')


# OCS owns the login and chat. Forward only its HttpOnly cookie to its fixed API;
# never accept a requester id from the browser or store the cookie in our database.
OCS_API = 'https://spring.opencodingsociety.com'


def ocs_request(path, method='GET', body=None):
    token = request.cookies.get('jwt_java_spring')
    if not token:
        return {'message': 'Sign in to OCS, then check your chat connection.'}, 401
    try:
        response = requests.request(method, OCS_API + path,
            cookies={'jwt_java_spring': token}, json=body, timeout=4,
            allow_redirects=False)
        if response.status_code == 401:
            return {'message': 'Your OCS sign-in expired. Sign in again or choose email replies.'}, 401
        if response.status_code == 403:
            return {'message': 'OCS does not allow this chat. Use email to reply instead.'}, 403
        if response.status_code not in (200, 201):
            return {'message': 'OCS chat is unavailable. Try again or choose email replies.'}, 503
        return response.json(), 200
    except (requests.RequestException, ValueError):
        return {'message': 'OCS chat is unavailable. Try again or choose email replies.'}, 503


def ocs_person():
    person, code = ocs_request('/api/person/get')
    if code != 200:
        return person, code
    if not isinstance(person, dict) or type(person.get('id')) is not int or person['id'] <= 0 or not person.get('uid'):
        return {'message': 'Could not verify your OCS account. Choose email or try again.'}, 503
    return {'id': person['id'], 'name': person.get('name') or person['uid']}, 200


class ChatAccount(Resource):
    def get(self):
        body, code = ocs_person()
        return body, code, {'Cache-Control': 'no-store'}


class PilotChat(Resource):
    @token_required(account_types.admin_role())
    def post(self, request_id):
        row = db.session.get(OdinPilot, request_id)
        if row is None:
            return {'message': 'Request not found.'}, 404
        if not row.ocs_person_id:
            return {'message': 'This visitor chose email replies.'}, 400
        person, code = ocs_person()
        if code != 200:
            return person, code
        if person['id'] == row.ocs_person_id:
            return {'message': 'This request belongs to your OCS account. Use a different admin account to reply.'}, 400
        conversation, code = ocs_request('/api/dm/conversations', 'POST',
            {'otherPersonIds': [row.ocs_person_id]})
        if code != 200:
            return conversation, code
        if not isinstance(conversation, dict) or type(conversation.get('id')) is not int or conversation['id'] <= 0:
            return {'message': 'OCS did not return a conversation. Try again.'}, 503
        return {'url': 'https://pages.opencodingsociety.com/dm?dm=' + str(conversation['id'])}, 200


api.add_resource(ChatAccount, '/chat/account')
api.add_resource(PilotChat, '/pilots/<int:request_id>/chat')
