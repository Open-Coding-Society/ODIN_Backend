""" Messages visitors send from the ODIN website's contact form """
import re
import threading
import time
from collections import deque
from datetime import datetime

from __init__ import db
from model.odin_seed import TEXT, checked_value

# What a visitor sends. JSON key (also the column name): (what it holds, max length). All are required.
FIELDS = {
    'name': (TEXT, 100),
    'email': (TEXT, 255),
    'message': (TEXT, 2000),
}

# A message is new until an Admin marks it handled, or spam. An Admin can mark it new again.
STATUSES = ('new', 'handled', 'spam')

# What a message is about, so an Admin can answer the trial requests first. 'general' is the
# topic of a message no keyword matched.
TOPICS = ('pilot', 'school', 'press', 'general')

# [topic, its keywords], checked in this order: the first topic with a keyword in the message wins,
# so "a school team" is a pilot. A list, not a dict, so the order is plain to see.
TOPIC_KEYWORDS = [
    ['pilot', ['clinic', 'trial', 'hospital', 'pilot', 'team', 'try']],
    ['school', ['school', 'teacher', 'district', 'student']],
    ['press', ['article', 'interview', 'reporter', 'news']],
]

# The longest private note an Admin can keep on a message (checked in api/odin_contact_api.py)
NOTE_MAX = 1000

# One address, no spaces, an @ and a dot after it. The mail itself is never sent from here, so this
# only catches a typo; an Admin who answers still reads the address.
EMAIL_PATTERN = re.compile(r'[^@\s]+@[^@\s]+\.[^@\s]+')

# How many messages the form takes from one visitor's address, and from everyone, in a window.
# Kept in this process, like the guest limit in api/authorize.py: it stops one visitor flooding the
# inbox, it does not meter it exactly. The total cap holds even for a visitor who changes address.
PER_ADDRESS = (5, 3600)   # 5 messages an hour from one address
TOTAL = (100, 3600)       # 100 messages an hour in all

_sent = {}
_sent_lock = threading.Lock()


def _within(times, limit, window, now):
    while times and now - times[0] >= window:
        times.popleft()
    return len(times) < limit


def contact_allowed(address, now=None):
    """True when the form may take one more message from this address, and counts it."""
    now = time.monotonic() if now is None else now
    with _sent_lock:
        mine = _sent.setdefault(address, deque())
        everyone = _sent.setdefault(None, deque())
        if not (_within(mine, *PER_ADDRESS, now) and _within(everyone, *TOTAL, now)):
            return False
        mine.append(now)
        everyone.append(now)
        if len(_sent) > 1000:  # forget addresses that have gone quiet
            for key in [k for k, v in _sent.items() if k is not None and (not v or now - v[-1] >= PER_ADDRESS[1])]:
                del _sent[key]
    return True


def forget_contact_counts():
    """Clears the counts, for a test that sends many messages."""
    with _sent_lock:
        _sent.clear()


def topic_for(text):
    """The topic of a message: the first topic in TOPIC_KEYWORDS with a keyword in the text, or
    'general'. A plain substring match, so "students" matches "student"."""
    text = text.lower()
    for topic, keywords in TOPIC_KEYWORDS:
        for keyword in keywords:
            if keyword in text:
                return topic
    return 'general'


def triage_messages(messages, search, topic, status):
    """(results, counts) for the Admin's inbox. messages is a list of dicts, as read() gives
    them, newest first; results keeps that order. search is text to look for in the name and
    message, topic and status are one of TOPICS or STATUSES, or 'all'. counts is how many messages
    each topic has, counted before any filter, so the Admin sees the whole inbox's mix."""
    results = []
    counts = {name: 0 for name in TOPICS}
    for msg in messages:
        text = (msg['name'] + ' ' + msg['message']).lower()
        # A message saved before topics were kept has none yet, so it gets one here
        msg_topic = msg.get('topic')
        if not msg_topic:
            msg_topic = topic_for(text)
        counts[msg_topic] += 1

        keep = True
        # The topic filter
        if topic != 'all' and msg_topic != topic:
            keep = False
        # Spam is hidden unless the Admin asks for it
        if status == 'all' and msg['status'] == 'spam':
            keep = False
        # The status filter
        if status != 'all' and msg['status'] != status:
            keep = False
        # The search, which ignores capitals
        if search != '' and search.lower() not in text:
            keep = False
        if keep:
            results.append(msg)
    return results, counts


