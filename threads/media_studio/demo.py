"""Reproducible controlled experiment. Synthetic sample, never a historical clip."""
import argparse,json,re,shutil,subprocess,sys
from pathlib import Path
from core import Tools,Project,import_mp4,digest,write_json
import pipeline,quality
from subtitles import srt,ass

EN=['Welcome to our small studio.','Today we are testing clear subtitles.','The original sound must stay unchanged.']
RU=['Добро пожаловать в нашу студию.','Сегодня проверяем чёткость субтитров.','Исходный звук должен сохраниться.']
def words(text):return re.findall(r'\w+',text.lower())

def run(root,fixtures,tools,skip_asr=False):
    root=Path(root).resolve();root.mkdir(parents=True,exist_ok=True);fixtures=Path(fixtures).resolve();fixtures.mkdir(parents=True,exist_ok=True)
    if not all((fixtures/f'phrase-{i}.wav').exists() for i in range(3)):
        # Fixed, self-created synthetic speech makes the experiment reproducible
        # without requiring Windows script execution or a paid/cloud TTS service.
        for i in range(3):shutil.copyfile(Path(__file__).parent/'test_fixtures'/f'phrase-{i}.wav',fixtures/f'phrase-{i}.wav')
    cues=[];at=0
    for i,text in enumerate(EN):
        duration=float(tools.probe(fixtures/f'phrase-{i}.wav',fixtures,fixtures/'fixture.log')['format']['duration'])
        cues.append({'id':f'c{i+1:04}','start':round(at,3),'end':round(at+duration,3),'source':text,'translation':''});at+=duration+.7
    audio=fixtures/'speech.wav';args=[tools.ffmpeg,'-v','error','-y']
    for i in range(3):args+=['-i',fixtures/f'phrase-{i}.wav']
    args+=['-filter_complex','[0:a]apad=pad_dur=0.7[a];[1:a]apad=pad_dur=0.7[b];[2:a]apad=pad_dur=0.7[c];[a][b][c]concat=n=3:v=0:a=1','-ar','48000','-ac','2',audio]
    if not audio.exists():tools.run(args,fixtures,fixtures/'fixture.log')
    source=fixtures/'clean-synthetic.mp4'
    if not source.exists():
        tools.run([tools.ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=size=640x360:rate=25','-i',audio,'-t',str(round(at,3)),'-c:v','libx264','-threads','4','-crf','18','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',source],fixtures,fixtures/'fixture.log')
    original_srt=fixtures/'original.srt';original_srt.write_text(srt(cues,'source'),encoding='utf-8')
    write_json(fixtures/'ground-truth.json',{'synthetic':True,'historical_source':False,'speech':'Microsoft Zira Desktop','cues':cues})
    clean=import_mp4(root,source,tools)
    with clean.locked():
        pipeline.probe(clean);pipeline.frames(clean)
        transcript=pipeline.import_srt(clean,original_srt) if skip_asr else pipeline.transcribe(clean,cache=root/'models')
        recognized=json.loads(clean.artifact('transcript','transcript.json').read_text('utf-8'))['cues']
        if len(recognized)!=3 or any(words(c['source'])!=words(expected) for c,expected in zip(recognized,EN)):
            raise ValueError('Controlled ASR text differs from reference: inspect it; demo does not invent a translation')
        bilingual=[dict(c,translation=ru) for c,ru in zip(recognized,RU)]
        # An example of an editorial timing correction: the independent speech
        # WAV has a short leading/trailing silence around this utterance.
        if not skip_asr:bilingual[0].update(start=.1,end=1.9)
        current=clean.read().get('translation');t=pipeline.save_translation(clean,bilingual,'controlled demo',current['revision'] if current else None)
        if t['status']!='approved':pipeline.decide_translation(clean,True,'controlled demo','Three exact ground-truth phrases; prepared Russian translations reviewed as part of this controlled experiment')
        pipeline.configure_mode(clean,'clean',reason='Synthetic source without baked English subtitles')
        render=pipeline.render(clean,style={'font_size':18,'max_chars':38});qc=quality.qc(clean)
        before={n:s['key'] for n,s in clean.read()['stages'].items()}
        repeat=pipeline.render(clean,style={'font_size':18,'max_chars':38})
        reuse=repeat['reused'] and before=={n:s['key'] for n,s in clean.read()['stages'].items()}
    # Next level only after successful technical checks of the clean path.
    if not all(c['passed'] for c in qc['result']['checks']):raise ValueError('Clean technical QC failed; plate test not started')
    english=[dict(c,translation=c['source']) for c in cues]
    english_ass,_,_=ass(english,640,360,{'font_size':18,'color':'161616','position':[320,282],'outline':0,'shadow':0,'fade_ms':0})
    (fixtures/'english.ass').write_text(english_ass,encoding='utf-8')
    plate_source=fixtures/'uniform-synthetic.mp4'
    if not plate_source.exists():
        tools.run([tools.ffmpeg,'-v','error','-i',source,'-vf','drawbox=x=50:y=245:w=540:h=75:color=0xF0CE45:t=fill,ass=english.ass','-c:v','libx264','-threads','4','-crf','18','-pix_fmt','yuv420p','-c:a','copy','-movflags','+faststart',plate_source],fixtures,fixtures/'fixture.log')
    plate=import_mp4(root,plate_source,tools)
    with plate.locked():
        pipeline.probe(plate);pipeline.frames(plate);pipeline.import_srt(plate,original_srt)
        data=pipeline.timeline(plate)
        for c,ru in zip(data['cues'],RU):c['translation']=ru
        t=pipeline.save_translation(plate,data['cues'],'controlled demo',data['revision'])
        if t['status']!='approved':pipeline.decide_translation(plate,True,'controlled demo','Known synthetic English and Russian phrases')
        blocked=[]
        for mode in ('complex_background','moving_faces','uniform_plate'):
            pipeline.configure_mode(plate,mode,'unresolved','Negative control: do not pretend to restore hidden pixels')
            try:pipeline.render(plate)
            except ValueError:blocked.append(mode)
        pipeline.configure_mode(plate,'uniform_plate','replace_plate','Editorial decision only for a known synthetic uniform plaque; not pixel reconstruction',[50,245,540,75],'F0CE45')
        plate_render=pipeline.render(plate,style={'font_size':18,'color':'161616','outline':0,'shadow':0});plate_qc=quality.qc(plate)
    # Independent original-SRT branch is practically exercised above; it has no ASR dependency.
    report={'synthetic':True,'historical_source':False,'source_words':17,'asr_tested':not skip_asr,
            'asr_word_errors':0 if not skip_asr else None,'asr_wer':0 if not skip_asr else None,
            'scope':'Three controlled synthetic phrases, not a benchmark of interviews, accents, overlap or other languages',
            'clean':{'project':clean.read()['id'],'source_sha256':digest(source),'render':render['result'],'qc':qc['result'],'repeat_render_reused':reuse,
                     'stage_seconds':{n:s['seconds'] for n,s in clean.read()['stages'].items()}},
            'uniform_plate':{'project':plate.read()['id'],'render':plate_render['result'],'qc':plate_qc['result'],'strict_v4':False},
            'blocked_unresolved_modes':blocked,'full_visual_review':False,'publication':False,
            'implementation_sha256':{p.name:digest(p) for p in Path(__file__).parent.glob('*.py')}}
    write_json(root/'demo-report.json',report);return report

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--workspace',type=Path,required=True);p.add_argument('--fixtures',type=Path,required=True);p.add_argument('--ffmpeg',required=True);p.add_argument('--ffprobe',required=True);p.add_argument('--skip-asr',action='store_true');a=p.parse_args()
    r=run(a.workspace,a.fixtures,Tools(a.ffmpeg,a.ffprobe),a.skip_asr);print(json.dumps({'clean':r['clean']['project'],'plate':r['uniform_plate']['project'],'asr_wer':r['asr_wer'],'blocked':r['blocked_unresolved_modes']}))
