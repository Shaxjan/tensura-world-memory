"""Optional local multilingual ONNX retrieval. Documents never leave this host."""
import hashlib
import json
from pathlib import Path
from functools import lru_cache
import threading

HERE=Path(__file__).resolve().parent
MODEL='sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2'
CACHE=HERE.parents[2]/'hex-model-cache'
_build_lock=threading.Lock()
_build_status={'state':'idle'}


def build_state():return dict(_build_status)


def request_build(db_path):
    """One background refresh per server; stale indexes never rank new content."""
    if not (HERE/'data/semantic.npz').exists() or not _build_lock.acquire(blocking=False):return
    def worker():
        import memory
        try:
            _build_status.update(state='running',error=None)
            with memory.open_db(db_path) as db:
                path=HERE/'data/semantic.npz'
                current=load_index(str(path),path.stat().st_mtime_ns)
                if current['signature'].item()!=signature(index_rows(db)):build(db)
            _build_status.update(state='idle')
        except Exception as e:_build_status.update(state='unavailable',error=type(e).__name__)
        finally:_build_lock.release()
    threading.Thread(target=worker,daemon=True).start()


def signature(rows):
    return hashlib.sha256(json.dumps([(r['number'],text_for(r)) for r in rows],sort_keys=True).encode()).hexdigest()


@lru_cache(maxsize=2)
def _reply_rows(path,mtime):
    result=[]
    for i,line in enumerate(Path(path).read_text('utf-8').splitlines()):
        r=json.loads(line)
        result.append(dict(r,number=-i-1,annotations='{}'))
    return result


def reply_rows(db=None):
    if db is not None:
        context=db.execute("SELECT value FROM state WHERE key='official_archive_sha'").fetchone()
        if not context:return []
        report=HERE/'data/import-report.json'
        if not report.exists() or json.loads(report.read_text('utf-8')).get('source_sha256')!=context[0]:return []
    path=HERE/'data/replies.jsonl'
    return _reply_rows(str(path),path.stat().st_mtime_ns) if path.exists() else []


def index_rows(db):
    return db.execute("SELECT * FROM posts WHERE status!='cancelled' ORDER BY number").fetchall()+reply_rows(db)


@lru_cache(maxsize=1)
def model():
    from fastembed import TextEmbedding
    return TextEmbedding(model_name=MODEL,cache_dir=str(CACHE),threads=2)


def text_for(row):
    a=json.loads(row['annotations'])
    return (row['text'] or '')+' '+a.get('visual_annotation',{}).get('description','')+' '+a.get('live_context',{}).get('description','')


def build(db, destination=None):
    import numpy as np
    rows=index_rows(db)
    docs=[];numbers=[]
    for r in rows:
        text=text_for(r)
        for start in range(0,max(1,len(text)),700):
            docs.append(text[start:start+900] or 'Содержание неизвестно')
            numbers.append(r['number'])
    vectors=np.array(list(model().embed(docs,batch_size=32)),dtype=np.float32)
    vectors/=np.maximum(np.linalg.norm(vectors,axis=1,keepdims=True),1e-12)
    dest=Path(destination or HERE/'data/semantic.npz')
    temporary=dest.with_name(dest.stem+'.tmp.npz')
    np.savez_compressed(temporary,vectors=vectors,numbers=np.array(numbers,dtype=np.int64),signature=signature(rows),model=MODEL)
    temporary.replace(dest)
    result={'model':MODEL,'records':len(rows),'publication_records':sum(r['number']>0 for r in rows),'reply_records':sum(r['number']<0 for r in rows),'chunks':len(docs),'dimensions':int(vectors.shape[1]),
            'bytes':dest.stat().st_size,'source_signature':signature(rows),'local_only':True,
            'license':'Apache-2.0','model_documentation':'https://qdrant.github.io/fastembed/examples/Supported_Models/'}
    dest.with_suffix('.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    return result


@lru_cache(maxsize=2)
def load_index(path,mtime):
    import numpy as np
    with np.load(path,allow_pickle=False) as data:return {k:data[k].copy() for k in data.files}


def rank(db,text):
    path=HERE/'data/semantic.npz'
    if not path.exists() or not text.strip():return {},'not_built'
    try:
        import numpy as np
        data=load_index(str(path),path.stat().st_mtime_ns)
        rows=index_rows(db)
        if data['signature'].item()!=signature(rows):return {},'stale'
        v=next(model().embed([text]));v=v/max(float(np.linalg.norm(v)),1e-12)
        similarities=data['vectors']@v
        scores={}
        for number,score in zip(data['numbers'],similarities):
            number=int(number);scores[number]=max(scores.get(number,-1),float(score))
        return scores,'ready'
    except ImportError:return {},'optional_dependencies_missing'
    except Exception as exc:return {},'unavailable:'+type(exc).__name__


if __name__=='__main__':
    import memory
    with memory.open_db(HERE/'memory.sqlite') as db:print(json.dumps(build(db)))
