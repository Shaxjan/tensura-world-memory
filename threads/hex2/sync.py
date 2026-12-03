"""Match fresh authorized snapshots; no Threads writes, no legacy ingestion."""
import argparse
import json
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
import memory


def reconcile(db, document):
    if document.get('source')!='threads_live':raise ValueError('Expected new live acquisition')
    mapped=[];review=[]
    for incoming in document.get('records',[]):
        if not incoming.get('at'):review.append({'reason':'missing timestamp'});continue
        dt=datetime.fromisoformat(incoming['at'].replace('Z','+00:00'))
        candidates=[]
        for r in db.execute('SELECT * FROM posts WHERE at IS NOT NULL'):
            delta=abs((dt-datetime.fromisoformat(r['at'].replace('Z','+00:00'))).total_seconds())
            if delta>120:continue
            same_id=incoming.get('threads_id') and incoming['threads_id']==r['threads_id']
            x=memory.fold(incoming.get('text'));y=memory.fold(r['text'])
            sim=SequenceMatcher(None,x,y).ratio() if x and y else 0
            left={m.get('sha256') for m in incoming.get('media',[]) if m.get('sha256')}
            right={m.get('sha256') for m in json.loads(r['media']) if m.get('sha256')}
            confidence=1.0 if same_id else .98 if sim==1 and delta<=2 else .93 if sim>=.85 and delta<=120 else .9 if left&right and delta<=2 else 0
            if confidence:candidates.append((confidence,r))
        candidates.sort(key=lambda c:-c[0])
        if candidates and (len(candidates)==1 or candidates[0][0]-candidates[1][0]>=.05):
            confidence,r=candidates[0]
            mapped.append(dict(incoming,source_key=r['source_key']))
            review.append({'number':r['number'],'confidence':confidence,'accepted':True,
                           'basis':'timestamp + independently acquired text/media or exact source ID'})
        elif candidates:
            review.append({'accepted':False,'reason':'ambiguous match','candidates':[r['number'] for _,r in candidates]})
        else:
            mapped.append(incoming)
            review.append({'source_key':incoming.get('source_key'),'confidence':None,'accepted':True,'basis':'new record'})
    if mapped:memory.ingest(db,dict(document,records=mapped))
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS match_audit(acquired_at TEXT, report TEXT, UNIQUE(acquired_at,report))')
        db.execute('INSERT OR IGNORE INTO match_audit VALUES(?,?)',(document['acquired_at'],json.dumps(review)))
    return review


def rebuild(db_path, data):
    """Restore portable current archive with its exact stable publication numbers."""
    db=memory.open_db(db_path)
    if db.execute('SELECT count(*) FROM posts').fetchone()[0]:raise ValueError('Restore requires an empty database')
    data=Path(data)
    with db:
        for filename in ('posts.jsonl','scheduled.jsonl'):
            for line in (data/filename).read_text('utf-8').splitlines():
                r=json.loads(line)
                db.execute('INSERT INTO posts(number,source_key,threads_id,url,text,at,status,format,media,annotations) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (r['number'],r['source_key'],r.get('threads_id'),r.get('url'),r.get('text'),r.get('date'),r['status'],
                     r['annotations']['codes']['format'][0],json.dumps(r['media']),json.dumps(r['annotations'])))
        for line in (data/'metrics.jsonl').read_text('utf-8').splitlines():
            r=json.loads(line);db.execute('INSERT INTO metrics VALUES(?,?,?)',(r['number'],r['observed_at'],r['payload']))
        for d in json.loads((data/'dictionary.json').read_text('utf-8')):
            db.execute('INSERT INTO dictionary VALUES(?,?,?,?)',(d['category'],d['code'],d['label'],'[]'))
        for line in (data/'topics.jsonl').read_text('utf-8').splitlines():
            r=json.loads(line);db.execute('INSERT INTO episodes VALUES(?,?,?)',(r['id'],r['label'],'[]'))
    db.close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',default=str(memory.HERE/'memory.sqlite'))
    p.add_argument('--restore');p.add_argument('--snapshot');p.add_argument('--watch-directory');a=p.parse_args()
    if a.restore:rebuild(a.db,a.restore)
    elif a.snapshot:
        with memory.open_db(a.db) as db:print(json.dumps(reconcile(db,json.loads(Path(a.snapshot).read_text('utf-8')))))
    elif a.watch_directory:
        seen=set()
        while True:
            for f in sorted(Path(a.watch_directory).glob('*.json')):
                key=(str(f),f.stat().st_mtime_ns)
                if key in seen:continue
                try:
                    with memory.open_db(a.db) as db:reconcile(db,json.loads(f.read_text('utf-8')))
                    seen.add(key)
                except (ValueError,KeyError,json.JSONDecodeError) as e:
                    print(json.dumps({'file':f.name,'error':str(e)}),flush=True)
            time.sleep(30)
    else:p.error('Choose --restore, --snapshot or --watch-directory')
