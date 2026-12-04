"""Versioned editorial decisions; no automatic merging by character or cosine."""
import json,re,hashlib
from functools import lru_cache
from pathlib import Path

PATH=Path(__file__).with_name('episode_review.json')

@lru_cache(maxsize=2)
def _read(path,mtime):
    data=json.loads(Path(path).read_text('utf-8'))
    return data,{g['id']:g for g in data['groups']},{a['source_key']:a for a in data['assignments']}

def review():
    return _read(str(PATH),PATH.stat().st_mtime_ns) if PATH.exists() else ({},{},{})

def canonical_episode(eid):
    redirects=review()[0].get('redirects',{});seen=set()
    while eid in redirects and eid not in seen:
        seen.add(eid);eid=redirects[eid]
    return eid

def resolve_idea(idea):
    out=dict(idea)
    if out.get('episode'):out['episode']=canonical_episode(out['episode'])
    out['episodes']=[canonical_episode(e) for e in out.get('episodes',[])]
    return out

def query_episodes(text):
    # A hypothetical new scene sharing props/characters is not the canonical scene.
    if re.search(r'литературн\w* эксперимент|альтернативн\w* сцен|воображаем\w*|не канон|что,? если',text,re.I):return []
    normalized=text.lower().replace('ё','е').replace('снейп','снегг').replace('полумн','лун')
    result=[]
    for g in review()[1].values():
        if g['review_status'] not in ('event_reviewed','media_reviewed'):continue
        if any(re.search(p,normalized) for p in g.get('negative_patterns',[])):continue
        # Each alternative requires a complete event signature. An unnamed actor
        # can be resolved through role + action + distinctive context, never a
        # character code or embedding score alone.
        variants=g.get('pattern_sets') or ([g['patterns']] if g['patterns'] else [])
        if any(all(re.search(p.replace('ё','е'),normalized) for p in parts) for parts in variants):
            result.append(g['id'])
    return result

def apply(row,annotation):
    import memory
    _,groups,assignments=review();decision=assignments.get(row['source_key'])
    if not decision:return annotation
    unchanged_content=(decision.get('text_sha256')==hashlib.sha256((row['text'] or '').encode()).hexdigest() and
                       (decision.get('media_sha256')==hashlib.sha256(row['media'].encode()).hexdigest() or
                        decision.get('media_content_sha256')==hashlib.sha256(json.dumps([m.get('sha256') for m in json.loads(row['media'])]).encode()).hexdigest()))
    if decision['content_fingerprint']!=memory.content_fingerprint(row) and not unchanged_content:
        annotation['episode_review']={'status':'stale_content','previous_group':decision['primary']}
        annotation['classification_review_required']=True
        return annotation
    group=groups[decision['primary']]
    annotation.update(episode=group['id'],episodes=list(dict.fromkeys([group['id']]+decision['secondary'])),
        narrow_themes=[] if group['review_status'] in ('caption_only','insufficient_content','video_sampled','UNKNOWN','media_boundary_reviewed') else [group['id']],classification_method='editorial-boundaries-v1',
        classification_review_required=group['review_status'] in ('insufficient_content','caption_only','video_sampled','UNKNOWN','media_boundary_reviewed'),
        episode_review={'status':group['review_status'],'kind':group['kind'],'label':group['label'],
                        'fingerprint':decision['content_fingerprint'],'scope':decision['scope'],
                        **({'resolution':group['resolution'],'reason':group.get('resolution_reason')} if group.get('resolution') else {})})
    return annotation

def register(db):
    with db:
        for g in review()[1].values():
            db.execute('INSERT OR REPLACE INTO episodes VALUES(?,?,?)',(g['id'],g['label'],json.dumps(g['patterns'])))
        for a in review()[2].values():
            for eid in a['secondary']:
                db.execute('INSERT OR IGNORE INTO episodes VALUES(?,?,?)',(eid,eid,'[]'))

def apply_all(db):
    import memory
    register(db)
    for row in db.execute('SELECT * FROM posts').fetchall():
        memory.annotate(db,row['number'],apply(row,json.loads(row['annotations'])))

def summary(db):
    from collections import Counter
    values=[json.loads(r[0]).get('episode_review',{}).get('status','unreviewed') for r in db.execute('SELECT annotations FROM posts')]
    return {'reviewed_assignments':sum(v!='unreviewed' for v in values),'status_counts':dict(Counter(values)),
            'groups':len(review()[1]),'multi_record_groups':sum(len(g['numbers'])>1 for g in review()[1].values()),
            'different_event_controls':len(review()[0].get('different_events',[]))}

if __name__=='__main__':
    import memory,sync
    with memory.open_db(memory.HERE/'memory.sqlite') as db:
        apply_all(db);sync.export_state(db);print(json.dumps(summary(db)))