def checked_message(body, allow_topic=False):
    """(values, errors) from what the form sent. errors is None, or {key: problem} for each key
    that cannot be saved, so the form can say what to fix. With allow_topic the contact form may
    also send a topic the visitor chose; the pilot form, which shares this check, may not."""
    if not isinstance(body, dict):
        return None, {'body': 'must be a JSON object'}
    errors = {}
    allowed = set(FIELDS) | ({'topic'} if allow_topic else set())
    unknown = sorted(set(body) - allowed)
    if unknown:
        errors[unknown[0]] = 'is not part of a message'
    values = {}
    for key, (kind, max_len) in FIELDS.items():
        if body.get(key) is None:
            errors[key] = 'is required'
            continue
        value, problem = checked_value(body[key], kind, max_len)
        if problem:
            errors[key] = problem
        else:
            values[key] = value
    if 'email' in values and not EMAIL_PATTERN.fullmatch(values['email']):
        errors['email'] = 'must be an email address, such as name@example.com'
    # Left out, null or blank means the visitor did not choose, and topic_for picks one
    if allow_topic and body.get('topic') not in (None, ''):
        if body['topic'] in TOPICS:
            values['topic'] = body['topic']
        else:
            errors['topic'] = f"must be one of {', '.join(TOPICS)}"
    return (None, errors) if errors else (values, None)


class OdinMessage(db.Model):
    """
    OdinMessage Model

    One message a visitor sent from the contact page: who sent it, how to answer them, what they
    wrote and when, and whether an Admin has handled it.
    """
    __tablename__ = 'odin_message'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(FIELDS['name'][1]), nullable=False)
    email = db.Column(db.String(FIELDS['email'][1]), nullable=False)
    # Text has no length of its own in the database. checked_message holds it to FIELDS['message'].
    message = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    status = db.Column(db.String(20), nullable=False, default='new')
    handled_at = db.Column(db.DateTime, nullable=True)
    # Each new column allows NULL, so scripts/db_upgrade.py adds it to the live table in place.
    # topic is NULL for a message saved before topics were kept; triage_messages fills it in.
    topic = db.Column(db.String(20), nullable=True)
    note = db.Column(db.Text, nullable=True)
    handled_by = db.Column(db.String(255), nullable=True)

    def __init__(self, values):
        for key in FIELDS:
            setattr(self, key, values[key])
        self.status = 'new'
        # The topic the visitor chose, or else the one its words point to
        self.topic = values.get('topic') or topic_for(values['name'] + ' ' + values['message'])

    def __repr__(self):
        return f"OdinMessage(id={self.id}, status={self.status})"

    def read(self):
        return {'id': self.id, 'name': self.name, 'email': self.email, 'message': self.message,
                'created_at': self.created_at.isoformat() + 'Z', 'status': self.status,
                'handled_at': self.handled_at.isoformat() + 'Z' if self.handled_at else None,
                'topic': self.topic, 'note': self.note, 'handled_by': self.handled_by}

    @staticmethod
    def save(values):
        message = OdinMessage(values)
        db.session.add(message)
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return message

    def mark(self, status, admin=None):
        """Marks the message new, handled or spam. The caller has checked the status is one of
        STATUSES. Handled keeps when and by which Admin; new or spam clears both."""
        self.status = status
        handled = status == 'handled'
        self.handled_at = datetime.utcnow() if handled else None
        self.handled_by = admin if handled else None
        return self._commit()

    def file(self, topic=None, note=None):
        """Changes the topic, the note, or both; None leaves one as it is, and an empty note
        clears it. The caller has checked the note's length."""
        if topic is not None:
            if topic not in TOPICS:
                raise ValueError(f"topic must be one of {', '.join(TOPICS)}")
            self.topic = topic
        if note is not None:
            self.note = note or None
        return self._commit()

    def remove(self):
        """Deletes the message for good. The caller has checked it is spam."""
        db.session.delete(self)
        return self._commit()

    def _commit(self):
        try:
            db.session.commit()
        except Exception:
            db.session.rollback()
            raise
        return self

    @staticmethod
    def newest_first():
        return OdinMessage.query.order_by(OdinMessage.created_at.desc(), OdinMessage.id.desc()).all()


def initOdinMessages():
    """Makes the table if the database does not have it yet, for generate_data. An existing database
    gets it from scripts/db_upgrade.py, which creates every table the models have and it does not."""
    db.create_all()
