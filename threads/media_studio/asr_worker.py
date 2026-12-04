"""Isolated optional ASR process; stdout is not used as the transcript."""
import argparse,json,time
from pathlib import Path
from core import digest,write_json

def run(audio,output,model,cache,language,offline=False,revision=None):
    from faster_whisper import WhisperModel
    from faster_whisper.utils import download_model
    import importlib.metadata
    started=time.perf_counter()
    path=Path(download_model(model,cache_dir=cache,local_files_only=offline,revision=revision))
    weights={p.name:digest(p) for p in path.iterdir() if p.is_file()}
    engine=WhisperModel(str(path),device='cpu',compute_type='int8',cpu_threads=4,num_workers=1)
    segments,info=engine.transcribe(audio,language=language,word_timestamps=True,beam_size=5,vad_filter=True)
    result=[];raw=[]
    for segment in segments:
        words=[{'start':w.start,'end':w.end,'text':w.word,'probability':w.probability} for w in segment.words or []]
        raw.append({'start':segment.start,'end':segment.end,'text':segment.text,'words':words})
        chunks=[];pending=[]
        for w in words:
            pending.append(w)
            if w['text'].rstrip().endswith(('.','?','!')) or len(''.join(p['text'] for p in pending))>=52 or w['end']-pending[0]['start']>=4:
                chunks.append(pending);pending=[]
        if pending:chunks.append(pending)
        for chunk in chunks:
            result.append({'id':f'c{len(result)+1:04}','start':round(chunk[0]['start'],3),'end':round(chunk[-1]['end'],3),
                           'source':''.join(w['text'] for w in chunk).strip(),'translation':'','words':chunk})
        if not words:
            result.append({'id':f'c{len(result)+1:04}','start':round(segment.start,3),'end':round(segment.end,3),
                           'source':segment.text.strip(),'translation':'','words':[]})
    write_json(output,{'cues':result,'raw_segments':raw,'language':info.language,'language_probability':info.language_probability,
                       'model':model,'model_revision':revision,'model_files':weights,'faster_whisper':importlib.metadata.version('faster-whisper'),
                       'device':'cpu','compute_type':'int8','seconds':round(time.perf_counter()-started,3),
                       'review_required':True,'forced_alignment':False,'speaker_diarization':False,
                       'review_issues':[{'cue':c['id'],'word':w['text'],'probability':w['probability'],'reason':'low ASR confidence, not proof of an error'}
                                        for c in result for w in c.get('words',[]) if w['probability']<.6]})

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('audio');p.add_argument('output');p.add_argument('--model',default='tiny.en');p.add_argument('--cache',required=True);p.add_argument('--language',default='en');p.add_argument('--offline',action='store_true');p.add_argument('--revision');a=p.parse_args()
    run(a.audio,a.output,a.model,a.cache,a.language,a.offline,a.revision)
