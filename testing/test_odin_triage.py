""" Tests for the Messages inbox's triage: the topic each message gets, and the search and filters.

Run from the repo root:  venv/bin/python -m unittest testing.test_odin_triage
The triage and topic tests need no database: they are given plain dicts written here. The API
tests run the real app against a throwaway SQLite database, so the local one is never touched.
"""
import os
import secrets
import tempfile
import unittest

from model.odin_message import topic_for, triage_messages


def message(name, text, topic, status):
    return {'name': name, 'message': text, 'topic': topic, 'status': status}


# Newest first, as the backend sends them
A = message('A', 'Our team would like to try this before the season', 'pilot', 'new')
B = message('B', 'Cool site! Is there an app version?', 'general', 'new')
C = message('C', 'Team discount, click here', 'pilot', 'spam')
D = message('D', 'Our hospital wants a trial', 'pilot', 'handled')
INBOX = [A, B, C, D]
ALL_COUNTS = {'pilot': 3, 'school': 0, 'press': 0, 'general': 1}


def names(messages):
    return [msg['name'] for msg in messages]


class TriageMessages(unittest.TestCase):
    def test_all_hides_only_spam_and_keeps_newest_first(self):
        results, counts = triage_messages(INBOX, '', 'all', 'all')
        self.assertEqual(names(results), ['A', 'B', 'D'])
        self.assertEqual(counts, ALL_COUNTS)

    def test_search_and_topic_together(self):
        results, counts = triage_messages(INBOX, 'team', 'pilot', 'all')
        self.assertEqual(names(results), ['A'])
        self.assertEqual(counts, ALL_COUNTS)

    def test_search_ignores_capitals(self):
        results, counts = triage_messages(INBOX, 'TEAM', 'pilot', 'all')
        self.assertEqual(names(results), ['A'])
        self.assertEqual(counts, ALL_COUNTS)

    def test_spam_shows_when_asked_for(self):
        results, counts = triage_messages(INBOX, '', 'all', 'spam')
        self.assertEqual(names(results), ['C'])
        self.assertEqual(counts, ALL_COUNTS)

    def test_a_topic_with_no_messages_gives_an_empty_list(self):
        results, counts = triage_messages(INBOX, '', 'school', 'all')
        self.assertEqual(results, [])
        self.assertEqual(counts, ALL_COUNTS)

    def test_one_status(self):
        self.assertEqual(names(triage_messages(INBOX, '', 'all', 'handled')[0]), ['D'])
        self.assertEqual(names(triage_messages(INBOX, '', 'all', 'new')[0]), ['A', 'B'])

    def test_the_search_looks_at_the_name_too(self):
        self.assertEqual(names(triage_messages([message('Reporter Jo', 'Hi', 'general', 'new')], 'jo', 'all', 'all')[0]), ['Reporter Jo'])

    def test_an_empty_inbox(self):
        results, counts = triage_messages([], '', 'all', 'all')
        self.assertEqual(results, [])
        self.assertEqual(counts, {'pilot': 0, 'school': 0, 'press': 0, 'general': 0})

    def test_a_message_with_no_saved_topic_gets_one(self):
        old = message('E', 'My students want to learn about this', None, 'new')
        results, counts = triage_messages([old], '', 'school', 'all')
        self.assertEqual(names(results), ['E'])
        self.assertEqual(counts['school'], 1)

    def test_a_saved_topic_is_never_overwritten(self):
        # Its words point to pilot, but an Admin filed it as press
        filed = message('F', 'Our team wants a trial', 'press', 'new')
        results, counts = triage_messages([filed], '', 'press', 'all')
        self.assertEqual(names(results), ['F'])
        self.assertEqual(counts, {'pilot': 0, 'school': 0, 'press': 1, 'general': 0})
        self.assertEqual(filed['topic'], 'press')

    def test_the_list_it_was_given_is_not_changed(self):
        before = [dict(msg) for msg in INBOX]
        triage_messages(INBOX, 'team', 'pilot', 'all')
        self.assertEqual(INBOX, before)


class TopicFor(unittest.TestCase):
    def test_a_keyword_inside_a_longer_word(self):
        self.assertEqual(topic_for('my students want to learn about this'), 'school')

    def test_no_keyword_is_general(self):
        self.assertEqual(topic_for('hello there'), 'general')

    def test_capitals_do_not_matter(self):
        self.assertEqual(topic_for('A REPORTER here'), 'press')

    def test_the_first_topic_in_the_list_wins(self):
        self.assertEqual(topic_for('a school team'), 'pilot')


PASSWORD = 'Aa1!' + secrets.token_urlsafe(16)
TRIAGE = '/api/odin/messages/triage'
MESSAGES = '/api/odin/messages'


