"""Import only publication-related fields from an immutable official Meta ZIP."""
import argparse
import hashlib
import json
import sqlite3
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import memory
from catalog import dictionary, classify, EPISODES

HERE=Path(__file__).resolve().parent


def repair(value):
    if not isinstance(value,str):return value
    try:
        candidate=value.encode('latin1').decode('utf-8')
        return candidate
    except (UnicodeEncodeError,UnicodeDecodeError):return value


def iso(timestamp):
    return datetime.fromtimestamp(timestamp,timezone.utc).isoformat() if timestamp else None


def media_kind(path,header):
    # Meta occasionally omits a video's extension. Trust the container signature.
    return 'video' if path.lower().endswith('.mp4') or header[4:8]==b'ftyp' else 'image'


def write_rows(path,rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(''.join(json.dumps(r,ensure_ascii=False,separators=(',',':'))+'\n' for r in rows),encoding='utf-8')
    tmp.replace(path)


def run(zip_path,output,db_path):
    output=Path(output); output.mkdir(parents=True,exist_ok=True)
    with open(zip_path,'rb') as f: archive_sha=hashlib.file_digest(f,'sha256').hexdigest()
    acquired_at=iso(Path(zip_path).stat().st_mtime)
    posts=[];replies=[];drafts=[];media={};missing=[]
    with zipfile.ZipFile(zip_path) as z:
        if z.testzip():raise ValueError('Corrupt archive')
        profile=json.loads(z.read('threads/personal_information.json'))
        def find_username(x):
            if isinstance(x,dict):
                if 'Username' in x:return x['Username'].get('value')
                for v in x.values():
                    result=find_username(v)
                    if result:return result
            elif isinstance(x,list):
                for v in x:
                    result=find_username(v)
                    if result:return result
        if find_username(profile)!='mirpottera':raise ValueError('Unexpected account')
        rows=json.loads(z.read('threads/threads_and_replies.json'))['text_post_app_text_posts']
        for r in rows:
            parts=r.get('media',[])
            flags={p.get('text_app_post',{}).get('is_reply') for p in parts}
            if flags not in ({True},{False}):raise ValueError('Mixed or missing reply flag')
            texts=list(dict.fromkeys(repair(p.get('title','')) for p in [r]+parts if p.get('title')))
            timestamp=min(p['creation_timestamp'] for p in parts)
            related=[]
            for p in parts:
                uri=p.get('uri')
                if not uri:continue
                if uri not in z.namelist():missing.append(uri);continue
                if uri not in media:
                    with z.open(uri) as f:
                        header=f.read(32)
                    with z.open(uri) as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
                    media[uri]={'path_in_export':uri,'sha256':digest,'bytes':z.getinfo(uri).file_size,
                                'type':media_kind(uri,header)}
                related.append(media[uri])
            fmt='VID' if any(m['type']=='video' for m in related) else 'CAR' if len(related)>1 else 'IMG' if related else 'TXT'
            text='\n\n'.join(texts)
            key=f"meta:{'reply' if flags=={True} else 'post'}:{timestamp}"
            record={'source_key':key,'threads_id':None,'url':None,'at':iso(r.get('creation_timestamp') or timestamp),'text':text,
                    'status':'published','format':fmt,'media':related,'metrics':None,
                    'source':{'archive_sha256':archive_sha,'file':'threads/threads_and_replies.json'},
                    'parent_post':None,'parent_confidence':None,
                    'media_creation_timestamp':iso(timestamp)}
            (replies if flags=={True} else posts).append(record)
        for r in json.loads(z.read('threads/your_drafts.json')):
            labels={x.get('label'):x for x in r.get('label_values',[]) if x.get('label')}
            text=repair(labels.get('Text',{}).get('value',''))
            scheduled=labels.get('Publish status',{}).get('value')=='Scheduled'
            stamp=labels.get('Scheduled publish time',{}).get('timestamp_value')
            key='meta:scheduled:'+str(stamp) if scheduled and stamp else 'meta:draft:'+hashlib.sha256(text.encode()).hexdigest()[:20]
            record={'source_key':key,'threads_id':None,'url':None,'at':iso(stamp),'text':text,
                    'status':'scheduled' if scheduled else 'draft','format':'TXT','media':[],
                    'metrics':None,'media_completeness':'unknown',
                    'source':{'archive_sha256':archive_sha,'file':'threads/your_drafts.json'}}
            drafts.append(record)
        archived=json.loads(z.read('threads/archived_threads.json'))
    # Timestamp collisions are never silently merged.
    for group in (posts,replies,drafts):
        counts=Counter(r['source_key'] for r in group)
        for r in group:
            if counts[r['source_key']]>1:r['source_key']+=':'+hashlib.sha256(r['text'].encode()).hexdigest()[:20]
        if len({r['source_key'] for r in group})!=len(group):raise ValueError('Duplicate source records')
    db=memory.open_db(db_path)
    # Enrich author replies separately. They never enter the publication table.
    published_urls={r[0] for r in db.execute('SELECT url FROM posts WHERE url IS NOT NULL')}
    reply_times={}
    for reply in replies:
        stamp=int(datetime.fromisoformat(reply['at']).timestamp())
        reply_times.setdefault(stamp,[]).append(reply)
    reply_updates=0
    fresh_documents=[]
    for path in (HERE/'acquisitions').glob('*.json'):
        doc=json.loads(path.read_text('utf-8'))
        if doc.get('source')=='threads_live':fresh_documents.append(doc)
    for doc in sorted(fresh_documents,key=lambda d:d.get('acquired_at','')):
        for incoming in doc.get('records',[]):
            if not incoming.get('at') or not incoming.get('url') or incoming['url'] in published_urls:continue
            stamp=int(datetime.fromisoformat(incoming['at'].replace('Z','+00:00')).timestamp())
            text=memory.fold(incoming.get('text'))
            if not text:continue
            candidates=[r for t in range(stamp-2,stamp+3) for r in reply_times.get(t,[])
                        if memory.fold(r['text']).startswith(text)]
            if len(candidates)==1:
                reply=candidates[0]
                reply.update(url=incoming['url'],match_confidence=.97,
                             match_basis='new live timestamp + text matched to export is_reply=true')
                if incoming.get('metrics') is not None:
                    reply.setdefault('metrics_history',[]).append({'observed_at':incoming.get('metrics_at',doc['acquired_at']),
                                                                 'values':incoming['metrics']})
                reply_updates+=1
    # Reconcile the independently read live sample by exact timestamp+normalized text,
    # never by an arbitrary old publication ID or legacy source.
    for r in posts:
        same=db.execute('SELECT * FROM posts WHERE datetime(at)=datetime(?)',(r['at'],)).fetchall()
        for old in same:
            if memory.fold(old['text'])==memory.fold(r['text']):r['source_key']=old['source_key'];break
    doc={'source':'meta_export','acquired_at':acquired_at,'complete':False,
         'limitations':['Full account coverage unproven; URLs, numeric post IDs and metrics missing in export',
                         'Reply-parent relationships unavailable; do not infer continuation from proximity'],
         'records':sorted(posts+[r for r in drafts if r['status']=='scheduled'],key=lambda r:(r['at'] or '',r['source_key']))}
    memory.ingest(db,doc)
    # Container-type repair is independently verified against unchanged source
    # bytes; it must not be blocked by a newer metrics-only live observation.
    for existing in db.execute('SELECT * FROM posts').fetchall():
        attachments=json.loads(existing['media']);changed=False
        for item in attachments:
            verified=media.get(item.get('path_in_export'))
            if verified and verified['sha256']==item.get('sha256') and item.get('type')!=verified['type']:
                item['type']=verified['type'];changed=True
        if changed:
            with db:db.execute('UPDATE posts SET media=?,format=? WHERE number=?',
                (json.dumps(attachments),'VID' if any(m.get('type')=='video' for m in attachments) else existing['format'],existing['number']))
    with db:db.execute("INSERT OR REPLACE INTO state VALUES('official_archive_sha',?)",(archive_sha,))
    active_dict=dictionary()
    with db:
        for item in active_dict:
            old=db.execute('SELECT label FROM dictionary WHERE category=? AND code=?',(item['category'],item['code'])).fetchone()
            if old and old['label']!=item['label']:raise ValueError('Conflicting HEX code')
            db.execute('INSERT OR IGNORE INTO dictionary VALUES(?,?,?,?)',(item['category'],item['code'],item['label'],'[]'))
        for eid,label,patterns in EPISODES:db.execute('INSERT OR IGNORE INTO episodes VALUES(?,?,?)',(eid,label,json.dumps(patterns)))
    topics={}
    import curation
    curation.register(db)
    visual_path=HERE/'visual_annotations.json'
    visual=json.loads(visual_path.read_text('utf-8')) if visual_path.exists() else {}
    same_text=Counter(memory.fold(r['text']) for r in db.execute('SELECT text FROM posts') if memory.fold(r['text']))
    for r in db.execute('SELECT * FROM posts').fetchall():
        note=visual.get(r['source_key'])
        a=classify((r['text'] or '')+' '+(note['description'] if note else ''),r['format'])
        previous=json.loads(r['annotations'])
        for field in ('insights_url','threads_shortcode','weak_result','manual_override','scheduled_ui','date_precision','media_completeness','live_context','poll','poll_observed_at','thread_evidence'):
            if field in previous:a[field]=previous[field]
        if r['url'] and '/@mirpottera/post/' in r['url']:
            a['threads_shortcode']=r['url'].split('/post/')[-1].split('?')[0]
        a['content_fingerprint']=memory.content_fingerprint(r)
        if note:a['visual_annotation']=note
        if a.get('live_context'):a['summary']=a['live_context']['description'][:230]
        videos=[m['sha256'] for m in json.loads(r['media']) if m.get('type')=='video']
        a['video_ids']=videos
        a['video_id']=videos[0] if videos else None
        a['content_unknown']=not bool((r['text'] or '').strip()) and not note
        if not a['episode']:
            literal=memory.fold(r['text'])
            a['episode']=('literal-'+hashlib.sha256(literal.encode()).hexdigest()[:16]
                          if literal and same_text[literal]>1 else
                          'unreviewed-'+hashlib.sha256(r['source_key'].encode()).hexdigest()[:16])
            with db:db.execute('INSERT OR IGNORE INTO episodes VALUES(?,?,?)',(a['episode'],a['summary'],'[]'))
        a=curation.apply(r,a)
        memory.annotate(db,r['number'],a)
        topics.setdefault(a['episode'],{'id':a['episode'],'label':a['summary'],'posts':[],
                                       'review_required':a.get('classification_review_required',True)})['posts'].append(r['number'])
    result_posts=[]
    for r in db.execute('SELECT * FROM posts ORDER BY number'):
        out=memory.card(db,r,True); out['source_key']=r['source_key'];out['annotations']=json.loads(r['annotations'])
        result_posts.append(out)
    write_rows(output/'posts.jsonl',[r for r in result_posts if r['status']=='published'])
    write_rows(output/'scheduled.jsonl',[r for r in result_posts if r['status']=='scheduled'])
    write_rows(output/'replies.jsonl',replies)
    for draft in drafts:
        current=db.execute('SELECT number,status FROM posts WHERE source_key=?',(draft['source_key'],)).fetchone()
        if current:draft.update(current_status=current['status'],publication_number=current['number'])
    write_rows(output/'drafts.jsonl',drafts)
    write_rows(output/'media.jsonl',sorted(media.values(),key=lambda m:m['path_in_export']))
    write_rows(output/'metrics.jsonl',[dict(r) for r in db.execute('SELECT * FROM metrics')])
    for table in ('revisions','repeats','post_sources','match_audit'):
        write_rows(output/(table+'.jsonl'),[dict(r) for r in db.execute('SELECT * FROM '+table)])
    write_rows(output/'topics.jsonl',list(topics.values()))
    write_rows(output/'hex_index.jsonl',[memory.card(db,r) for r in db.execute('SELECT * FROM posts ORDER BY number')])
    used={(k,c) for r in db.execute('SELECT annotations FROM posts') for k,v in json.loads(r[0])['codes'].items() for c in v}
    (output/'dictionary.json').write_text(json.dumps([x for x in active_dict if (x['category'],x['code']) in used],ensure_ascii=False,indent=2),encoding='utf-8')
    report={'source_sha256':archive_sha,'source_filename':Path(zip_path).name,'source_bytes':Path(zip_path).stat().st_size,'posts':len(posts),'replies':len(replies),
            'draft_records':len(drafts),'scheduled':sum(r['status']=='scheduled' for r in drafts),'media':len(media),'missing_media':missing,
            'db_posts_including_scheduled':len(result_posts),'classified':len(result_posts),'topics':len(topics),
            'current_published':sum(r['status']=='published' for r in result_posts),
            'current_scheduled':sum(r['status']=='scheduled' for r in result_posts),
            'recognized_episode_records':sum(r['annotations'].get('episode_review',{}).get('status')=='event_reviewed' and r['annotations']['episode_review'].get('kind')=='episode' for r in result_posts),
            'empty_text_records':sum(not bool(r['text']) for r in result_posts),
            'format_only_records':sum(set(r['annotations']['codes'])=={'format'} for r in result_posts),
            'original_urls':sum(bool(r['url']) for r in result_posts),
            'insights_urls':sum(bool(r['annotations'].get('insights_url')) for r in result_posts),
            'known_views':sum(r['metrics'] is not None and r['metrics'].get('views') is not None for r in result_posts),
            'replies_with_recovered_urls':sum(bool(r['url']) for r in replies),
            'history_complete':False,'reply_parents_known':0,'unresolved_archived_records':len(next(iter(archived.values()))),
            'range_utc':[min(r['at'] for r in posts),max(r['at'] for r in posts)],'limitations':doc['limitations'],
            'episode_review':curation.summary(db)}
    (output/'import-report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (output/'retests.json').write_text(json.dumps(memory.retest_queue(db),ensure_ascii=False,indent=2),encoding='utf-8')
    # One portable schema for both live sync and repeat Meta imports.
    if Path(output).resolve()==(HERE/'data').resolve():
        from sync import export_state
        export_state(db)
        report=json.loads((output/'import-report.json').read_text('utf-8'))
    db.close()
    return report


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('zip');p.add_argument('--output',default=str(HERE/'data'))
    p.add_argument('--db',default=str(HERE/'memory.sqlite'));a=p.parse_args()
    print(json.dumps(run(a.zip,a.output,a.db),ensure_ascii=False))
