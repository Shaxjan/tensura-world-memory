import unittest
import memory as m


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.db = m.open_db(':memory:')
        self.doc = {'source': 'threads_live', 'acquired_at': '2026-12-03T08:00:00+00:00',
                    'complete': False, 'records': [dict(source_key='thread:1', threads_id='1',
                    text='Молли увидела боггарта и испугалась за свою семью', status='published',
                    at='2026-11-30T08:00:00+00:00', format='TXT')]}
        m.ingest(self.db, self.doc)

    def tearDown(self):
        self.db.close()

    def test_idempotent(self):
        self.assertTrue(m.ingest(self.db, self.doc)['unchanged'])
        self.assertEqual(self.db.execute('select count(*) from posts').fetchone()[0], 1)

    def test_unknown_metrics(self):
        self.assertIsNone(m.search(self.db, {'text': 'Молли'})['matches'][0]['metrics'])

    def test_identical(self):
        self.assertEqual(m.check(self.db, {'text': self.doc['records'][0]['text']}, '2026-12-03T08:00:00+00:00')['result'], 'REC')

    def test_episode_paraphrase(self):
        self.db.execute("insert into episodes values('molly-boggart','Боггарт Молли','[]')")
        m.annotate(self.db, 1, {'episode': 'molly-boggart'})
        result = m.check(self.db, {'text': 'Страх матери потерять детей', 'episode': 'molly-boggart'}, '2026-12-03T08:00:00+00:00')
        self.assertEqual(result['result'], 'REC')
        self.assertTrue(result['matches'][0]['same_episode'])

    def test_missing_coverage(self):
        self.assertEqual(m.check(self.db, {'text': 'Новая идея про драконов'})['result'], 'UNK')

    def test_format_not_semantic(self):
        self.assertFalse(m.search(self.db, {'codes': {'format': ['TXT']}})['matches'])

    def test_secondary_character_not_recency(self):
        m.annotate(self.db, 1, {'secondary_characters': ['MOL']})
        self.assertNotEqual(m.check(self.db, {'secondary_characters': ['MOL']})['result'], 'REC')

    def test_planned_included(self):
        self.db.execute("update posts set status='scheduled'")
        self.assertEqual(m.check(self.db, {'text': self.doc['records'][0]['text']}, '2026-12-03T08:00:00+00:00')['result'], 'REC')

    def test_video(self):
        m.annotate(self.db, 1, {'video_id': 'sha256:example'})
        self.assertEqual(m.check(self.db, {'video_id': 'sha256:example'}, '2026-12-03T08:00:00+00:00')['result'], 'REC')

    def test_partial_preserves_text_and_number(self):
        d = dict(self.doc, acquired_at='2026-12-03T09:00:00+00:00', records=[dict(self.doc['records'][0], text=None)])
        m.ingest(self.db, d)
        r = self.db.execute('select * from posts').fetchone()
        self.assertEqual(r['number'], 1)
        self.assertEqual(r['text'], self.doc['records'][0]['text'])

    def test_duplicate_batch_rolls_back(self):
        with self.assertRaises(ValueError):
            m.ingest(self.db, dict(self.doc, records=self.doc['records'] * 2))
        self.assertEqual(self.db.execute('select count(*) from posts').fetchone()[0], 1)

    def test_conflicting_dictionary_code(self):
        self.db.execute("insert into dictionary values('character','MOL','Молли','[]')")
        with self.assertRaises(Exception):
            self.db.execute("insert into dictionary values('character','MOL','Другой персонаж','[]')")

    def test_extend_dictionary(self):
        self.db.execute("insert into dictionary values('character','NEW','Новый персонаж','[]')")
        m.annotate(self.db, 1, {'codes': {'character': ['NEW']}})
        self.assertIn('NEW', m.search(self.db, {'text': 'Молли'})['matches'][0]['hex'])

    def test_empty_source_rejected(self):
        with self.assertRaises(ValueError):
            m.ingest(self.db, dict(self.doc, records=[]))

    def test_old_source_rejected(self):
        with self.assertRaises(ValueError):
            m.ingest(self.db, dict(self.doc, source='legacy_archive'))

    def test_allowed_retest(self):
        d = dict(self.doc, acquired_at='2026-12-03T10:00:00+00:00', records=[dict(self.doc['records'][0],
                 at='2026-10-01T08:00:00+00:00', metrics={'views': 100}, metrics_at='2026-10-05T08:00:00+00:00')])
        m.ingest(self.db, d)
        idea = {'text': self.doc['records'][0]['text'], 'retest_of': 1}
        self.assertEqual(m.check(self.db, idea, '2026-12-03T08:00:00+00:00')['result'], 'RET')
        m.annotate(self.db, 1, {'video_id': 'same-video'})
        self.assertEqual(m.check(self.db, dict(idea, video_id='same-video'), '2026-12-03T08:00:00+00:00')['result'], 'REC')

    def test_metric_history(self):
        for i in [1, 2]:
            d = dict(self.doc, acquired_at=f'2026-12-03T0{i}:00:00+00:00', records=[dict(self.doc['records'][0],
                metrics={'views': i*100, 'follows': None}, metrics_at=f'2026-12-03T0{i}:00:00+00:00')])
            m.ingest(self.db, d)
        self.assertEqual(self.db.execute('select count(*) from metrics').fetchone()[0], 2)

    def test_invalid_batch_rolls_back(self):
        bad = dict(self.doc['records'][0], source_key='thread:2', threads_id='2', status='fake')
        with self.assertRaises(ValueError):
            m.ingest(self.db, dict(self.doc, records=[dict(bad, status='published'), dict(bad, source_key='thread:3', threads_id='3')]))
        self.assertEqual(self.db.execute('select count(*) from posts').fetchone()[0], 1)


if __name__ == '__main__':
    unittest.main()
