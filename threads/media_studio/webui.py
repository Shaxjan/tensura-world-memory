"""Loopback-only browser UI. One heavy worker; no remote browser automation."""
import json,mimetypes,re,threading,uuid
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse,parse_qs
from core import Project,child,digest,import_mp4,now
import catalog,pipeline,quality

def serve(root,tools,port):
    from studio import action
    executor=ThreadPoolExecutor(max_workers=1);jobs={};lock=threading.Lock()
    def submit(operation):
        jid=uuid.uuid4().hex
        with lock:jobs[jid]={'state':'queued','created_at':now()}
        def worker():
            with lock:jobs[jid]['state']='running'
            try:
                result=operation()
                with lock:jobs[jid].update(state='complete',result=result)
            except Exception as e:
                with lock:jobs[jid].update(state='failed',error=str(e))
        executor.submit(worker);return {'job':jid}
    class Handler(BaseHTTPRequestHandler):
        def allowed(self,write=False):
            hosts={f'127.0.0.1:{port}',f'localhost:{port}'}
            if self.headers.get('Host') not in hosts:return False
            return not write or self.headers.get('Origin') in {None}|{'http://'+h for h in hosts}
        def reply(self,data,status=200):
            body=json.dumps(data,ensure_ascii=False).encode();self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_GET(self):
            if not self.allowed():self.send_error(403);return
            q=urlparse(self.path)
            try:
                if q.path=='/':
                    body=Path(__file__).with_name('ui.html').read_bytes();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body);return
                if q.path=='/api/projects':
                    return self.reply([json.loads(p.read_text('utf-8')) for p in root.glob('*/project.json')])
                if q.path=='/api/health':return self.reply({'application':'mir-pottera-media-studio','version':'1.0.0','loopback_only':True,'publishing':False})
                if q.path=='/api/catalog':return self.reply(catalog.list_items(root))
                if q.path.startswith('/api/job/'):
                    with lock:return self.reply(jobs.get(q.path.split('/')[-1],{'state':'unknown'}))
                if q.path.startswith('/api/project/'):
                    p=Project(root,q.path.split('/')[-1],tools);d=p.read()
                    return self.reply({'project':d,'timeline':pipeline.timeline(p) if d['stages'].get('transcript') else None,'quality':quality.acceptance(p)})
                if q.path.startswith('/file/'):
                    parts=q.path.split('/');p=Project(root,parts[2],tools);relative='/'.join(parts[3:]);path=child(p.path,relative)
                    state=p.read();expected={'original.mp4':state['source']['sha256']}
                    expected.update({f:h for s in state['stages'].values() for f,h in s['outputs'].items()})
                    allowed=set(expected)
                    if relative not in allowed or not path.is_file():self.send_error(404);return
                    if digest(path)!=expected[relative]:self.send_error(409,'Artifact changed; processing/delivery refused');return
                    total=path.stat().st_size;start=0;end=total-1;partial=self.headers.get('Range')
                    if partial:
                        m=re.fullmatch(r'bytes=(\d+)-(\d*)',partial)
                        if not m:self.send_error(416);return
                        start=int(m[1]);end=min(int(m[2]) if m[2] else end,end)
                        if start>end:self.send_error(416);return
                    self.send_response(206 if partial else 200);self.send_header('Content-Type',mimetypes.guess_type(path)[0] or 'application/octet-stream');self.send_header('Accept-Ranges','bytes');self.send_header('Content-Length',str(end-start+1))
                    if partial:self.send_header('Content-Range',f'bytes {start}-{end}/{total}')
                    if parse_qs(q.query).get('download'):self.send_header('Content-Disposition','attachment; filename="'+path.name+'"')
                    self.end_headers()
                    with path.open('rb') as f:
                        f.seek(start);remaining=end-start+1
                        while remaining:
                            b=f.read(min(65536,remaining))
                            if not b:break
                            self.wfile.write(b);remaining-=len(b)
                    return
                self.send_error(404)
            except (ValueError,KeyError) as e:self.reply({'error':str(e)},400)
        def do_POST(self):
            if not self.allowed(write=True):self.send_error(403);return
            q=urlparse(self.path)
            try:
                length=int(self.headers.get('Content-Length','0'))
                if length<=0 or length>250_000_000:self.send_error(413);return
                if q.path=='/api/import':
                    filename=Path(parse_qs(q.query).get('filename',['uploaded.mp4'])[0]).name
                    if not filename.lower().endswith('.mp4'):raise ValueError('Expected MP4 filename')
                    upload=root/'uploads';upload.mkdir(exist_ok=True);tmp=upload/(uuid.uuid4().hex+'.mp4')
                    with tmp.open('wb') as f:
                        remaining=length
                        while remaining:
                            b=self.rfile.read(min(1024*1024,remaining))
                            if not b:raise ValueError('Truncated upload')
                            f.write(b);remaining-=len(b)
                    def imported():
                        try:
                            p=import_mp4(root,tmp,tools)
                            with p.locked():
                                d=p.read()
                                if d['source']['filename']==tmp.name:d['source']['filename']=filename;p.save(d)
                                catalog.ensure_project(root,p.read())
                                p.event('browser_import',filename=filename)
                                pipeline.probe(p);pipeline.frames(p)
                            return {'project':p.read()['id']}
                        finally:tmp.unlink(missing_ok=True)
                    return self.reply(submit(imported),202)
                if length>5_000_000:self.send_error(413);return
                payload=json.loads(self.rfile.read(length).decode('utf-8'))
                if q.path=='/api/action':return self.reply(submit(lambda:action(root,tools,payload['project'],payload['operation'],payload.get('payload',{}))),202)
                if q.path=='/api/catalog':return self.reply(catalog.save(root,payload))
                if q.path=='/api/hex-check':return self.reply(catalog.check_hex(root,payload['id'],payload['text']))
                self.send_error(404)
            except (ValueError,KeyError,TypeError) as e:self.reply({'error':str(e)},400)
        def log_message(self,*_):pass
    ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
