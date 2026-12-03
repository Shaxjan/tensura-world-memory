import unittest
import memory
import sync
from catalog import classify


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.db=memory.open_db(':memory:')
        self.row={'source_key':'new:1','status':'scheduled','text':'Биннс умер и продолжил вести урок истории магии',
                  'at':'2026-12-03T08:00:00+00:00','format':'TXT'}
        self.doc={'source':'threads_live','acquired_at':'2026-12-03T09:00:00+00:00','records':[self.row]}
        memory.ingest(self.db,self.doc)

    def tearDown(self):self.db.close()

    def test_scheduled_becomes_published(self):
        fresh=dict(self.doc,records=[dict(self.row,source_key='live:7',threads_id='7',status='published',at='2026-12-03T08:00:01Z')])
        result=sync.reconcile(self.db,fresh)
        self.assertTrue(result[0]['accepted']);self.assertGreater(result[0]['confidence'],.9)
        self.assertEqual(self.db.execute('select count(*) from posts').fetchone()[0],1)
        self.assertEqual(self.db.execute('select status from posts').fetchone()[0],'published')

    def test_edit_preserved(self):
        fresh=dict(self.doc,records=[dict(self.row,text=self.row['text']+' даже после смерти')])
        memory.ingest(self.db,fresh)
        self.assertEqual(self.db.execute('select count(*) from revisions').fetchone()[0],1)

    def test_explicit_cancellation(self):
        memory.ingest(self.db,dict(self.doc,records=[dict(self.row,status='cancelled')]))
        self.assertEqual(self.db.execute('select status from posts').fetchone()[0],'cancelled')

    def test_empty_snapshot_does_not_remove_known(self):
        sync.reconcile(self.db,dict(self.doc,records=[]))
        self.assertEqual(self.db.execute('select count(*) from posts').fetchone()[0],1)

    def test_cat_is_not_nightmare_or_relative_pronoun(self):
        self.assertNotIn('CAT',classify('который увидел кошмар','TXT')['codes'].get('direction',[]))
        self.assertIn('CAT',classify('Посвящается коту и всем кошечкам','TXT')['codes'].get('direction',[]))

    def test_narrative_is_not_identical_structure(self):
        self.assertIsNone(classify('Обычная история','TXT')['structure'])

    def test_episode_paraphrases(self):
        for text in ['Молли боялась за детей и видела боггарта','Боггарт показывал Молли её погибших детей']:
            self.assertEqual(classify(text,'TXT')['episode'],'molly-boggart')
        self.assertEqual(classify('Молли подарила часы Фабиана','TXT')['episode'],'molly-fabian-watch')


if __name__=='__main__':unittest.main()
