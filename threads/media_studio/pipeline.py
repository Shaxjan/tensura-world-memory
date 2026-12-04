"""Independent media stages. No publication, image generation or automatic retouch."""
import json,re,shutil,sys,uuid
from pathlib import Path
from core import VERSION,digest,key,now,write_json
from subtitles import parse_srt,validate,srt,ass

def probe(project):
    def work(out):
        data=project.tools.probe(project.path/'original.mp4',out,out/'commands.log')
        videos=[s for s in data['streams'] if s['codec_type']=='video']
        if len(videos)!=1:raise ValueError('Exactly one video stream required')
        v=videos[0]
        if not v.get('width') or not v.get('height') or float(data['format'].get('duration',0))<=0:raise ValueError('Invalid video metadata')
        write_json(out/'probe.json',data);return {'duration':float(data['format']['duration']),'width':v['width'],'height':v['height'],'fps':v.get('avg_frame_rate')}
    return project.stage('probe',{},work)

def frames(project):
    info=probe(project);duration=info['result']['duration']
    def work(out):
        times=sorted(set(round(duration*f,3) for f in (.02,.2,.4,.6,.8,.97)))
        for i,t in enumerate(times):
            project.tools.run([project.tools.ffmpeg,'-v','error','-ss',str(t),'-i',project.path/'original.mp4','-frames:v','1','-vf','scale=480:-2',f'frame-{i:02}.jpg'],out,out/'commands.log')
        write_json(out/'frames.json',{'times':times,'sampling_only':True});return {'frames':len(times),'sampling_only':True}
    return project.stage('frames',{'probe':info['key']},work)

def audio(project):
    info=probe(project)
    def work(out):
        project.tools.run([project.tools.ffmpeg,'-v','error','-i',project.path/'original.mp4','-map','0:a:0','-vn','-ac','1','-ar','16000','-c:a','pcm_s16le','audio.wav'],out,out/'commands.log')
        return {'purpose':'ASR derivative; original audio remains in original.mp4'}
    return project.stage('audio',{'probe':info['key'],'rate':16000},work)

def transcribe(project,model='tiny.en',cache=None,language='en',offline=False,revision=None):
    a=audio(project)
    if not re.fullmatch(r'[A-Za-z0-9._/-]+',model):raise ValueError('Invalid ASR model identifier')
    cache=Path(cache or project.path.parent/'models').resolve()
    version=_asr_version()
    if model=='tiny.en':revision=revision or '0d3d19a32d3338f10357c0889762bd8d64bbdeba'
    if not revision:raise ValueError('Supply a fixed model revision for reproducible ASR')
    from faster_whisper.utils import download_model
    model_path=Path(download_model(model,cache_dir=str(cache),local_files_only=offline,revision=revision))
    weights={p.name:digest(p) for p in model_path.iterdir() if p.is_file()}
    def work(out):
        args=[sys.executable,Path(__file__).with_name('asr_worker.py'),project.artifact('audio','audio.wav'),out/'transcript.json','--model',model,'--cache',cache,'--language',language]
        args+=['--revision',revision]
        if offline:args.append('--offline')
        project.tools.run(args,out,out/'commands.log',timeout=1800)
        data=json.loads((out/'transcript.json').read_text('utf-8'));validate(data['cues'],probe(project)['result']['duration'])
        (out/'original.srt').write_text(srt(data['cues'],'source'),encoding='utf-8')
        return {'backend':'faster-whisper','model':model,'cues':len(data['cues']),'review_required':True}
    result=project.stage('transcript',{'audio':a['key'],'model':model,'model_revision':revision,'weights':weights,'language':language,'backend_version':version,
                                      'worker_sha256':digest(Path(__file__).with_name('asr_worker.py'))},work)
    _invalidate_translation(project,result['key']);return result

def _asr_version():
    import importlib.metadata
    try:return importlib.metadata.version('faster-whisper')
    except importlib.metadata.PackageNotFoundError:raise ValueError('Optional local ASR is not installed; import a real SRT instead')

def import_srt(project,path):
    text=Path(path).read_text('utf-8-sig');cues=parse_srt(text);validate(cues,probe(project)['result']['duration'])
    def work(out):
        (out/'original.srt').write_text(text,encoding='utf-8');write_json(out/'transcript.json',{'cues':cues,'backend':'supplied_srt','review_required':True})
        return {'backend':'supplied_srt','cues':len(cues)}
    result=project.stage('transcript',{'supplied_srt_sha256':key(text)},work)
    _invalidate_translation(project,result['key']);return result

