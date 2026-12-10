from datetime import date
from flask import Blueprint, request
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
        values, errors = checked_message(body)
        if not isinstance(organization, str) or not 1 <= len(organization.strip()) <= 120:
            return {'message': 'Enter an organization of up to 120 characters.'}, 400
        if errors:
            return {'message': 'Check your name, email and request.', 'errors': errors}, 400
        if not contact_allowed(request.headers.get('X-Real-IP') or request.remote_addr or 'unknown'):
            return {'message': 'Request limit reached. Please try again later.'}, 429
        inquiry = OdinPilot(organization=organization.strip(), **values)
        db.session.add(inquiry)
        db.session.commit()
        return {'id': inquiry.id}, 201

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
