import json,unittest,hashlib
from unittest.mock import patch
import memory,curation,sync
from scheduled import normalize
from catalog import classify
from idea_audit import audit_bank

class CurationTests(unittest.TestCase):
    def test_group_redirect_preserves_old_reference(self):
        self.assertEqual(curation.canonical_episode('topic-00334'),'twins-shop-prize')

    def test_extensionless_mp4_is_not_an_image(self):
        from import_meta import media_kind
        self.assertEqual(media_kind('media/123',bytes.fromhex('000000206674797069736f6d')),'video')
        self.assertEqual(media_kind('media/123.jpg',b'\xff\xd8\xff'+b'\0'*12),'image')

    def test_identical_unverified_caption_is_not_plot_evidence(self):
        db=memory.open_db(':memory:')
        memory.ingest(db,{'source':'threads_live','acquired_at':'2026-12-04T00:00:00Z','records':[
            {'source_key':'caption','text':'Посмотрите на это лицо','format':'VID','status':'published','media':[]}]})
        memory.annotate(db,1,{'episode_review':{'status':'caption_only'},'summary':'caption'})
        result=memory.check(db,{'text':'Посмотрите на это лицо'})
        self.assertFalse(result['plot_repeat'])
        db.close()

    def test_explicit_different_event_controls(self):
        data,groups,assignments=curation.review()
        by_number={a['number']:a for a in assignments.values()}
        self.assertEqual(len(assignments),619)
        for pair in data['different_events']:
            self.assertNotEqual(by_number[pair['left']]['primary'],by_number[pair['right']]['primary'],pair)

    def test_complete_primary_assignment_without_automatic_union(self):
        data,groups,assignments=curation.review()
        members=[n for g in groups.values() for n in g['numbers']]
        self.assertEqual(len(members),len(set(members)))
        self.assertEqual(set(members),{a['number'] for a in assignments.values()})

    def test_hypothetical_same_prop_is_not_same_event(self):
        for text in ['Литературный эксперимент: боггарт Молли испугался и сбежал',
                     'Альтернативная сцена, не канон: Сириус ремонтирует зеркало']:
            self.assertEqual(classify(text,'TXT')['episodes'],[])

    def test_curated_match_survives_format_refinement_but_not_text_edit(self):
        db=memory.open_db(':memory:')
        memory.ingest(db,{'source':'threads_live','acquired_at':'2026-12-04T00:00:00Z','records':[
            {'source_key':'fixture','text':'Старое содержание','format':'TXT','status':'scheduled','media':[]}]})
        row=db.execute('SELECT * FROM posts').fetchone()
        decision={'primary':'fixture-event','secondary':[], 'content_fingerprint':memory.content_fingerprint(row),
                  'text_sha256':hashlib.sha256(row['text'].encode()).hexdigest(),
                  'media_sha256':hashlib.sha256(row['media'].encode()).hexdigest(),'scope':'fixture'}
        group={'id':'fixture-event','review_status':'event_reviewed','kind':'episode','label':'Fixture'}
        with patch.object(curation,'review',return_value=({}, {'fixture-event':group},{'fixture':decision})):
            changed=dict(row);changed['format']='VID'
            self.assertEqual(curation.apply(changed,{})['episode'],'fixture-event')
            changed['text']='Другое событие'
            self.assertEqual(curation.apply(changed,{})['episode_review']['status'],'stale_content')
        db.close()

class ScheduledTests(unittest.TestCase):
    def capture(self,text='Запланированный текст'):
        return {'source':'threads_live','account':'mirpottera','capture_kind':'scheduled_ui',
         'source_page':'https://www.threads.com/drafts/','acquired_at':'2026-12-03T18:00:00Z',
         'observed_local_date':'2026-12-04','timezone_offset':'+07:00',
         'scheduled_cards':[{'display_slot':'Будет опубликовано сегодня в 03:00 GMT+7','text':text,
                             'author':'Фото профиля mirpottera','format':None}]}

    def test_relative_label_date_is_not_export_date(self):
        self.assertEqual(normalize(self.capture())['records'][0]['at'],'2026-12-04T03:00:00+07:00')
        doc=self.capture();doc['observed_local_date']='2026-12-03'
        with self.assertRaises(ValueError):normalize(doc)

    def test_repeated_new_scheduled_card_is_idempotent(self):
        db=memory.open_db(':memory:');doc=self.capture()
        sync.reconcile(db,doc);sync.reconcile(db,doc)
        self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
        db.close()

    def test_matches_known_schedule_and_preserves_seconds(self):
        db=memory.open_db(':memory:');record=normalize(self.capture())['records'][0]
        memory.ingest(db,{'source':'threads_live','acquired_at':'2026-12-03T12:00:00Z','records':[
            dict(record,source_key='meta:scheduled:fixture',at='2026-12-03T20:00:46Z')]})
        sync.reconcile(db,self.capture())
        row=db.execute('SELECT * FROM posts').fetchone()
        self.assertEqual(row['at'],'2026-12-03T20:00:46Z')
        self.assertEqual(row['number'],1)
        self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
        db.close()

    def test_published_copy_does_not_consume_new_scheduled_retest(self):
        db=memory.open_db(':memory:')
        record=normalize(self.capture())['records'][0]
        memory.ingest(db,{'source':'threads_live','acquired_at':'2026-12-03T12:00:00Z','records':[
            dict(record,source_key='published:old',at='2026-11-03T20:00:46Z',status='published')]})
        sync.reconcile(db,self.capture())
        self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],2)
        db.close()

    def test_empty_capture_never_cancels(self):
        doc=self.capture();doc['scheduled_cards']=[]
        with self.assertRaises(ValueError):normalize(doc)

    def test_heavy_edit_at_existing_slot_is_held_for_review(self):
        db=memory.open_db(':memory:');sync.reconcile(db,self.capture())
        result=sync.reconcile(db,self.capture('Совершенно другой замысел без совпадающих слов'))
        self.assertFalse(result[0]['accepted'])
        self.assertEqual(db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
        db.close()

    def test_foreign_author_rejected(self):
        doc=self.capture();doc['scheduled_cards'][0]['author']='Фото профиля stranger'
        with self.assertRaises(ValueError):normalize(doc)

class IdeaAuditTests(unittest.TestCase):
    def test_duplicate_excluded_and_canon_not_fabricated(self):
        rows=[{'title':'Любовное зелье — review','id':'example','description':'Пародийный отзыв','characters':[],'episode':'fake'}]
        result=audit_bank(rows)
        self.assertEqual(result['counts']['duplicate_archive'],1)
        self.assertEqual(rows[0]['audit']['related_publications'],[308])
        self.assertIsNone(rows[0]['episode'])
        self.assertFalse(rows[0]['ready_for_publication'])

if __name__=='__main__':unittest.main()
