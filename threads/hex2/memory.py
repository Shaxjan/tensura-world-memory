"""HEX 2.0: local, transactional editorial memory. Python 3.11+, no paid API.

Only newly retrieved records may enter this database. Source adapters must supply
explicit acquisition metadata; missing values never mean zero or deletion.
"""
import argparse
import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

HERE = Path(__file__).resolve().parent
POLICY = {'episode': 90, 'primary_character': 7, 'narrow_theme': 14,
          'video': 180, 'structure': 3, 'two_weak': 180}


def now():
    return datetime.now(timezone.utc).isoformat()


def fold(text):
    return ' '.join(re.findall(r'\w+', (text or '').lower().replace('ё', 'е').replace('снейп', 'снегг')))


def tokens(text):
    stop = set('и в на по с к о за не а но или что это как из от для он она его ее'.split())
    return {w[:max(4, len(w)-2)] for w in fold(text).split() if len(w) > 2 and w not in stop}


def content_fingerprint(row):
    return hashlib.sha256(json.dumps([row['text'],row['format'],json.loads(row['media'])],sort_keys=True).encode()).hexdigest()


def open_db(path):
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    db.executescript('''
      PRAGMA foreign_keys=ON;
      CREATE TABLE IF NOT EXISTS posts(
        number INTEGER PRIMARY KEY AUTOINCREMENT, source_key TEXT UNIQUE NOT NULL,
        threads_id TEXT UNIQUE, url TEXT, text TEXT, at TEXT, status TEXT NOT NULL,
        format TEXT, annotations TEXT NOT NULL DEFAULT '{}', media TEXT NOT NULL DEFAULT '[]');
      CREATE TABLE IF NOT EXISTS revisions(
        number INTEGER REFERENCES posts(number), acquired_at TEXT, text TEXT,
        UNIQUE(number, acquired_at, text));
      CREATE TABLE IF NOT EXISTS metrics(
        number INTEGER REFERENCES posts(number), observed_at TEXT, payload TEXT,
        UNIQUE(number, observed_at, payload));
      CREATE TABLE IF NOT EXISTS acquisitions(
        id INTEGER PRIMARY KEY, source TEXT, acquired_at TEXT, digest TEXT UNIQUE,
        report TEXT);
      CREATE TABLE IF NOT EXISTS dictionary(
        category TEXT, code TEXT, label TEXT, aliases TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY(category, code), UNIQUE(category, label));
      CREATE TABLE IF NOT EXISTS episodes(
        id TEXT PRIMARY KEY, label TEXT NOT NULL, aliases TEXT NOT NULL DEFAULT '[]');
      CREATE TABLE IF NOT EXISTS repeats(
        number INTEGER PRIMARY KEY REFERENCES posts(number),
        original INTEGER NOT NULL REFERENCES posts(number), attempt INTEGER NOT NULL,
        reason TEXT NOT NULL, changes TEXT NOT NULL, weak INTEGER,
        UNIQUE(original, attempt), CHECK(number != original), CHECK(attempt > 0));
      CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY, value TEXT);
      CREATE TABLE IF NOT EXISTS post_sources(number INTEGER PRIMARY KEY REFERENCES posts(number), acquired_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS match_audit(acquired_at TEXT, report TEXT, UNIQUE(acquired_at,report));
    ''')
    return db


