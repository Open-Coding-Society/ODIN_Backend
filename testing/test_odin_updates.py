""" Tests for the ODIN news and events items.

Run from the repo root:  venv/bin/python -m unittest testing.test_odin_updates
"""
import unittest
from collections import namedtuple
from datetime import date

from model.odin_update import checked_update, pick_updates

Item = namedtuple('Item', 'title kind day')

TODAY = date(2026, 12, 10)
# Oldest date first, as the database sends them
ITEMS = [
    Item('A', 'event', date(2026, 11, 5)),
    Item('B', 'event', date(2026, 12, 1)),
    Item('C', 'press', date(2026, 12, 12)),
    Item('D', 'event', date(2027, 1, 15)),
]


def titles(items):
    return [item.title for item in items]


class PickUpdates(unittest.TestCase):
    def test_one_kind_has_coming_first_then_past_newest_first(self):
        self.assertEqual(titles(pick_updates(ITEMS, 'event', TODAY)), ['D', 'B', 'A'])

    def test_all_keeps_every_kind(self):
        self.assertEqual(titles(pick_updates(ITEMS, 'all', TODAY)), ['C', 'D', 'B', 'A'])

    def test_another_kind_gives_other_items(self):
        self.assertEqual(titles(pick_updates(ITEMS, 'press', TODAY)), ['C'])
        self.assertEqual(pick_updates(ITEMS, 'news', TODAY), [])

    def test_an_item_dated_today_is_still_coming(self):
        self.assertEqual(titles(pick_updates(ITEMS, 'event', date(2026, 12, 1))), ['B', 'D', 'A'])

    def test_today_changes_the_order(self):
        self.assertEqual(titles(pick_updates(ITEMS, 'all', date(2027, 2, 1))), ['D', 'C', 'B', 'A'])

    def test_no_items_gives_an_empty_list(self):
        self.assertEqual(pick_updates([], 'all', TODAY), [])

    def test_the_list_it_was_given_is_not_changed(self):
        before = list(ITEMS)
        pick_updates(ITEMS, 'all', TODAY)
        self.assertEqual(ITEMS, before)


class CheckedUpdate(unittest.TestCase):
    GOOD = {'kind': 'event', 'title': '  A talk  ', 'day': '2027-01-15'}

    def test_a_good_item_is_taken_and_tidied(self):
        values, errors = checked_update(dict(self.GOOD, link='https://example.com/talk', summary=''))
        self.assertIsNone(errors)
        self.assertEqual(values, {'kind': 'event', 'title': 'A talk', 'day': date(2027, 1, 15),
                                  'link': 'https://example.com/talk', 'summary': None})

    def test_each_bad_field_is_named(self):
        values, errors = checked_update({'kind': 'party', 'title': ' ', 'day': 'soon', 'link': 'http://example.com'})
        self.assertIsNone(values)
        self.assertEqual(sorted(errors), ['day', 'kind', 'link', 'title'])

    def test_missing_fields_are_named(self):
        self.assertEqual(sorted(checked_update({})[1]), ['day', 'kind', 'title'])

    def test_a_key_that_is_not_part_of_an_item_is_refused(self):
        self.assertIn('id', checked_update(dict(self.GOOD, id=4))[1])

    def test_a_title_that_is_too_long_is_refused(self):
        self.assertIn('title', checked_update(dict(self.GOOD, title='x' * 121))[1])

    def test_a_day_that_is_not_text_is_refused(self):
        self.assertIn('day', checked_update(dict(self.GOOD, day=20270115))[1])

    def test_a_day_in_another_shape_is_refused(self):
        for day in ('20270115', '2027-W01-1', '0001-01-01', '2027-1-5', '2027-01-15T10:00'):
            self.assertIn('day', checked_update(dict(self.GOOD, day=day))[1], day)


if __name__ == '__main__':
    unittest.main()
