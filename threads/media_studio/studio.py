"""CLI and local UI entry point for Media Studio 1.0."""
import argparse,json
from pathlib import Path
from core import Project,Tools,import_mp4,write_json
import pipeline,quality,catalog

HERE=Path(__file__).resolve().parent

def action(root,tools,pid,operation,payload):
    p=Project(root,pid,tools)
    with p.locked():
        p.event('action_requested',operation=operation)
        try:result=_execute(p,root,operation,payload)
        except Exception as exc:
            p.event('action_failed',operation=operation,error=str(exc));raise
        p.event('action_completed',operation=operation)
        return result


def _execute(p,root,operation,payload):
    if operation=='probe':return pipeline.probe(p)
    if operation=='frames':return pipeline.frames(p)
    if operation=='asr':return pipeline.transcribe(p,model=payload.get('model','tiny.en'),cache=root/'models',language=payload.get('language','en'),offline=payload.get('offline',False))
    if operation=='srt':
        temp=p.path/'incoming.srt';temp.write_text(payload['text'],encoding='utf-8')
        try:return pipeline.import_srt(p,temp)
        finally:temp.unlink(missing_ok=True)
    if operation=='translation':return pipeline.save_translation(p,payload['cues'],payload.get('editor','local editor'),payload.get('expected_revision'))
    if operation=='translation_decision':return pipeline.decide_translation(p,payload['accepted'],payload.get('editor','local editor'),payload['reason'])
    if operation=='mode':return pipeline.configure_mode(p,**payload)
    if operation=='render':return pipeline.render(p,style=payload.get('style'),audio_mode=payload.get('audio_mode','copy'))
    if operation=='qc':return quality.qc(p)
    if operation=='review':return quality.review(p,**payload)
    raise ValueError('Unknown operation')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--workspace',type=Path,default=HERE/'workspace')
    parser.add_argument('--ffmpeg');parser.add_argument('--ffprobe');sub=parser.add_subparsers(dest='command',required=True)
    p=sub.add_parser('import');p.add_argument('file',type=Path)
    p=sub.add_parser('run');p.add_argument('project');p.add_argument('operation');p.add_argument('--payload',type=Path)
    p=sub.add_parser('status');p.add_argument('project')
    p=sub.add_parser('timeline');p.add_argument('project');p.add_argument('--output',type=Path,required=True)
    p=sub.add_parser('catalog');p.add_argument('file',type=Path)
    p=sub.add_parser('hex-check');p.add_argument('item');p.add_argument('text')
    p=sub.add_parser('serve');p.add_argument('--port',type=int,default=8770)
    a=parser.parse_args();root=a.workspace.resolve();root.mkdir(parents=True,exist_ok=True)
    config=HERE/'tools.local.json';settings=json.loads(config.read_text('utf-8-sig')) if config.exists() else {}
    tools=Tools(a.ffmpeg or settings.get('ffmpeg'),a.ffprobe or settings.get('ffprobe'))
    if a.command=='serve':
        from webui import serve
        serve(root,tools,a.port);return
    if a.command=='import':
        p=import_mp4(root,a.file,tools)
        with p.locked():pipeline.probe(p);pipeline.frames(p)
        result={'project':p.read()['id'],'original':str(p.path/'original.mp4')}
    elif a.command=='run':result=action(root,tools,a.project,a.operation,json.loads(a.payload.read_text('utf-8')) if a.payload else {})
    elif a.command=='status':
        p=Project(root,a.project,tools);result={'project':p.read(),'quality':quality.acceptance(p)}
    elif a.command=='timeline':write_json(a.output,pipeline.timeline(Project(root,a.project,tools)));result={'output':str(a.output)}
    elif a.command=='catalog':result=catalog.save(root,json.loads(a.file.read_text('utf-8')))
    elif a.command=='hex-check':result=catalog.check_hex(root,a.item,a.text)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':main()
