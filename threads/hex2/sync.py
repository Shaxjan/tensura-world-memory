"""Match fresh authorized snapshots; no Threads writes, no legacy ingestion."""
import argparse
import json
import time
import hashlib
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
import memory


def refresh_annotations(db, keys):
    from catalog import classify,dictionary
    import curation
    curation.register(db)
    with db:
        for item in dictionary():
            old=db.execute('SELECT label FROM dictionary WHERE category=? AND code=?',(item['category'],item['code'])).fetchone()
            if old and old['label']!=item['label']:raise ValueError('HEX dictionary conflict')
            db.execute('INSERT OR IGNORE INTO dictionary VALUES(?,?,?,?)',(item['category'],item['code'],item['label'],'[]'))
    for key in keys:
        r=db.execute('SELECT * FROM posts WHERE source_key=?',(key,)).fetchone()
        if not r:continue
        old=json.loads(r['annotations']);fingerprint=memory.content_fingerprint(r)
        if old.get('content_fingerprint')==fingerprint:continue
        a=classify(r['text'] or '',r['format'] or 'TXT')
        for k in ('insights_url','threads_shortcode','weak_result','manual_override','scheduled_ui','date_precision','media_completeness','live_context','poll','poll_observed_at','thread_evidence'):
            if k in old:a[k]=old[k]
        a['content_fingerprint']=fingerprint
        a['episode']=a.get('episode') or 'unreviewed-'+hashlib.sha256(key.encode()).hexdigest()[:16]
        videos=[m['sha256'] for m in json.loads(r['media']) if m.get('type')=='video' and m.get('sha256')]
        a.update(video_ids=videos,video_id=videos[0] if videos else None)
        if old.get('manual_override'):a.update(old['manual_override'])
        a=curation.apply(r,a)
        with db:db.execute('INSERT OR IGNORE INTO episodes VALUES(?,?,?)',(a['episode'],a['summary'],'[]'))
        memory.annotate(db,r['number'],a)


