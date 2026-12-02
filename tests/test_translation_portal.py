from tests.fixtures_local import CatalogCase

from civic_talks.contracts import CourseSlotReader
from civic_talks.translation_bookings import READY, REJECTED


class TestTranslationPortal(CatalogCase):

    def _healthy_catalog(self):
        # Bring expected turnout inside room capacity and free translation seats.
        upserts = []
        for record in self.sample['initial']['upsert']:
            fixed = dict(record)
            fixed['expected_turnout'] = min(float(fixed['seats'] - 1), fixed['expected_turnout'])
            fixed['translation_reserved'] = 0
            upserts.append(fixed)
        self.portal.talk_registry.publish({
            'base': 1,
            'operation_id': 'translation-healthy',
            'upsert': upserts,
        })

    def _body(self, directed=4, walkup=6):
        return {
            'at': self.talk_as_of,
            'query': 'renter workshop neighborhood:river',
            'options': {
                'neighborhood': 'river',
                'translation_booking': {
                    'directed_requests': directed,
                    'walkup_requests': walkup,
                },
            },
        }

    def test_portal_issues_a_ready_slate_from_published_snapshot(self):
        self._healthy_catalog()
        slate = self.portal.translation_slate(self._body(), self.reader)
        self.assertEqual(slate['state'], READY)
        self.assertTrue(slate['items'])
        for item in slate['items']:
            self.assertGreaterEqual(item['row_version'], 1)
            self.assertGreaterEqual(item['available_translation_seats'],
                                    item['directed_seats'] + item['walkup_seats'])
            self.assertNotIn('talk_context', item)

    def test_seed_catalog_refuses_when_turnout_forecast_exceeds_room(self):
        slate = self.portal.translation_slate(self._body(), self.reader)
        self.assertEqual(slate['state'], REJECTED)
        self.assertEqual(slate['items'], [])
        self.assertIn('expected-turnout-over-capacity', slate['reasons'])

    def test_future_observation_excludes_seats_in_integration(self):
        self._healthy_catalog()
        # Republish one river session with a reading stamped after the query moment.
        record = {key: value for key, value in self.talk_record().items() if not key.startswith('_')}
        record['expected_turnout'] = 20.0
        record['plan_attendance_updated_at'] = self.talk_as_of + 999
        self.portal.talk_registry.publish({
            'base': 2,
            'operation_id': 'late-reading',
            'upsert': [record],
        })
        slate = self.portal.translation_slate(self._body(directed=1, walkup=0), self.reader)
        target = next(item for item in slate['items']
                      if item['opening_session'] == record['id']) if slate['items'] else None
        # The late-reading session contributes no current seats and stays off the slate.
        self.assertTrue(all(item['opening_session'] != record['id'] for item in slate['items']))

    def test_revision_pins_the_slate_to_a_named_release(self):
        self._healthy_catalog()
        body = self._body()
        body['revision'] = 1
        slate = self.portal.translation_slate(body, CourseSlotReader('pinned', ('public',)))
        self.assertEqual(slate['release'], 1)