def ingest(db, document):
    required = ('source', 'acquired_at', 'records')
    if any(k not in document for k in required) or document['source'] not in ('threads_live', 'meta_export','editorial_confirmation'):
        raise ValueError('Only new Threads/Meta acquisitions are accepted')
    if document['source']=='editorial_confirmation' and document.get('confirmed_by_user') is not True:
        raise ValueError('Editorial registration requires explicit user confirmation')
    acquired=datetime.fromisoformat(document['acquired_at'].replace('Z', '+00:00'))
    if acquired.tzinfo is None:raise ValueError('Acquisition must include timezone')
    rows = document['records']
    if not isinstance(rows, list) or not rows:
        raise ValueError('Empty acquisition; existing archive is preserved')
    keys = [r.get('source_key') for r in rows]
    if not all(keys) or len(keys) != len(set(keys)):
        raise ValueError('Missing or duplicate source_key')
    digest = hashlib.sha256(json.dumps(document, sort_keys=True).encode()).hexdigest()
    if db.execute('SELECT 1 FROM acquisitions WHERE digest=?', (digest,)).fetchone():
        return {'unchanged': True, 'records': len(rows)}
    report = {'records': len(rows), 'complete': document.get('complete') is True,
              'limitations': document.get('limitations', []), 'source': document['source']}
    with db:
        for r in rows:
            if r.get('status') not in ('published', 'scheduled', 'planned', 'cancelled'):
                raise ValueError('Explicit status is required')
            if r.get('at'):
                dt = datetime.fromisoformat(r['at'].replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    raise ValueError('Publication date must include timezone')
            old = db.execute('SELECT * FROM posts WHERE source_key=? OR threads_id=?',
                             (r['source_key'], r.get('threads_id'))).fetchone()
            if old:
                last=db.execute('SELECT acquired_at FROM post_sources WHERE number=?',(old['number'],)).fetchone()
                stale=bool(last and acquired<datetime.fromisoformat(last['acquired_at'].replace('Z','+00:00')))
                if stale:
                    # Preserve newer content, status and media; still accept dated metric history below.
                    r=dict(r, text=None, at=None, format=None, media=None,
                           threads_id=None if old['threads_id'] else r.get('threads_id'),
                           url=None if old['url'] else r.get('url'),status=old['status'])
                # Do not silently downgrade confirmed publication to a draft.
                status = r['status'] if old['status'] != 'published' else 'published'
                if r.get('text') and r['text'] != old['text'] and old['text']:
                    db.execute('INSERT OR IGNORE INTO revisions VALUES(?,?,?)',
                               (old['number'], document['acquired_at'], old['text']))
                values = [r.get(k) if r.get(k) not in (None, '', []) else old[k]
                          for k in ('threads_id', 'url', 'text', 'at', 'format')]
                db.execute('UPDATE posts SET threads_id=?,url=?,text=?,at=?,format=?,status=? WHERE number=?',
                           (*values, status, old['number']))
                number = old['number']
                if r.get('media'):
                    db.execute('UPDATE posts SET media=? WHERE number=?', (json.dumps(r['media']), number))
            else:
                stale=False
                number = db.execute('INSERT INTO posts(source_key,threads_id,url,text,at,status,format,media) VALUES(?,?,?,?,?,?,?,?)',
                    (r['source_key'], r.get('threads_id'), r.get('url'), r.get('text'), r.get('at'),
                     r['status'], r.get('format'), json.dumps(r.get('media', [])))).lastrowid
            if not stale:
                db.execute('INSERT OR REPLACE INTO post_sources VALUES(?,?)',(number,document['acquired_at']))
            if r.get('metrics') is not None:
                if not r.get('metrics_at'):
                    raise ValueError('Metrics require their own observation timestamp')
                if datetime.fromisoformat(r['metrics_at'].replace('Z', '+00:00')).tzinfo is None:
                    raise ValueError('Metrics timestamp must include timezone')
                for v in r['metrics'].values():
                    if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
                        raise ValueError('Invalid metric')
                db.execute('INSERT OR IGNORE INTO metrics VALUES(?,?,?)',
                           (number, r['metrics_at'], json.dumps(r['metrics'], sort_keys=True)))
        db.execute('INSERT INTO acquisitions(source,acquired_at,digest,report) VALUES(?,?,?,?)',
                   (document['source'], document['acquired_at'], digest, json.dumps(report)))
        # A partial response must not erase a previous coverage statement.
        if document.get('complete') is True:
            db.execute("INSERT OR REPLACE INTO state VALUES('coverage',?)", (json.dumps(report),))
    return report


def annotate(db, number, annotation):
    for category, codes in annotation.get('codes', {}).items():
        for code in codes:
            if not db.execute('SELECT 1 FROM dictionary WHERE category=? AND code=?', (category, code)).fetchone():
                raise ValueError(f'Unknown HEX code: {category}/{code}')
    if annotation.get('episode') and not db.execute('SELECT 1 FROM episodes WHERE id=?', (annotation['episode'],)).fetchone():
        raise ValueError('Unknown episode')
    with db:
        if not db.execute('UPDATE posts SET annotations=? WHERE number=?',
                          (json.dumps(annotation, ensure_ascii=False), number)).rowcount:
            raise ValueError('Unknown publication number')


def latest_metrics(db, number):
    values={};times={};latest=None
    for r in db.execute('SELECT observed_at,payload FROM metrics WHERE number=? ORDER BY datetime(observed_at) DESC,rowid DESC',(number,)):
        if latest is None:latest=r['observed_at']
        for key,value in json.loads(r['payload']).items():
            if key not in values or values[key] is None:
                values[key]=value
                if value is not None:times[key]=r['observed_at']
    return (values if latest else None),times,latest


def card(db, row, full=False):
    a = json.loads(row['annotations'])
    values,metric_times,latest=latest_metrics(db,row['number'])
    blocks = ['-'.join(v) for v in a.get('codes', {}).values() if v]
    out = {'number': row['number'], 'hex': ' | '.join(blocks) + f" — {row['number']:05d}",
           'episode': a.get('episode'), 'date': row['at'], 'status': row['status'], 'url': row['url'] or a.get('insights_url'),
           'url_kind':'original' if row['url'] else 'insights' if a.get('insights_url') else None,
           'summary': a.get('summary')[:180] if a.get('summary') else None,
           'metrics':{k:v for k,v in values.items() if k in ('views','likes','follows')} if values else None,
           'metrics_at':latest,'views_observed_at':metric_times.get('views')}
    if a.get('episode_review'):
        out['episode_review_status']=a['episode_review']['status']
        if full:out['episode_review']=a['episode_review']
    repeat=db.execute('SELECT * FROM repeats WHERE number=?',(row['number'],)).fetchone()
    if repeat:out['repeat']=dict(repeat)
    if full:
        out['url']=row['url']
        out['insights_url']=a.get('insights_url')
        out['threads_shortcode']=a.get('threads_shortcode')
        out['date_precision']=a.get('date_precision','second' if row['at'] else None)
        out['scheduled_ui']=a.get('scheduled_ui')
        out['media_completeness']=a.get('media_completeness')
        out['poll']=a.get('poll');out['poll_observed_at']=a.get('poll_observed_at')
        out['live_context']=a.get('live_context');out['thread_evidence']=a.get('thread_evidence')
        out['metrics']=values
        out['metric_observed_at']=metric_times
        out['repeat']=dict(repeat) if repeat else {'original':row['number'],'attempt':0,'hex_r':'R0'}
        out.update(text=row['text'], media=json.loads(row['media']), threads_id=row['threads_id'],
                   metrics_history=[dict(x) for x in db.execute('SELECT * FROM metrics WHERE number=?', (row['number'],))])
    return out


def search(db, idea, limit=10):
    from catalog import classify
    inferred = classify(idea.get('text',''), 'TXT')
    idea = dict(inferred, **idea)
    from curation import resolve_idea
    idea=resolve_idea(idea)
    limit = min(10, max(1, int(limit)))
    text = idea.get('text', '')
    q = tokens(text)
    from semantic import rank
    semantic_scores,semantic_status=rank(db,text)
    ranked = []
    for r in db.execute("SELECT * FROM posts WHERE status != 'cancelled'"):
        a = json.loads(r['annotations'])
        same_episode = bool(set(idea.get('episodes', []) + ([idea['episode']] if idea.get('episode') else [])) &
                            set(a.get('episodes', []) + ([a['episode']] if a.get('episode') else [])))
        if a.get('episode_review',{}).get('status') in ('caption_only','insufficient_content','stale_content','video_sampled','UNKNOWN','media_boundary_reviewed'):
            same_episode=False
        rt = tokens((r['text'] or '') + ' ' + (a.get('summary') or ''))
        overlap = len(q & rt) / max(1, len(q | rt))
        matches = sum(len(set(v) & set(a.get('codes', {}).get(k, [])))
                      for k, v in idea.get('codes', {}).items() if k != 'format')
        exact = bool(fold(text) and fold(text) == fold(r['text']))
        semantic_score=semantic_scores.get(r['number'],0)
        score = 1000 * same_episode + 500 * exact + 20 * matches + 100 * overlap + 150*max(0,semantic_score)
        if same_episode or exact or matches or overlap >= 0.12 or semantic_score>=.6:
            ranked.append((score, r, same_episode, exact, overlap,semantic_score))
    ranked.sort(key=lambda x: (-x[0], x[1]['number']))
    coverage = db.execute("SELECT value FROM state WHERE key='coverage'").fetchone()
    result_matches=[dict(card(db,r),kind='publication',score=round(s,2),same_episode=e,exact=x,
                        lexical_similarity=round(o,3),semantic_similarity=round(v,3)) for s,r,e,x,o,v in ranked[:limit]]
    from semantic import reply_rows
    replies=reply_rows(db)
    for r in replies:
        rt=tokens(r['text']);overlap=len(q & rt)/max(1,len(q | rt))
        score=semantic_scores.get(r['number'],0)
        exact=bool(fold(text) and fold(text)==fold(r['text']))
        if exact or score>=.6 or overlap>=.18:
            result_matches.append({'kind':'reply_evidence','number':None,'reply_key':r['source_key'],
                'parent_number':r.get('parent_post'),'episode':None,'summary':r['text'][:180],
                'date':r['at'],'url':r.get('url'),'same_episode':False,'exact':exact,
                'semantic_similarity':round(score,3),'lexical_similarity':round(overlap,3),
                'score':round(400*exact+120*max(0,score)+50*overlap,2),
                'warning':'Author reply, not an independent publication; parent not verified.'})
    result_matches.sort(key=lambda r:-r['score'])
    return {'coverage_known': bool(coverage), 'searched': db.execute("SELECT count(*) FROM posts WHERE status!='cancelled'").fetchone()[0],
            'searched_replies':len(replies),'matches':result_matches[:limit],
            'semantic_status':semantic_status,
            'warning': 'Candidate similarity is not proof of duplicate content; unknown coverage prevents a uniqueness guarantee.'}


def check(db, idea, at=None, policy=None):
    from catalog import classify
    idea = dict(classify(idea.get('text',''),'TXT'), **idea)
    from curation import resolve_idea
    idea=resolve_idea(idea)
    at = datetime.fromisoformat((at or now()).replace('Z', '+00:00'))
    policy = policy or POLICY
    found = search(db, idea)
    risks = []
    for r in db.execute("SELECT * FROM posts WHERE status IN ('published','scheduled','planned')"):
        a = json.loads(r['annotations'])
        age = abs((at - datetime.fromisoformat(r['at'].replace('Z', '+00:00'))).total_seconds()) / 86400 if r['at'] else None
        same_episode = bool(set(idea.get('episodes',[])+([idea['episode']] if idea.get('episode') else [])) &
                            set(a.get('episodes',[])+([a['episode']] if a.get('episode') else [])))
        uncertain_caption=a.get('episode_review',{}).get('status') in ('caption_only','insufficient_content','stale_content','video_sampled','UNKNOWN','media_boundary_reviewed')
        if uncertain_caption:
            same_episode=False
        query_videos=set(idea.get('video_ids',[])+([idea['video_id']] if idea.get('video_id') else []))
        record_videos=set(a.get('video_ids',[])+([a['video_id']] if a.get('video_id') else []))
        video = bool(query_videos & record_videos)
        fields = [('primary_character', 'primary_characters'), ('narrow_theme', 'narrow_themes')]
        for key, field in fields:
            if set(idea.get(field, [])) & set(a.get(field, [])) and age is not None and age < policy[key]:
                risks.append(('REC', r['number'], key))
        if idea.get('structure') and idea['structure'] == a.get('structure') and age is not None and age < policy['structure']:
            risks.append(('REC', r['number'], 'structure'))
        if video and age is not None and age < policy['video']:
            risks.append(('REC', r['number'], 'identical video'))
        if same_episode or not uncertain_caption and fold(idea.get('text')) and fold(idea['text']) == fold(r['text']):
            risks.append(('REC' if age is not None and age < policy['episode'] else 'DUP', r['number'], 'episode or identical text'))
    retest = idea.get('retest_of')
    if retest:
        eligible = {x['number'] for x in retest_queue(db, at.isoformat(), policy)}
        if retest in eligible:
            remaining = [r for r in risks if not (r[1] == retest and r[2] == 'episode or identical text')]
            if not remaining:
                return dict(found, result='RET', reasons=risks,
                            explanation='Eligible retest; identical-video and other recency rules still apply. Register a separate publication number.')
    status = 'REC' if any(r[0] == 'REC' for r in risks) else 'DUP' if risks else 'SIM' if found['matches'] else 'UNK'
    # NEW is reserved for explicit semantic review over a verified complete index.
    if not risks and found['coverage_known'] and idea.get('semantic_review_complete') is True:
        status = 'SIM' if found['matches'] else 'NEW'
    return dict(found, result=status, reasons=risks,
                plot_repeat=any(r[2]=='episode or identical text' for r in risks),
                cadence_only=bool(risks) and not any(r[2]=='episode or identical text' for r in risks),
                explanation='Check includes all available planned and published rows; missing coverage or semantic review prevents a uniqueness guarantee.')


def register_repeat(db, number, original, reason, changes):
    if not reason or not isinstance(changes, list):
        raise ValueError('Reason and explicit list of changes required (empty list = unchanged experiment)')
    if db.execute('SELECT 1 FROM repeats WHERE number=?', (original,)).fetchone():
        raise ValueError('original must point to R0')
    with db:
        attempt = db.execute('SELECT coalesce(max(attempt),0)+1 FROM repeats WHERE original=?', (original,)).fetchone()[0]
        db.execute('INSERT INTO repeats VALUES(?,?,?,?,?,NULL)',
                   (number, original, attempt, reason, json.dumps(changes, ensure_ascii=False)))
    return {'original': original, 'attempt': attempt, 'number': number, 'hex_r': f'R{attempt}'}


def retest_queue(db, at=None, policy=None):
    policy = policy or POLICY
    at = datetime.fromisoformat((at or now()).replace('Z', '+00:00'))
    candidates = []
    cohorts = {}
    for r in db.execute("SELECT * FROM posts WHERE status='published' AND at IS NOT NULL"):
        m = db.execute('SELECT * FROM metrics WHERE number=? ORDER BY observed_at DESC LIMIT 1', (r['number'],)).fetchone()
        if not m:
            continue
        values,metric_times,_ = latest_metrics(db,r['number'])
        views = values.get('views')
        published = datetime.fromisoformat(r['at'].replace('Z', '+00:00'))
        measured = datetime.fromisoformat(metric_times.get('views',m['observed_at']).replace('Z', '+00:00'))
        exposure = (measured - published).total_seconds() / 86400
        if views is None or exposure < 3:
            continue
        age = (at - published).total_seconds() / 86400
        bucket = 3 if exposure < 7 else 7 if exposure < 30 else 30 if exposure < 90 else 90
        cohort = (r['format'], bucket)
        cohorts.setdefault(cohort, []).append(views)
        candidates.append((r, views, values, age, cohort))
    out = []
    for r, views, values, age, cohort in candidates:
        threshold = 30 if views < 500 else 60 if views < 2000 else 90 if views < 10000 else 180
        repeat = db.execute('SELECT original FROM repeats WHERE number=?', (r['number'],)).fetchone()
        original = repeat['original'] if repeat else r['number']
        weak = db.execute('SELECT count(*) FROM repeats WHERE original=? AND weak=1', (original,)).fetchone()[0]
        original_row=db.execute('SELECT at,annotations FROM posts WHERE number=?',(original,)).fetchone()
        if original_row and json.loads(original_row['annotations']).get('weak_result') is True:
            weak+=1
        if weak >= 2:
            latest = db.execute('SELECT max(p.at) FROM posts p JOIN repeats r ON r.number=p.number WHERE r.original=? AND r.weak=1', (original,)).fetchone()[0]
            if latest and (at - datetime.fromisoformat(latest.replace('Z', '+00:00'))).days < policy['two_weak']:
                continue
        comparable = cohorts[cohort]
        baseline = median(comparable) if len(comparable) >= 5 else None
        # A low absolute reach is only a provisional candidate without a cohort.
        if age >= threshold and (baseline is None or views < baseline):
            out.append(dict(card(db, r), wait_days=threshold, age_days=int(age),
                            comparable_median=baseline, cohort_size=len(comparable),
                            follows=values.get('follows'),
                            review_required=True, reason='Provisional thresholds; review engagement and follows before selecting.'))
    return out


def serve(db_path, port, source_zip=None):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            if self.path!='/intake':self.send_error(404);return
            allowed={f'http://127.0.0.1:{port}',f'http://localhost:{port}'}
            if self.headers.get('Host') not in {f'127.0.0.1:{port}',f'localhost:{port}'}:self.send_error(403);return
            if self.headers.get('Origin') not in allowed|{None}:self.send_error(403);return
            length=int(self.headers.get('Content-Length','0'))
            if length<1 or length>5_000_000:self.send_error(413);return
            try:
                raw=self.rfile.read(length).decode('utf-8')
                payload=parse_qs(raw).get('payload',[''])[0]
                document=json.loads(payload)
                from bridge import intake
                with open_db(db_path) as db:report=intake(db,document)
                digest=hashlib.sha256(payload.encode()).hexdigest()[:20]
                directory=HERE/'acquisitions';directory.mkdir(exist_ok=True)
                (directory/f'threads-live-{digest}.json').write_text(json.dumps(document,ensure_ascii=False,indent=2),encoding='utf-8')
                from semantic import request_build
                request_build(db_path)
                result={'accepted':sum(r.get('accepted') is True for r in report),'review':sum(r.get('accepted') is False for r in report),'matches':report}
                body=json.dumps(result).encode();self.send_response(200)
                self.send_header('Content-Type','application/json');self.end_headers();self.wfile.write(body)
            except (ValueError,KeyError) as e:
                self.send_error(400,str(e))
        def do_GET(self):
            if self.headers.get('Host') not in {f'127.0.0.1:{port}',f'localhost:{port}'}:self.send_error(403);return
            q = urlparse(self.path); args = parse_qs(q.query)
            if q.path=='/':
                from bridge import HOME
                body=HOME.encode('utf-8');self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body);return
            if re.fullmatch('/media/[a-f0-9]{64}',q.path):
                import zipfile,mimetypes
                report=HERE/'data/import-report.json'
                info=json.loads(report.read_text('utf-8')) if report.exists() else {}
                archive=Path(source_zip) if source_zip else Path.home()/'Downloads'/info.get('source_filename','missing-source.zip')
                entry=next((json.loads(line) for line in (HERE/'data/media.jsonl').read_text('utf-8').splitlines()
                            if json.loads(line).get('sha256')==q.path.split('/')[-1]),None)
                if not entry:self.send_error(404);return
                if not archive.is_file():self.send_error(503,'Official source ZIP unavailable');return
                with zipfile.ZipFile(archive) as z:
                    member=entry['path_in_export'];size=z.getinfo(member).file_size
                    self.send_response(200);self.send_header('Content-Type','video/mp4' if entry.get('type')=='video' else mimetypes.guess_type(member)[0] or 'application/octet-stream')
                    self.send_header('Content-Length',str(size));self.end_headers()
                    with z.open(member) as f:
                        while chunk:=f.read(65536):self.wfile.write(chunk)
                return
            if q.path=='/intake':
                body='<!doctype html><meta charset="utf-8"><title>Обновление HEX</title><h1>Обновить редакционную память</h1><p>Только уже полученные данные @mirpottera. Эта форма не публикует и не планирует посты в Threads.</p><form method="post"><label>Данные для ChatGPT<textarea name="payload" rows="18" cols="100"></textarea></label><button type="submit">Обновить архив</button></form>'.encode('utf-8')
                self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.end_headers();self.wfile.write(body);return
            with open_db(db_path) as db:
                if q.path == '/search':
                    result = search(db, {'text': args.get('q', [''])[0], 'episode': args.get('episode', [None])[0]})
                elif q.path == '/check':
                    result = check(db, {'text': args.get('q', [''])[0], 'episode': args.get('episode', [None])[0]})
                elif q.path == '/recent':
                    result = {'published':[card(db,r) for r in db.execute("SELECT * FROM posts WHERE status='published' ORDER BY at DESC LIMIT 5")],
                              'scheduled':[card(db,r) for r in db.execute("SELECT * FROM posts WHERE status IN ('scheduled','planned') ORDER BY at LIMIT 5")]}
                elif q.path == '/retests':
                    result = retest_queue(db)[:10]
                elif q.path == '/diversity':
                    from editorial import diversity
                    result = diversity(db)
                elif q.path == '/ideas':
                    path=HERE/'data/ideas.json'
                    result=[r for r in json.loads(path.read_text('utf-8'))['ideas'] if args.get('all',[''])[0]=='1' or r.get('audit',{}).get('decision') not in ('exclude','rewrite_before_use')][:10] if path.exists() else {'error':'idea bank not built'}
                elif q.path == '/status':
                    from bridge import status
                    result=status(db)
                elif q.path == '/workflow':
                    query=args.get('q',[''])[0]
                    result={'recent':{'published':[card(db,r) for r in db.execute("SELECT * FROM posts WHERE status='published' ORDER BY at DESC LIMIT 5")],
                                      'scheduled':[card(db,r) for r in db.execute("SELECT * FROM posts WHERE status IN ('scheduled','planned') ORDER BY at LIMIT 5")]},
                            'check':check(db,{'text':query}),
                            'next_step':'Read relevant /posts/N, distinguish plot_repeat from cadence_only, then prepare and check the final text. UNKNOWN is not a uniqueness guarantee.'}
                elif q.path == '/dictionary':
                    code=args.get('code',[None])[0];category=args.get('category',[None])[0]
                    result=[dict(r) for r in db.execute('SELECT category,code,label FROM dictionary WHERE (? IS NULL OR code=?) AND (? IS NULL OR category=?) LIMIT 10',(code,code,category,category))]
                elif q.path == '/replies':
                    from semantic import reply_rows
                    key=args.get('key',[''])[0]
                    result=next((r for r in reply_rows(db) if r['source_key']==key),{'error':'not found'})
                    result={k:v for k,v in result.items() if k not in ('number','annotations')}
                    result['kind']='reply'
                elif re.fullmatch('/posts/\d+', q.path):
                    row = db.execute('SELECT * FROM posts WHERE number=?', (int(q.path.split('/')[-1]),)).fetchone()
                    result = card(db, row, full=True) if row else {'error': 'not found'}
                else:
                    self.send_error(404); return
            body = json.dumps(result, ensure_ascii=False).encode()
            self.send_response(200); self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)
        def log_message(self, *_):
            pass
    ThreadingHTTPServer(('127.0.0.1', port), Handler).serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--db', default=str(HERE/'memory.sqlite'))
    sub = parser.add_subparsers(dest='command', required=True)
    imp = sub.add_parser('import'); imp.add_argument('document')
    s = sub.add_parser('search'); s.add_argument('text')
    c = sub.add_parser('check'); c.add_argument('text')
    web = sub.add_parser('serve'); web.add_argument('--port', type=int, default=8765);web.add_argument('--source-zip')
    rep=sub.add_parser('repeat');rep.add_argument('number',type=int);rep.add_argument('original',type=int);rep.add_argument('reason');rep.add_argument('--changes',default='[]')
    args = parser.parse_args()
    if args.command == 'serve':
        serve(args.db, args.port,args.source_zip)
    else:
        with open_db(args.db) as db:
            if args.command=='repeat':
                result=register_repeat(db,args.number,args.original,args.reason,json.loads(args.changes))
                from sync import export_state
                export_state(db)
            elif args.command=='import':
                document=json.loads(Path(args.document).read_text('utf-8'))
                if document.get('source')=='threads_live':
                    from sync import reconcile
                    result=reconcile(db,document,persist=True)
                else:
                    result=ingest(db,document)
                    from sync import refresh_annotations,export_state
                    refresh_annotations(db,[r['source_key'] for r in document['records']])
                    export_state(db)
            else:result=(search if args.command=='search' else check)(db,{'text':args.text})
            print(json.dumps(result, ensure_ascii=False))