def _invalidate_translation(project,source_key):
    data=project.read()
    if data.get('translation') and data['translation']['source_key']!=source_key:
        project.event('translation_invalidated',revision=data['translation']['revision'],reason='transcript changed')
        data['translation']=None;project.save(data)

def timeline(project):
    data=project.read();t=data.get('translation')
    if t:
        path=project.path/t['path']
        if digest(path)!=t['sha256']:raise ValueError('Translation revision changed outside editor')
        return dict(json.loads(path.read_text('utf-8')),status=t['status'])
    return {'cues':json.loads(project.artifact('transcript','transcript.json').read_text('utf-8'))['cues'],'status':'draft','revision':None}

def save_translation(project,cues,editor,expected_revision=None):
    if not editor.strip():raise ValueError('Editor required')
    data=project.read();source=data['stages'].get('transcript')
    if not source:raise ValueError('Transcript required')
    current=data.get('translation')
    if (current['revision'] if current else None)!=expected_revision:raise ValueError('Translation changed; reload current revision')
    original=json.loads(project.artifact('transcript','transcript.json').read_text('utf-8'))['cues']
    validate(cues,probe(project)['result']['duration'],translated=True)
    if [c['id'] for c in cues]!=[c['id'] for c in original] or [c['source'] for c in cues]!=[c['source'] for c in original]:raise ValueError('Keep source cues/IDs; revise the original SRT explicitly to change segmentation or ASR wording')
    content_key=key(cues)
    if content_key in data.get('rejected_translation_keys',[]):raise ValueError('This translation was rejected; make a real correction')
    if current and key(timeline(project)['cues'])==content_key:return current
    revision=uuid.uuid4().hex[:16];path=project.path/'translations'/f'{revision}.json';path.parent.mkdir(exist_ok=True)
    write_json(path,{'revision':revision,'cues':cues,'editor':editor,'status':'draft','created_at':now(),'source_key':source['key']})
    t={'revision':revision,'path':str(path.relative_to(project.path)).replace('\\','/'),'sha256':digest(path),'source_key':source['key'],'content_key':content_key,'status':'draft'}
    data['translation']=t;project.save(data);project.event('translation_saved',**t,editor=editor);return t

def decide_translation(project,accepted,editor,reason):
    if type(accepted) is not bool:raise ValueError('Decision must be a boolean')
    if not editor.strip() or not reason.strip():raise ValueError('Editor and decision reason required')
    data=project.read();t=data.get('translation')
    if not t:raise ValueError('No edited translation')
    if accepted and t['status']=='rejected':raise ValueError('Revise rejected text before approval')
    t['status']='approved' if accepted else 'rejected'
    if not accepted:data.setdefault('rejected_translation_keys',[]).append(t['content_key'])
    project.save(data);project.event('translation_decision',revision=t['revision'],accepted=accepted,editor=editor,reason=reason)
    return t

def configure_mode(project,mode,action='none',reason='',roi=None,color=None):
    if mode not in ('clean','uniform_plate','complex_background','moving_faces'):raise ValueError('Unknown embedded-text mode')
    if mode=='clean' and action!='none':raise ValueError('Clean mode does not remove text')
    if mode!='clean' and action not in ('keep_separate','replace_plate','unresolved'):raise ValueError('Embedded text needs an explicit editorial decision')
    if action=='replace_plate' and mode!='uniform_plate':raise ValueError('Plate replacement cannot restore complex backgrounds or faces')
    if mode!='clean' and not reason.strip():raise ValueError('Compromise/unsupported decision requires its reason')
    if action=='replace_plate':
        info=probe(project)['result'];w,h=info['width'],info['height']
        if not isinstance(roi,list) or len(roi)!=4 or any(type(n)!=int for n in roi):raise ValueError('Integer plate rectangle required')
        x,y,rw,rh=roi
        if min(x,y)<0 or min(rw,rh)<=0 or x+rw>w or y+rh>h:raise ValueError('Plate rectangle outside frame')
        if not isinstance(color,str) or not re.fullmatch('[0-9A-Fa-f]{6}',color):raise ValueError('Observed plate color required')
    data=project.read();data.update(mode=mode,embedded_text={'action':action,'reason':reason,'roi':roi,'color':color,
        'restoration':'not_needed' if mode=='clean' else 'unsatisfactory' if action=='unresolved' else 'compromise_not_pixel_restoration'})
    project.save(data);project.event('embedded_text_decision',mode=mode,**data['embedded_text']);return data['embedded_text']

