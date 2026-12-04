import json,os,shutil,socket,subprocess,sys,tempfile,time,unittest
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from pathlib import Path
from unittest.mock import patch
from core import Tools,Project,import_mp4,digest,write_json,child
import pipeline,quality,catalog,subtitles

class FakeTools:
    def versions(self):return {'ffmpeg':'fixture','ffprobe':'fixture'}

class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.source=self.root/'input.mp4';self.source.write_bytes(b'fixture bytes, not a playable MP4')
        self.p=import_mp4(self.root/'projects',self.source,FakeTools())
    def tearDown(self):self.tmp.cleanup()
    def test_import_is_idempotent(self):
        again=import_mp4(self.root/'projects',self.source,FakeTools());self.assertEqual(again.path,self.p.path)
        rows=catalog.list_items(self.root/'projects');self.assertEqual(len(rows),1);self.assertEqual(rows[0]['permission'],'unknown');self.assertEqual(rows[0]['project'],self.p.read()['id'])
    def test_original_change_blocks_every_operation(self):
        (self.p.path/'original.mp4').write_bytes(b'tampered')
        with self.assertRaises(ValueError):
            with self.p.locked():pass
    def test_content_cache_and_corruption_recovery(self):
        calls=[]
        def work(out):calls.append(1);(out/'result.txt').write_text('ok');return {'value':1}
        first=self.p.stage('example',{'input':1},work);second=self.p.stage('example',{'input':1},work)
        self.assertTrue(second['reused']);self.assertEqual(len(calls),1)
        (self.p.path/first['directory']/'result.txt').write_text('broken')
        third=self.p.stage('example',{'input':1},work);self.assertFalse(third['reused']);self.assertEqual(len(calls),2)
    def test_failed_stage_preserves_source_and_history(self):
        def work(out):raise ValueError('deliberate test failure')
        with self.assertRaises(ValueError):self.p.stage('bad',{},work)
        self.assertEqual(digest(self.p.path/'original.mp4'),digest(self.source))
        self.assertIn('stage_failed',(self.p.path/'history.jsonl').read_text('utf-8'))
    def test_project_lock_and_traversal(self):
        with self.p.locked():
            with self.assertRaises(RuntimeError):
                with self.p.locked():pass
        with self.assertRaises(ValueError):child(self.p.path,'../../outside')
        with self.assertRaises(ValueError):Project(self.root,'../escape',FakeTools())
    def test_unsafe_modes_never_imply_removal(self):
        for mode in ('complex_background','moving_faces'):
            result=pipeline.configure_mode(self.p,mode,'unresolved','No safe reconstruction available')
            self.assertEqual(result['restoration'],'unsatisfactory')
            with self.assertRaises(ValueError):pipeline.render(self.p)
            with self.assertRaises(ValueError):pipeline.configure_mode(self.p,mode,'replace_plate','Not a uniform plate',[0,0,10,10],'FFFFFF')
    def test_compromise_requires_reason(self):
        with self.assertRaises(ValueError):pipeline.configure_mode(self.p,'moving_faces','keep_separate')
        result=pipeline.configure_mode(self.p,'moving_faces','keep_separate','Explicit editorial compromise')
        self.assertEqual(result['restoration'],'compromise_not_pixel_restoration')
    def test_timeout_keeps_command_log(self):
        log=self.root/'timeout.log'
        with self.assertRaises(TimeoutError):Tools().run([sys.executable,'-c','import time; time.sleep(2)'],self.root,log,timeout=.05)
        self.assertIn('"timed_out": true',log.read_text('utf-8'))
        self.assertEqual(digest(self.source),digest(self.p.path/'original.mp4'))
    def test_validation_failure_is_persisted_in_action_history(self):
        from studio import action
        pipeline.configure_mode(self.p,'moving_faces','unresolved','Unsafe original text')
        with self.assertRaises(ValueError):action(self.root/'projects',FakeTools(),self.p.read()['id'],'render',{})
        self.assertIn('action_failed',(self.p.path/'history.jsonl').read_text('utf-8'))

