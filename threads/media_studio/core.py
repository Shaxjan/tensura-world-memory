"""Immutable sources, content-addressed stages, append-only operation history."""
import contextlib,hashlib,json,math,os,re,shutil,subprocess,threading,time,uuid
from datetime import datetime,timezone
from pathlib import Path

VERSION='1.0.0'
def now():return datetime.now(timezone.utc).isoformat()
def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        while b:=f.read(1024*1024):h.update(b)
    return h.hexdigest()
def key(value):
    def canonical(v):
        if isinstance(v,float):
            if not math.isfinite(v):raise ValueError('Non-finite cache input')
            return int(v) if v.is_integer() else v
        if isinstance(v,dict):return {k:canonical(x) for k,x in v.items()}
        if isinstance(v,(list,tuple)):return [canonical(x) for x in v]
        return v
    return hashlib.sha256(json.dumps(canonical(value),sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()
def write_json(path,value):
    path=Path(path);tmp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    tmp.write_text(json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8');tmp.replace(path)
def child(root,path):
    root=Path(root).resolve();path=(root/path).resolve()
    if path!=root and root not in path.parents:raise ValueError('Path escapes project')
    return path

class Tools:
    def __init__(self,ffmpeg=None,ffprobe=None,timeout=600):
        self.ffmpeg=str(ffmpeg or os.environ.get('STUDIO_FFMPEG') or shutil.which('ffmpeg') or '')
        self.ffprobe=str(ffprobe or os.environ.get('STUDIO_FFPROBE') or shutil.which('ffprobe') or '')
        self.timeout=timeout;self._versions=None
    def versions(self):
        if self._versions is None:
            self._versions={}
            for name in ('ffmpeg','ffprobe'):
                path=getattr(self,name)
                if not path:raise ValueError(f'{name} unavailable; configure local tool path')
                r=subprocess.run([path,'-version'],capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=20,check=True)
                self._versions[name]=r.stdout.splitlines()[0]
                self._versions[name+'_sha256']=digest(path)
        return self._versions
    def run(self,args,cwd,log,timeout=None):
        started=time.perf_counter();peak=0;cpu_seconds=0;timed_out=False;stop=threading.Event()
        p=subprocess.Popen([str(a) for a in args],cwd=cwd,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        def sample():
            nonlocal peak,cpu_seconds
            try:
                import psutil
                proc=psutil.Process(p.pid)
                while not stop.is_set():
                    try:
                        processes=[proc]+proc.children(recursive=True)
                        peak=max(peak,sum(x.memory_info().rss for x in processes))
                        cpu_seconds=max(cpu_seconds,sum(x.cpu_times().user+x.cpu_times().system for x in processes))
                    except psutil.Error:break
                    stop.wait(.1)
            except Exception:pass  # Optional resource sampling must tolerate a fast-exiting child.
        watcher=threading.Thread(target=sample,daemon=True);watcher.start()
        try:out,err=p.communicate(timeout=timeout or self.timeout)
        except subprocess.TimeoutExpired:
            p.kill();out,err=p.communicate();timed_out=True
        finally:stop.set();watcher.join(timeout=1)
        elapsed=time.perf_counter()-started
        with Path(log).open('a',encoding='utf-8') as f:
            f.write(json.dumps({'argv':[str(a) for a in args],'returncode':p.returncode,'seconds':round(elapsed,3),'peak_child_rss_bytes':peak or None,'sampled_child_cpu_seconds':round(cpu_seconds,3),'timed_out':timed_out},ensure_ascii=False)+'\n')
            f.write(err.decode('utf-8',errors='replace')+'\n')
        if timed_out:raise TimeoutError('Stage exceeded configured process timeout; command and stderr logged')
        if p.returncode:raise RuntimeError('Media command failed; inspect stage log')
        return out.decode('utf-8',errors='replace')
    def probe(self,path,cwd,log):
        return json.loads(self.run([self.ffprobe,'-v','error','-show_format','-show_streams','-of','json',str(Path(path).resolve())],cwd,log))

class Project:
    def __init__(self,root,pid,tools):
        if not re.fullmatch(r'[a-f0-9]{24}',pid):raise ValueError('Invalid project ID')
        self.path=child(root,pid);self.tools=tools
        if not (self.path/'project.json').is_file():raise ValueError('Unknown project')
    def read(self):return json.loads((self.path/'project.json').read_text('utf-8'))
    def save(self,data):write_json(self.path/'project.json',data)
    def event(self,event,**data):
        with (self.path/'history.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps(dict(at=now(),event=event,**data),ensure_ascii=False)+'\n')
    @contextlib.contextmanager
    def locked(self):
        lock=self.path/'operation.lock'
        try:fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY)
        except FileExistsError:raise RuntimeError('Project is busy; inspect a stale lock after a crashed process')
        try:
            os.write(fd,str(os.getpid()).encode());os.close(fd)
            if digest(self.path/'original.mp4')!=self.read()['source']['sha256']:raise ValueError('Original changed; processing refused')
            yield
        finally:lock.unlink(missing_ok=True)
    def stage(self,name,inputs,operation):
        # A release changes VERSION. During development, fingerprint the stage
        # body too so edited stage logic cannot reuse an obsolete result.
        import inspect
        try:implementation=hashlib.sha256(inspect.getsource(operation).encode()).hexdigest()
        except (OSError,TypeError):implementation=VERSION
        ident=key({'version':VERSION,'implementation':implementation,'source':self.read()['source']['sha256'],'stage':name,'inputs':inputs,'tools':self.tools.versions()})
        data=self.read();old=data['stages'].get(name)
        if old and old.get('status')=='complete' and old['key']==ident and all(child(self.path,f).is_file() and digest(child(self.path,f))==h for f,h in old['outputs'].items()):
            self.event('cache_hit',stage=name,key=ident);return dict(old,reused=True)
        out=self.path/'stages'/name/(ident[:16]+'-'+uuid.uuid4().hex[:8]);out.mkdir(parents=True)
        start=time.perf_counter();self.event('stage_started',stage=name,key=ident)
        try:
            result=operation(out)
            files=[p for p in out.rglob('*') if p.is_file()]
            record={'status':'complete','key':ident,'directory':str(out.relative_to(self.path)).replace('\\','/'),
                    'outputs':{str(p.relative_to(self.path)).replace('\\','/'):digest(p) for p in files},
                    'result':result,'seconds':round(time.perf_counter()-start,3),'completed_at':now()}
        except Exception as exc:
            self.event('stage_failed',stage=name,key=ident,error=str(exc),seconds=round(time.perf_counter()-start,3));raise
        data=self.read();data['stages'][name]=record;self.save(data);self.event('stage_completed',stage=name,**record)
        return dict(record,reused=False)
    def artifact(self,stage,name):
        record=self.read()['stages'].get(stage)
        if not record:raise ValueError(f'{stage} has not completed')
        path=child(self.path,record['directory'])/name
        relative=str(path.relative_to(self.path)).replace('\\','/')
        if relative not in record['outputs'] or not path.is_file() or digest(path)!=record['outputs'][relative]:raise ValueError('Artifact missing or changed')
        return path

def import_mp4(root,source,tools):
    source=Path(source).resolve()
    if not source.is_file() or source.suffix.lower()!='.mp4':raise ValueError('Expected existing MP4')
    sha=digest(source);pid=sha[:24];path=child(root,pid);path.mkdir(parents=True,exist_ok=True)
    if (path/'project.json').exists():
        p=Project(root,pid,tools)
        if p.read()['source']['sha256']!=sha:raise ValueError('Project identifier collision; full source hashes differ')
        with p.locked():pass
        from catalog import ensure_project
        ensure_project(Path(root),p.read())
        return p
    temporary=path/('original-'+uuid.uuid4().hex+'.tmp');shutil.copyfile(source,temporary)
    if digest(temporary)!=sha:temporary.unlink();raise ValueError('Source changed during import')
    temporary.replace(path/'original.mp4')
    write_json(path/'project.json',{'schema':1,'id':pid,'created_at':now(),'source':{'sha256':sha,'filename':source.name,'bytes':source.stat().st_size},
                'stages':{},'translation':None,'decisions':{},'mode':'unclassified','editorial':{'status':'unreviewed','permission':'unknown'}})
    p=Project(root,pid,tools);p.event('imported',sha256=sha,filename=source.name)
    from catalog import ensure_project
    ensure_project(Path(root),p.read());return p