def subtitles(project,style=None):
    data=project.read();t=data.get('translation')
    if not t or t['status']!='approved':raise ValueError('Edited translation must be explicitly approved')
    cues=timeline(project)['cues'];info=probe(project)['result'];validate(cues,info['duration'],translated=True)
    style=dict(style or {})
    if data.get('embedded_text',{}).get('action')=='replace_plate':
        x,y,w,h=data['embedded_text']['roi']
        font=style.get('font_size',round(info['height']*.036))
        if 2.6*font>h:raise ValueError('Existing plate too short for two subtitle lines')
        style.update(position=[x+w//2,y+h//2],max_chars=max(12,min(style.get('max_chars',38),int((w-16)/(font*.65)))))
    text,cfg,issues=ass(cues,info['width'],info['height'],style)
    if any(i['code']=='E07' for i in issues):raise ValueError('Subtitle overflow; shorten/split text before render')
    def work(out):
        (out/'ru.srt').write_text(srt(cues),encoding='utf-8');(out/'ru.ass').write_text(text,encoding='utf-8');write_json(out/'layout.json',{'style':cfg,'issues':issues})
        return {'cues':len(cues),'style':cfg,'issues':issues}
    return project.stage('subtitles',{'translation_sha256':t['sha256'],'style':cfg,'ass_payload_sha256':key(text)},work)

def render(project,style=None,audio_mode='copy'):
    data=project.read();mode=data['mode'];decision=data.get('embedded_text',{})
    if mode=='unclassified' or decision.get('action')=='unresolved':raise ValueError('Embedded text unresolved; no acceptable removal is available')
    if audio_mode not in ('copy','aac'):raise ValueError('Unsupported audio mode')
    sub=subtitles(project,style);info=probe(project);raw=json.loads(project.artifact('probe','probe.json').read_text('utf-8'))
    video=next(s for s in raw['streams'] if s['codec_type']=='video');audio_streams=[s for s in raw['streams'] if s['codec_type']=='audio']
    if video['width']%2 or video['height']%2:raise ValueError('Odd source dimensions require an explicit padding/crop policy')
    if video.get('tags',{}).get('rotate') or any(abs(s.get('rotation',0))>0 for s in video.get('side_data_list',[])):raise ValueError('Rotated display matrix requires explicit normalization first')
    if audio_mode=='copy' and audio_streams and audio_streams[0]['codec_name'] not in ('aac','mp3','alac'):raise ValueError('Audio cannot be preserved in compatible MP4; approve AAC transcoding explicitly')
    def work(out):
        shutil.copyfile(project.artifact('subtitles','ru.ass'),out/'ru.ass')
        filt='ass=ru.ass'
        if decision.get('action')=='replace_plate':
            x,y,w,h=decision['roi'];filt=f'drawbox=x={x}:y={y}:w={w}:h={h}:color=0x{decision["color"]}:t=fill,'+filt
        args=[project.tools.ffmpeg,'-v','warning','-i',project.path/'original.mp4','-map','0:v:0','-map','0:a:0?',
              '-vf',filt,'-c:v','libx264','-threads','4','-preset','medium','-crf','18','-pix_fmt','yuv420p','-fps_mode','passthrough',
              '-c:a',audio_mode if audio_mode=='copy' else 'aac']
        if audio_mode=='aac':args+=['-b:a','192k']
        args+=['-movflags','+faststart','preview.mp4']
        project.tools.run(args,out,out/'commands.log')
        return {'filename':'preview.mp4','status':'preview_not_editorially_accepted','embedded_mode':mode,'restoration':decision.get('restoration'),
                'audio_mode':audio_mode,'full_frames_unchanged':False,'image_generation':False,
                'translation_revision':data['translation']['revision'],'subtitles_key':sub['key']}
    return project.stage('render',{'subtitles':sub['key'],'probe':info['key'],'embedded':decision,'mode':mode,'audio':audio_mode},work)