class SubtitleTests(unittest.TestCase):
    def cue(self):return [{'id':'c0001','start':.1,'end':3,'source':'Hello world.','translation':'Привет, мир.'}]
    def test_srt_unicode_round_trip(self):
        d=subtitles.parse_srt(subtitles.srt(self.cue()))
        self.assertEqual(d[0]['source'],'Привет, мир.');self.assertEqual(d[0]['start'],.1)
    def test_bom_crlf(self):
        self.assertEqual(len(subtitles.parse_srt('\ufeff1\r\n00:00:00,000 --> 00:00:01,000\r\nHello\r\n')),1)
    def test_invalid_time_and_overlap(self):
        with self.assertRaises(ValueError):subtitles.seconds('00:70:00,000')
        for value in (float('nan'),float('inf'),True,-1):
            c=self.cue();c[0]['start']=value
            with self.assertRaises(ValueError):subtitles.validate(c)
        c=self.cue();c.append(dict(c[0],id='c0002',start=2,end=4))
        with self.assertRaises(ValueError):subtitles.validate(c)
    def test_subtitle_injection_literal_and_style_validation(self):
        c=self.cue();c[0]['translation']=r'{\pos(0,0)}Текст'
        text,_,_=subtitles.ass(c,640,360)
        self.assertNotIn(r'{\pos(0,0)}',text)
        for style in ({'color':'red;evil'},{'font':'Arial,broken'},{'font_size':400},{'position':[-1,0]}):
            with self.assertRaises(ValueError):subtitles.ass(self.cue(),640,360,style)
    def test_overflow_and_reading_speed_are_independent(self):
        c=self.cue();c[0]['translation']='Очень длинная строка '*30
        _,issues=subtitles.layout(c);self.assertTrue(any(i['code']=='E07' for i in issues));self.assertTrue(any(i['code']=='E05' for i in issues))
    def test_missing_translation_and_duration(self):
        c=self.cue();c[0]['translation']=''
        with self.assertRaises(ValueError):subtitles.validate(c,translated=True)
        with self.assertRaises(ValueError):subtitles.validate(self.cue(),duration=1)

class CatalogTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_sketch_needs_author_and_platform(self):
        with self.assertRaises(ValueError):catalog.save(self.root,{'kind':'video','title':'Sketch','content_type':'sketch'})
        item=catalog.save(self.root,{'kind':'video','title':'Sketch','content_type':'sketch','platform':'YouTube','channel':'Exact channel'})
        self.assertEqual(item['permission'],'unknown')
    def test_credit_does_not_become_permission(self):
        with self.assertRaises(ValueError):catalog.save(self.root,{'kind':'video','title':'Interview','permission':'permission_granted','channel':'Credited author'})
    def test_image_idea_never_generates(self):
        row=catalog.save(self.root,{'kind':'image_idea','title':'Folk motif','cultural_context':'Check country and tradition','prompt':'An idea only'})
        self.assertFalse(row['image_generation_authorized'])
    def test_project_metadata_update_does_not_duplicate_or_erase_known_fields(self):
        one=catalog.save(self.root,{'kind':'video','title':'Source','project':'a'*24,'platform':'YouTube','channel':'Known channel'})
        two=catalog.save(self.root,{'kind':'video','title':'Edited title','project':'a'*24,'platform':None})
        self.assertEqual(one['id'],two['id']);self.assertEqual(two['platform'],'YouTube');self.assertEqual(two['channel'],'Known channel');self.assertEqual(len(catalog.list_items(self.root)),1)
    def test_hex_read_only_loopback(self):
        row=catalog.save(self.root,{'kind':'text_idea','title':'Topic'})
        with self.assertRaises(ValueError):catalog.check_hex(self.root,row['id'],'Topic','https://example.com')
        with patch.object(catalog,'urlopen',side_effect=OSError('offline')):
            row=catalog.check_hex(self.root,row['id'],'Topic')
        self.assertEqual(row['duplicate_check']['result'],'UNKNOWN')

class BrowserHTTPTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.source=self.root/'fixture.mp4';self.source.write_bytes(b'0123456789ABCDEF')
        self.project=import_mp4(self.root,self.source,FakeTools())
        with socket.socket() as s:s.bind(('127.0.0.1',0));port=s.getsockname()[1]
        self.base=f'http://127.0.0.1:{port}'
        self.proc=subprocess.Popen([sys.executable,str(Path(__file__).with_name('studio.py')),'--workspace',str(self.root),'serve','--port',str(port)],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                with urlopen(self.base+'/api/health',timeout=.5) as r:self.assertEqual(json.load(r)['application'],'mir-pottera-media-studio')
                break
            except OSError:time.sleep(.05)
        else:self.fail('Local UI did not start')
    def tearDown(self):self.proc.terminate();self.proc.wait(timeout=5);self.tmp.cleanup()
    def test_video_range_delivery_and_original_bytes(self):
        path=self.base+'/file/'+self.project.read()['id']+'/original.mp4'
        with urlopen(Request(path,headers={'Range':'bytes=2-5'})) as r:
            self.assertEqual(r.status,206);self.assertEqual(r.read(),b'2345');self.assertEqual(r.headers['Content-Range'],'bytes 2-5/16')
        with urlopen(path+'?download=1') as r:self.assertEqual(r.read(),self.source.read_bytes())
    def test_external_host_and_origin_cannot_write(self):
        for request in [Request(self.base+'/api/health',headers={'Host':'external.example'}),
                        Request(self.base+'/api/catalog',data=b'{}',headers={'Origin':'https://external.example','Content-Type':'application/json'})]:
            with self.assertRaises(HTTPError) as raised:urlopen(request)
            self.assertEqual(raised.exception.code,403)
    def test_path_escape_rejected(self):
        with self.assertRaises(HTTPError):urlopen(self.base+'/file/'+self.project.read()['id']+'/../../catalog.sqlite')
    def test_tampered_original_is_not_served_as_unchanged(self):
        (self.project.path/'original.mp4').write_bytes(b'tampered original')
        with self.assertRaises(HTTPError) as raised:urlopen(self.base+'/file/'+self.project.read()['id']+'/original.mp4')
        self.assertEqual(raised.exception.code,409)

@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe') or os.environ.get('STUDIO_FFMPEG') and os.environ.get('STUDIO_FFPROBE'),'FFmpeg/FFprobe integration tools not configured')
class RealPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.tools=Tools();self.source=self.root/'fixture.mp4'
        self.tools.run([self.tools.ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=25','-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','3','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',self.source],self.root,self.root/'fixture.log')
        self.p=import_mp4(self.root/'projects',self.source,self.tools)
        self.srt=self.root/'original.srt';self.srt.write_text('1\n00:00:00,200 --> 00:00:02,700\nA small test.\n',encoding='utf-8')
    def tearDown(self):self.tmp.cleanup()
    def edit(self):
        pipeline.import_srt(self.p,self.srt);d=pipeline.timeline(self.p);d['cues'][0]['translation']='Небольшой тест.'
        return pipeline.save_translation(self.p,d['cues'],'test editor')
    def test_render_qc_cache_and_audio_preservation(self):
        with self.p.locked():
            self.edit();pipeline.decide_translation(self.p,True,'test editor','Controlled bilingual test');pipeline.configure_mode(self.p,'clean')
            first=pipeline.render(self.p);second=pipeline.render(self.p);self.assertTrue(second['reused'])
            self.assertTrue(pipeline.render(self.p,style={'color':'ffffff'})['reused'])
            q=quality.qc(self.p)['result'];self.assertTrue(all(c['passed'] for c in q['checks']),q)
            self.assertFalse(quality.acceptance(self.p)['publication_authorized'])
            self.assertFalse(quality.acceptance(self.p)['ready_for_editorial_selection'])
    def test_rejected_text_cannot_return_and_source_change_invalidates(self):
        with self.p.locked():
            t=self.edit();c=pipeline.timeline(self.p)['cues'];pipeline.decide_translation(self.p,False,'editor','Wrong tone')
            with self.assertRaises(ValueError):pipeline.decide_translation(self.p,True,'editor','Undo rejection')
            with self.assertRaises(ValueError):pipeline.save_translation(self.p,c,'editor',t['revision'])
            self.srt.write_text('1\n00:00:00,200 --> 00:00:02,700\nA corrected test.\n',encoding='utf-8');pipeline.import_srt(self.p,self.srt)
            self.assertIsNone(self.p.read()['translation'])
    def test_unapproved_or_overflowed_translation_cannot_render(self):
        with self.p.locked():
            self.edit();pipeline.configure_mode(self.p,'clean')
            with self.assertRaises(ValueError):pipeline.render(self.p)
            pipeline.decide_translation(self.p,True,'editor','Fixture');c=pipeline.timeline(self.p);c['cues'][0]['translation']='Слишком много слов '*40
            pipeline.save_translation(self.p,c['cues'],'editor',c['revision']);pipeline.decide_translation(self.p,True,'editor','Fixture overflow is deliberate')
            with self.assertRaisesRegex(ValueError,'overflow'):pipeline.render(self.p)

    def test_browser_numeric_roundtrip_does_not_create_revision_or_drop_approval(self):
        with self.p.locked():
            t=self.edit();pipeline.decide_translation(self.p,True,'editor','Controlled test')
            d=pipeline.timeline(self.p);d['cues'][0]['start']=.2
            d['cues'][0]['end']=2.7
            # JSON from browser carries 0/1 instead of Python 0.0/1.0 in word metadata.
            d['cues'][0]['words']=[{'start':0.0,'end':1.0}]
            t=pipeline.save_translation(self.p,d['cues'],'editor',t['revision']);pipeline.decide_translation(self.p,True,'editor','Same text, metadata added')
            d=pipeline.timeline(self.p);d['cues'][0]['words']=[{'start':0,'end':1}]
            again=pipeline.save_translation(self.p,d['cues'],'browser',t['revision'])
            self.assertEqual(again['revision'],t['revision']);self.assertEqual(again['status'],'approved')

if __name__=='__main__':unittest.main()