def export_state(db):
    from import_meta import write_rows
    output=memory.HERE/'data';output.mkdir(exist_ok=True)
    rows=db.execute('SELECT * FROM posts ORDER BY number').fetchall()
    cards=[];topics={}
    for r in rows:
        out=memory.card(db,r,True);out.update(source_key=r['source_key'],annotations=json.loads(r['annotations']))
        cards.append(out);a=out['annotations'];eid=a.get('episode')
        if eid:topics.setdefault(eid,{'id':eid,'label':a.get('episode_review',{}).get('label',a.get('summary')),'posts':[],'review_required':a.get('classification_review_required',True)})['posts'].append(r['number'])
    for status,name in [('published','posts'),('scheduled','scheduled'),('planned','planned'),('cancelled','cancelled')]:
        write_rows(output/(name+'.jsonl'),[r for r in cards if r['status']==status])
    write_rows(output/'hex_index.jsonl',[memory.card(db,r) for r in rows])
    write_rows(output/'topics.jsonl',list(topics.values()))
    for table in ('metrics','revisions','repeats','post_sources','match_audit'):
        write_rows(output/(table+'.jsonl'),[dict(r) for r in db.execute('SELECT * FROM '+table)])
    (output/'dictionary.json').write_text(json.dumps([dict(r,aliases=json.loads(r['aliases'])) for r in db.execute('SELECT * FROM dictionary ORDER BY category,code')],ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'retests.json').write_text(json.dumps(memory.retest_queue(db),ensure_ascii=False,indent=2),encoding='utf-8')
    report=output/'import-report.json';d=json.loads(report.read_text('utf-8')) if report.exists() else {}
    import curation
    d.update(episode_review=curation.summary(db),topics=len(topics),current_published=sum(r['status']=='published' for r in rows),current_scheduled=sum(r['status']=='scheduled' for r in rows),
             db_posts_including_scheduled=len(rows),classified=sum(bool(json.loads(r['annotations']).get('codes')) for r in rows))
    d.update(original_urls=sum(bool(r['url']) for r in rows),
             insights_urls=sum(bool(json.loads(r['annotations']).get('insights_url')) for r in rows),
             known_views=sum((memory.latest_metrics(db,r['number'])[0] or {}).get('views') is not None for r in rows),
             recognized_episode_records=sum(json.loads(r['annotations']).get('episode_review',{}).get('status')=='event_reviewed' and json.loads(r['annotations'])['episode_review'].get('kind')=='episode' for r in rows))
    report.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8')
    drafts=output/'drafts.jsonl'
    if drafts.exists():
        values=[json.loads(line) for line in drafts.read_text('utf-8').splitlines()]
        for value in values:
            row=next((r for r in rows if r['source_key']==value['source_key']),None)
            if row:value.update(current_status=row['status'],publication_number=row['number'])
        write_rows(drafts,values)


def reconcile(db, document, persist=False, rebuild_semantic=True):
    if document.get('source')!='threads_live':raise ValueError('Expected new live acquisition')
    if document.get('capture_kind')=='scheduled_ui':
        from scheduled import normalize
        document=normalize(document)
    mapped=[];review=[]
    for incoming in document.get('records',[]):
        if document.get('capture_kind')=='scheduled_ui':
            # Full caption + minute slot, across scheduled/planned rows only. A past
            # published copy must not consume a newly planned retest of that text.
            matches=[r for r in db.execute("SELECT * FROM posts WHERE status IN ('scheduled','planned')")
                     if memory.fold(r['text'])==memory.fold(incoming['text'])]
            if len(matches)==1:
                r=matches[0]
                within_minute=r['at'] and datetime.fromisoformat(r['at'].replace('Z','+00:00')).replace(second=0,microsecond=0)==datetime.fromisoformat(incoming['at'])
                mapped.append(dict(incoming,source_key=r['source_key'],at=None if within_minute else incoming['at']))
                review.append({'number':r['number'],'accepted':True,'confidence':.99 if within_minute else .96,
                               'basis':'fresh scheduled UI: unique full caption; minute slot; source seconds preserved if equal'})
                continue
        observed=incoming.get('url') or incoming.get('observed_insights_url')
        shortcode=observed.split('/post/')[-1].split('?')[0] if observed and '/post/' in observed else None
        known=[r for r in db.execute('SELECT * FROM posts') if shortcode and
               ((r['url'] and r['url'].split('/post/')[-1].split('?')[0]==shortcode) or
                json.loads(r['annotations']).get('threads_shortcode')==shortcode)]
        if len(known)==1:
            r=known[0]
            mapped.append(dict(incoming,source_key=r['source_key'],text=None if incoming.get('partial_text') else incoming.get('text')))
            review.append({'number':r['number'],'confidence':1.0,'accepted':True,'basis':'observed shortcode equals previously verified source link'})
            if incoming.get('observed_insights_url'):
                a=json.loads(r['annotations']);a.update(insights_url=incoming['observed_insights_url'],threads_shortcode=shortcode)
                with db:db.execute('UPDATE posts SET annotations=? WHERE number=?',(json.dumps(a,ensure_ascii=False),r['number']))
            continue
        if not incoming.get('at'):
            text=memory.fold(incoming.get('text'))
            exact=[r for r in db.execute("SELECT * FROM posts WHERE status='published'")
                   if text and text==memory.fold(r['text'])]
            if len(exact)==1 and not incoming.get('partial_text'):
                r=exact[0]
                mapped.append(dict(incoming,source_key=r['source_key'],text=None,at=None))
                review.append({'number':r['number'],'confidence':.96,'accepted':True,
                               'basis':'unique full normalized text; author-scoped Insights; timestamp retained from official export',
                               'insights_url':incoming.get('observed_insights_url')})
                if incoming.get('observed_insights_url'):
                    a=json.loads(r['annotations']);a['insights_url']=incoming['observed_insights_url']
                    a['threads_shortcode']=incoming['observed_insights_url'].split('/post/')[-1].split('?')[0]
                    with db:db.execute('UPDATE posts SET annotations=? WHERE number=?',(json.dumps(a,ensure_ascii=False),r['number']))
            else:review.append({'accepted':False,'reason':'missing timestamp and no unique full-text match'})
            continue
        dt=datetime.fromisoformat(incoming['at'].replace('Z','+00:00'))
        candidates=[]
        for r in db.execute('SELECT * FROM posts WHERE at IS NOT NULL'):
            delta=abs((dt-datetime.fromisoformat(r['at'].replace('Z','+00:00'))).total_seconds())
            if delta>120:continue
            same_id=incoming.get('threads_id') and incoming['threads_id']==r['threads_id']
            x=memory.fold(incoming.get('text'));y=memory.fold(r['text'])
            sim=SequenceMatcher(None,x,y).ratio() if x and y else 0
            prefix=bool(incoming.get('partial_text') and len(x)>=60 and y.startswith(x))
            left={m.get('sha256') for m in incoming.get('media',[]) if m.get('sha256')}
            right={m.get('sha256') for m in json.loads(r['media']) if m.get('sha256')}
            confidence=1.0 if same_id else .98 if sim==1 and delta<=2 else .97 if prefix and delta<=120 else .93 if sim>=.85 and delta<=120 else .9 if left&right and delta<=2 else 0
            if confidence:candidates.append((confidence,r))
        candidates.sort(key=lambda c:-c[0])
        if candidates and (len(candidates)==1 or candidates[0][0]-candidates[1][0]>=.05):
            confidence,r=candidates[0]
            mapped.append(dict(incoming,source_key=r['source_key'],text=None if incoming.get('partial_text') else incoming.get('text')))
            review.append({'number':r['number'],'confidence':confidence,'accepted':True,
                           'basis':'timestamp + independently acquired text/media or exact source ID'})
        elif candidates:
            review.append({'accepted':False,'reason':'ambiguous match','candidates':[r['number'] for _,r in candidates]})
        else:
            if document.get('capture_kind')=='scheduled_ui':
                occupied=[r['number'] for r in db.execute("SELECT number,at FROM posts WHERE status IN ('scheduled','planned') AND at IS NOT NULL")
                          if abs((dt-datetime.fromisoformat(r['at'].replace('Z','+00:00'))).total_seconds())<60]
                if occupied:
                    review.append({'accepted':False,'reason':'scheduled slot occupied but content changed; review before adding a possible duplicate','candidates':occupied})
                    continue
            if incoming.get('partial_text'):
                review.append({'accepted':False,'reason':'partial text without reliable archive match'})
            else:
                mapped.append(incoming)
                review.append({'source_key':incoming.get('source_key'),'confidence':None,'accepted':True,'basis':'new record'})
    if mapped:
        memory.ingest(db,dict(document,records=mapped))
        refresh_annotations(db,[r['source_key'] for r in mapped])
        for incoming in mapped:
            if not any(k in incoming for k in ('context_description','poll','thread_evidence')):continue
            row=db.execute('SELECT * FROM posts WHERE source_key=?',(incoming['source_key'],)).fetchone()
            annotation=json.loads(row['annotations'])
            if incoming.get('context_description'):
                annotation['live_context']={'description':incoming['context_description'],'url':incoming.get('url'),
                                            'observed_at':document['acquired_at']}
                annotation['summary']=incoming['context_description'][:230]
            if incoming.get('poll'):
                annotation['poll']=incoming['poll'];annotation['poll_observed_at']=incoming.get('metrics_at',document['acquired_at'])
            if incoming.get('thread_evidence'):annotation['thread_evidence']=incoming['thread_evidence']
            memory.annotate(db,row['number'],annotation)
        if document.get('capture_kind')=='scheduled_ui':
            for incoming in mapped:
                row=db.execute('SELECT * FROM posts WHERE source_key=?',(incoming['source_key'],)).fetchone()
                annotation=json.loads(row['annotations'])
                annotation['scheduled_ui']={'display':incoming['scheduled_display'],'source_page':document['source_page'],
                    'observed_at':document['acquired_at'],'source_time_retained':incoming.get('at') is None}
                if incoming.get('at'):annotation['date_precision']='minute'
                annotation['media_completeness']='unknown'
                memory.annotate(db,row['number'],annotation)
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS match_audit(acquired_at TEXT, report TEXT, UNIQUE(acquired_at,report))')
        db.execute('INSERT OR IGNORE INTO match_audit VALUES(?,?)',(document['acquired_at'],json.dumps(review)))
    if persist:
        export_state(db)
        try:
            import semantic
            data=semantic.HERE/'data/semantic.npz'
            if rebuild_semantic and data.exists():
                current=semantic.load_index(str(data),data.stat().st_mtime_ns)
                if current['signature'].item()!=semantic.signature(semantic.index_rows(db)):semantic.build(db)
        except ImportError:pass
    return review


def rebuild(db_path, data):
    """Restore portable current archive with its exact stable publication numbers."""
    db=memory.open_db(db_path)
    if db.execute('SELECT count(*) FROM posts').fetchone()[0]:raise ValueError('Restore requires an empty database')
    data=Path(data)
    with db:
        report=data/'import-report.json'
        if report.exists():
            db.execute("INSERT OR REPLACE INTO state VALUES('official_archive_sha',?)",(json.loads(report.read_text('utf-8'))['source_sha256'],))
        for filename in ('posts.jsonl','scheduled.jsonl','planned.jsonl','cancelled.jsonl'):
            if not (data/filename).exists():continue
            for line in (data/filename).read_text('utf-8').splitlines():
                r=json.loads(line)
                db.execute('INSERT INTO posts(number,source_key,threads_id,url,text,at,status,format,media,annotations) VALUES(?,?,?,?,?,?,?,?,?,?)',
                    (r['number'],r['source_key'],r.get('threads_id'),r.get('url'),r.get('text'),r.get('date'),r['status'],
                     r['annotations']['codes']['format'][0],json.dumps(r['media']),json.dumps(r['annotations'])))
        for line in (data/'metrics.jsonl').read_text('utf-8').splitlines():
            r=json.loads(line);db.execute('INSERT INTO metrics VALUES(?,?,?)',(r['number'],r['observed_at'],r['payload']))
        for d in json.loads((data/'dictionary.json').read_text('utf-8')):
            db.execute('INSERT INTO dictionary VALUES(?,?,?,?)',(d['category'],d['code'],d['label'],json.dumps(d.get('aliases',[]))))
        for line in (data/'topics.jsonl').read_text('utf-8').splitlines():
            r=json.loads(line);db.execute('INSERT INTO episodes VALUES(?,?,?)',(r['id'],r['label'],'[]'))
        for table in ('revisions','repeats','post_sources','match_audit'):
            path=data/(table+'.jsonl')
            if not path.exists():continue
            allowed={r[1] for r in db.execute('PRAGMA table_info('+table+')')}
            for line in path.read_text('utf-8').splitlines():
                row=json.loads(line)
                if not set(row)<=allowed:raise ValueError('Unexpected archive fields')
                columns=list(row)
                db.execute('INSERT INTO '+table+'('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')',tuple(row[c] for c in columns))
    db.close()


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',default=str(memory.HERE/'memory.sqlite'))
    p.add_argument('--restore');p.add_argument('--snapshot');p.add_argument('--watch-directory');a=p.parse_args()
    if a.restore:rebuild(a.db,a.restore)
    elif a.snapshot:
        with memory.open_db(a.db) as db:print(json.dumps(reconcile(db,json.loads(Path(a.snapshot).read_text('utf-8')),persist=True)))
    elif a.watch_directory:
        seen=set()
        while True:
            for f in sorted(Path(a.watch_directory).glob('*.json')):
                key=(str(f),f.stat().st_mtime_ns)
                if key in seen:continue
                try:
                    with memory.open_db(a.db) as db:reconcile(db,json.loads(f.read_text('utf-8')),persist=True)
                    seen.add(key)
                except (ValueError,KeyError,json.JSONDecodeError) as e:
                    print(json.dumps({'file':f.name,'error':str(e)}),flush=True)
            time.sleep(30)
    else:p.error('Choose --restore, --snapshot or --watch-directory')
