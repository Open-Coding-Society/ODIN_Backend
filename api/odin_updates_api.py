""" The ODIN website's News and events items """
# Written with the help of an AI tool (Claude Code).
from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Blueprint, request
from flask_restful import Api, Resource

from __init__ import db
from api.authorize import token_required
from api.request_body import json_object
from model import account_types
from model.odin_update import KINDS, OdinUpdate, checked_update, pick_updates

odin_updates_api = Blueprint('odin_updates_api', __name__, url_prefix='/api/odin')
api = Api(odin_updates_api)

# ODIN is in San Diego, so an event stays "coming" until that day ends there, whatever clock the
# server keeps.
ODIN_TIME = ZoneInfo('America/Los_Angeles')


def _today():
    return datetime.now(ODIN_TIME).date()


class OdinUpdatesAPI:
    """
    News and events. Anyone reads the items; an Admin posts and removes them.
    """

    class _Updates(Resource):
        def get(self):
            ''' The items of one kind, or of every kind: /api/odin/updates?kind=event '''
            kind = request.args.get('kind', 'all')
            if kind != 'all' and kind not in KINDS:
                return {'message': f"kind must be all or one of {', '.join(KINDS)}."}, 400
            today = _today()
            shown = pick_updates(OdinUpdate.oldest_first(), kind, today)
            return {'kind': kind, 'today': today.isoformat(), 'updates': [item.read() for item in shown]}

        @token_required(account_types.admin_role())
        def post(self):
            ''' Posts one item: {"kind": "event", "title": "...", "day": "2027-01-15"} '''
            values, errors = checked_update(json_object())
            if errors:
                return {'message': 'The item could not be posted. Check the notes beside the fields.', 'errors': errors}, 400
            return OdinUpdate.save(values).read(), 201

    class _Update(Resource):
        @token_required(account_types.admin_role())
        def delete(self, update_id):
            ''' Removes one item '''
            item = db.session.get(OdinUpdate, update_id)
            if item is None:
                return {'message': 'No item has that number.'}, 404
            item.remove()
            return {'message': 'The item was removed.', 'id': update_id}

    api.add_resource(_Updates, '/updates')
    api.add_resource(_Update, '/updates/<int:update_id>')
