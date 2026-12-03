import unittest
import json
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
        self.assertEqual(classify('Профессор Бинс продолжил работу после смерти','TXT')['episode'],'binns-death-teaching')

    def test_partial_text_keeps_full_original(self):
        long_text=self.row['text']+' и оставил тело в учительской. Длинное продолжение истории.'
        memory.ingest(self.db,dict(self.doc,records=[dict(self.row,text=long_text)]))
        fresh=dict(self.doc,records=[dict(self.row,source_key='url:live',partial_text=True,text=long_text[:80],status='published')])
        sync.reconcile(self.db,fresh)
        self.assertEqual(self.db.execute('select text from posts').fetchone()[0],long_text)

    def test_new_partial_metrics_preserve_known_views(self):
        memory.ingest(self.db,dict(self.doc,records=[dict(self.row,metrics={'views':300},metrics_at='2026-12-03T09:00:00Z')]))
        memory.ingest(self.db,dict(self.doc,acquired_at='2026-12-03T10:00:00Z',records=[dict(self.row,metrics={'likes':12,'views':None},metrics_at='2026-12-03T10:00:00Z')]))
        values,times,_=memory.latest_metrics(self.db,1)
        self.assertEqual(values['views'],300);self.assertEqual(values['likes'],12)
        self.assertEqual(times['views'],'2026-12-03T09:00:00Z')

    def test_old_source_cannot_replace_newer_text(self):
        memory.ingest(self.db,dict(self.doc,acquired_at='2026-12-03T11:00:00Z',records=[dict(self.row,text='Новый подтверждённый текст')]))
        memory.ingest(self.db,dict(self.doc,acquired_at='2026-12-03T10:00:00Z',records=[dict(self.row,text='Устаревший текст')]))
        self.assertEqual(self.db.execute('select text from posts').fetchone()[0],'Новый подтверждённый текст')

    def test_edit_refreshes_episode_without_changing_number(self):
        sync.reconcile(self.db,self.doc)
        first=self.db.execute('select * from posts').fetchone()
        self.assertEqual(json.loads(first['annotations'])['episode'],'binns-death-teaching')
        fresh=dict(self.doc,acquired_at='2026-12-03T11:00:00Z',records=[dict(self.row,text='Молли видит боггарта и боится за детей')])
        # A verified shortcode permits an edited post to be matched independently of its text.
        with self.db:
            self.db.execute("update posts set url='https://www.threads.com/@mirpottera/post/verified'")
        fresh['records'][0]['url']='https://www.threads.com/@mirpottera/post/verified'
        sync.reconcile(self.db,fresh)
        row=self.db.execute('select * from posts').fetchone()
        self.assertEqual(row['number'],first['number'])
        self.assertEqual(json.loads(row['annotations'])['episode'],'molly-boggart')

    def test_metrics_only_refresh_retains_visual_annotation(self):
        sync.reconcile(self.db,self.doc)
        row=self.db.execute('select * from posts').fetchone()
        annotations=json.loads(row['annotations'])
        annotations['visual_annotation']={'description':'Source-inspected image'}
        memory.annotate(self.db,row['number'],annotations)
        sync.reconcile(self.db,dict(self.doc,acquired_at='2026-12-03T11:00:00Z',records=[dict(self.row,metrics={'likes':2},metrics_at='2026-12-03T11:00:00Z')]))
        row=self.db.execute('select * from posts').fetchone()
        self.assertEqual(json.loads(row['annotations'])['visual_annotation']['description'],'Source-inspected image')


if __name__=='__main__':unittest.main()
