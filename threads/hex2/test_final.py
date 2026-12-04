import json,unittest,tempfile
from pathlib import Path
from unittest.mock import patch
import memory,bridge,sync,semantic
from catalog import classify

class EventRecognitionTests(unittest.TestCase):
    def test_unknown_caption_and_media_boundary_do_not_assert_plot_identity(self):
        for status in ('UNKNOWN','media_boundary_reviewed'):
            db=memory.open_db(':memory:')
            memory.ingest(db,{'source':'threads_live','acquired_at':'2026-12-04T11:00:00Z',
                'records':[{'source_key':'clip','text':'Посмотрите на это лицо','format':'VID','status':'published'}]})
            memory.annotate(db,1,{'episode_review':{'status':status}})
            self.assertFalse(memory.check(db,{'text':'Посмотрите на это лицо'})['plot_repeat'])
            db.close()

    def test_reworked_bank_preserves_known_theme_relationships(self):
        rows=json.loads((memory.HERE/'data/ideas.json').read_text('utf-8'))['ideas']
        rewritten=[r for r in rows if r['audit']['status']=='reworked_known_theme']
        self.assertEqual(len(rewritten),8)
        self.assertTrue(all(r['audit']['related_publications'] and not r['audit']['new_episode'] for r in rewritten))
        self.assertEqual(len({r['description'] for r in rows}),240)

    def test_unnamed_history_teacher_needs_event_not_just_role(self):
        for text in ['Преподаватель истории умер, а утром снова пошёл вести занятия как призрак',
                     'Учитель истории магии после смерти остался призраком и продолжил преподавать']:
            self.assertIn('binns-death-teaching',classify(text,'TXT')['episodes'])
        for text in ['Профессор истории беседует с призраком',
                     'Биннс рассказывает на уроке о смерти исторического деятеля',
                     'Биннс не умер, это альтернативная биография',
                     'Биннс рассказывает о войне гоблинов',
                     'Литературный эксперимент: умерший учитель истории-призрак открыл школу танцев']:
            self.assertNotIn('binns-death-teaching',classify(text,'TXT')['episodes'])

    def test_coins_require_communication_or_mark_context(self):
        for text in ['Гермиона создала монеты для Отряда по принципу Чёрной метки',
                     'Гермиона зачаровала монеты для связи участников Отряда',
                     'Гермиона скопировала Черную метку в галлеонах']:
            self.assertIn('da-coins',classify(text,'TXT')['episodes'])
        for text in ['Гермиона собирает монеты для покупки книг',
                     'Гермиона изучает Чёрную метку в книге, монеты тут ни при чём',
                     'Гермиона читает о Чёрной метке',
                     'Альтернативная сцена: Гермиона продаёт участникам Отряда монеты для связи']:
            self.assertNotIn('da-coins',classify(text,'TXT')['episodes'])

    def test_no_hex_code_needed_and_old_reference_resolves(self):
        import curation
        self.assertIn('da-coins',classify('Гермиона монеты для связи Отряда','TXT')['episodes'])
        self.assertEqual(curation.resolve_idea({'episode':'topic-00334'})['episode'],'twins-shop-prize')

class BrowserAdapterTests(unittest.TestCase):
    def setUp(self):self.db=memory.open_db(':memory:')
    def tearDown(self):self.db.close()
    def plan(self):
        return {'source':'editorial_confirmation','account':'mirpottera','confirmed_by_user':True,
                'capture_kind':'editorial_plan','acquired_at':'2026-12-04T11:00:00Z',
                'records':[{'text':'Отдельный редакционный план','at':'2026-12-06T16:00:00Z','status':'scheduled','format':'TXT'}]}

    @patch.object(sync,'export_state')
    def test_confirmed_plan_and_edit_retain_number(self,_):
        d=self.plan();first=bridge.intake(self.db,d);bridge.intake(self.db,d)
        self.assertEqual(self.db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
        d['acquired_at']='2026-12-04T12:00:00Z'
        d['records'][0].update(number=first[0]['number'],text='Полностью изменённый текст',at='2026-12-07T16:00:00Z')
        self.assertEqual(bridge.intake(self.db,d)[0]['number'],first[0]['number'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM posts').fetchone()[0],1)

    def test_unconfirmed_or_published_plan_rejected(self):
        d=self.plan();d['confirmed_by_user']=False
        with self.assertRaises(ValueError):bridge.intake(self.db,d)
        d=self.plan();d['records'][0]['status']='published'
        with self.assertRaises(ValueError):bridge.intake(self.db,d)

    @patch.object(semantic,'build')
    @patch.object(sync,'export_state')
    def test_scheduled_browser_capture_does_not_need_published_url(self,_,_build):
        d={'source':'threads_live','account':'mirpottera','capture_kind':'scheduled_ui',
           'source_page':'https://www.threads.com/drafts/','acquired_at':'2026-12-04T11:00:00Z',
           'observed_local_date':'2026-12-04','timezone_offset':'+07:00',
           'scheduled_cards':[{'author':'Фото профиля mirpottera','text':'Новая карточка',
                               'display_slot':'Будет опубликовано завтра в 15:00 GMT+7','format':'TXT'}]}
        self.assertTrue(bridge.intake(self.db,d)[0]['accepted'])
        self.assertEqual(self.db.execute('SELECT count(*) FROM posts').fetchone()[0],1)
        d['scheduled_cards'][0]['author']='Фото профиля other'
        with self.assertRaises(ValueError):bridge.intake(self.db,d)

    def test_status_uses_current_database(self):
        memory.ingest(self.db,dict(self.plan(),records=[dict(self.plan()['records'][0],source_key='fixture')]))
        self.assertEqual(bridge.status(self.db)['current_scheduled'],1)

    def test_fallback_without_weights_is_functional(self):
        memory.ingest(self.db,dict(self.plan(),records=[dict(self.plan()['records'][0],source_key='fixture')]))
        with patch.object(semantic,'rank',return_value=({},'optional_dependencies_missing')):
            result=memory.search(self.db,{'text':'Отдельный редакционный план'})
        self.assertTrue(result['matches'][0]['exact'])
        self.assertEqual(result['semantic_status'],'optional_dependencies_missing')

if __name__=='__main__':unittest.main()