class TriageEndpoint(unittest.TestCase):
    """The triage and the PUT through the real app, on a throwaway database."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('SECRET_KEY', 'test-odin-triage')
        from sqlalchemy import create_engine
        from __init__ import app, db
        import main  # noqa: F401 - registers every model and blueprint
        from model import account_types
        from model.user import User
        from model.odin_message import OdinMessage, forget_contact_counts
        cls.app, cls.db, cls.OdinMessage, cls.forget = app, db, OdinMessage, staticmethod(forget_contact_counts)
        app.config['TESTING'] = True
        path = os.path.join(tempfile.mkdtemp(prefix='odin-triage-'), 'test.db')
        with app.app_context():
            cls.real_engine = db.engines.get(None)
            db.engines[None] = create_engine(f'sqlite:///{path}')
            db.create_all()
            for uid, role in (('zz_user', 'User'), ('zz_admin', account_types.admin_role())):
                db.session.add(User(name=uid, uid=uid, password=PASSWORD, role=role))
                db.session.commit()
                User.query.filter_by(_uid=uid).first().activate()
        forget_contact_counts()
        visitor = app.test_client()
        for text in ('Our hospital wants a trial', 'Hello there', 'Can a reporter interview you?'):
            visitor.post('/api/odin/contact', json={'name': 'Visitor', 'email': 'v@example.com', 'message': text})
        forget_contact_counts()
        cls.user, cls.admin = cls.signed_in('zz_user'), cls.signed_in('zz_admin')

    @classmethod
    def tearDownClass(cls):
        with cls.app.app_context():
            cls.db.session.remove()
            cls.db.engines[None] = cls.real_engine

    @classmethod
    def signed_in(cls, uid):
        client = cls.app.test_client()
        assert client.post('/login', data={'username': uid, 'password': PASSWORD}).status_code == 302
        return client

    def id_of(self, text):
        with self.app.app_context():
            return self.OdinMessage.query.filter_by(message=text).first().id

    def test_only_an_admin_may_triage(self):
        self.assertEqual(self.app.test_client().get(TRIAGE).status_code, 401)
        self.assertEqual(self.user.get(TRIAGE).status_code, 403)

    def test_each_saved_message_has_its_topic(self):
        answer = self.admin.get(TRIAGE)
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.headers.get('Cache-Control'), 'no-store')
        body = answer.get_json()
        topics = {msg['message']: msg['topic'] for msg in body['messages']}
        self.assertEqual(topics['Hello there'], 'general')
        self.assertEqual(sum(body['counts'].values()), len(body['messages']) + body['spam_count'])
        for key in ('new_count', 'handled_count', 'spam_count'):
            self.assertIsInstance(body[key], int)

    def test_a_bad_topic_or_status_is_refused(self):
        for query, key in (('?topic=sports', 'topic'), ('?status=done', 'status')):
            answer = self.admin.get(TRIAGE + query)
            self.assertEqual(answer.status_code, 400)
            self.assertIn(key, answer.get_json()['errors'])

    def test_a_topic_change_sticks(self):
        message_id = self.id_of('Our hospital wants a trial')
        answer = self.admin.put(MESSAGES, json={'id': message_id, 'topic': 'press'})
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(answer.get_json()['topic'], 'press')
        press = self.admin.get(TRIAGE + '?topic=press').get_json()['messages']
        pilot = self.admin.get(TRIAGE + '?topic=pilot').get_json()['messages']
        self.assertIn(message_id, [msg['id'] for msg in press])
        self.assertNotIn(message_id, [msg['id'] for msg in pilot])

    def test_a_note_is_kept_and_an_empty_one_clears_it(self):
        message_id = self.id_of('Hello there')
        self.assertEqual(self.admin.put(MESSAGES, json={'id': message_id, 'note': 'Sent a brochure'}).get_json()['note'], 'Sent a brochure')
        self.assertIsNone(self.admin.put(MESSAGES, json={'id': message_id, 'note': ''}).get_json()['note'])
        self.assertEqual(self.admin.put(MESSAGES, json={'id': message_id, 'note': 'x' * 1001}).status_code, 400)
        self.assertEqual(self.admin.put(MESSAGES, json={'id': message_id}).status_code, 400)

    def test_handled_records_the_admin_and_spam_is_hidden_then_deleted(self):
        message_id = self.id_of('Can a reporter interview you?')
        handled = self.admin.put(MESSAGES, json={'id': message_id, 'status': 'handled'}).get_json()
        self.assertEqual(handled['handled_by'], 'zz_admin')
        self.assertEqual(self.admin.delete(MESSAGES, json={'id': message_id}).status_code, 400)
        spam = self.admin.put(MESSAGES, json={'id': message_id, 'status': 'spam'}).get_json()
        self.assertIsNone(spam['handled_by'])
        self.assertIsNone(spam['handled_at'])
        shown = [msg['id'] for msg in self.admin.get(TRIAGE).get_json()['messages']]
        self.assertNotIn(message_id, shown)
        self.assertEqual(self.admin.get(MESSAGES).get_json()['spam_count'], 1)
        self.assertEqual(self.user.delete(MESSAGES, json={'id': message_id}).status_code, 403)
        self.assertEqual(self.admin.delete(MESSAGES, json={'id': message_id}).status_code, 200)
        self.assertEqual(self.admin.delete(MESSAGES, json={'id': message_id}).status_code, 404)

    def test_a_visitor_may_choose_a_topic(self):
        self.forget()
        visitor = self.app.test_client()
        sent = visitor.post('/api/odin/contact', json={'name': 'V', 'email': 'v@example.com', 'message': 'Our team, again', 'topic': 'school'})
        self.assertEqual(sent.status_code, 201)
        with self.app.app_context():
            self.assertEqual(self.db.session.get(self.OdinMessage, sent.get_json()['id']).topic, 'school')
        self.assertEqual(visitor.post('/api/odin/contact', json={'name': 'V', 'email': 'v@example.com', 'message': 'Hi', 'topic': 'sports'}).status_code, 400)
        self.forget()


if __name__ == '__main__':
    unittest.main()
