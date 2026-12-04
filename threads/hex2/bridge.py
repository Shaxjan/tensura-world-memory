"""Small same-host browser adapter; never calls or writes to Threads."""
import hashlib
import json
from datetime import datetime
import memory


def intake(db, document):
    from sync import reconcile, refresh_annotations, export_state
    if document.get('capture_kind') != 'editorial_plan':
        if document.get('account') != 'mirpottera':
            raise ValueError('Expected account mirpottera')
        if document.get('capture_kind') == 'scheduled_ui':
            from scheduled import normalize
            normalize(document)  # validate account, author and source page before accepting URL-less drafts
        else:
            from urllib.parse import urlparse
            for r in document.get('records', []):
                u=urlparse(r.get('url') or r.get('observed_insights_url',''))
                if u.hostname not in ('www.threads.com','threads.com') or not (
                    u.path.startswith('/@mirpottera/post/') or u.path.startswith('/insights/post/')):
                    raise ValueError('Only observed mirpottera post URLs accepted')
        return reconcile(db, document, persist=True, rebuild_semantic=False)
    if document.get('source') != 'editorial_confirmation' or document.get('confirmed_by_user') is not True:
        raise ValueError('Register only after confirmed planning; this action does not schedule in Threads')
    if document.get('account') != 'mirpottera':raise ValueError('Expected account mirpottera')
    mapped=[]
    for r in document.get('records', []):
        if r.get('status') not in ('planned','scheduled'):raise ValueError('Use observed Threads snapshots for publication updates')
        if not (r.get('text') or '').strip() or not r.get('at'):raise ValueError('Full text and timezone-aware slot required')
        dt=datetime.fromisoformat(r['at'].replace('Z','+00:00'))
        if dt.tzinfo is None:raise ValueError('Slot requires timezone')
        old=None
        if r.get('number') is not None:
            old=db.execute('SELECT * FROM posts WHERE number=?',(r['number'],)).fetchone()
            if old is None or old['status'] not in ('planned','scheduled'):raise ValueError('Number must refer to an existing planned record')
        key=old['source_key'] if old else 'editorial:'+hashlib.sha256((memory.fold(r['text'])+'|'+dt.isoformat()).encode()).hexdigest()
        # An existing scheduled item may originate in the Meta export.
        if old is None:
            matches=[p for p in db.execute("SELECT * FROM posts WHERE status IN ('planned','scheduled') AND at IS NOT NULL")
                     if memory.fold(p['text'])==memory.fold(r['text']) and
                     datetime.fromisoformat(p['at'].replace('Z','+00:00')).replace(second=0,microsecond=0)==dt.replace(second=0,microsecond=0)]
            if len(matches)>1:raise ValueError('Ambiguous planned record; supply its number')
            if matches:old=matches[0];key=old['source_key']
        mapped.append(dict(r,source_key=key,at=old['at'] if old and datetime.fromisoformat(old['at'].replace('Z','+00:00')).replace(second=0,microsecond=0)==dt.replace(second=0,microsecond=0) else r['at']))
    memory.ingest(db,dict(document,records=mapped))
    refresh_annotations(db,[r['source_key'] for r in mapped]);export_state(db)
    return [{'accepted':True,'number':db.execute('SELECT number FROM posts WHERE source_key=?',(r['source_key'],)).fetchone()[0],
             'basis':'confirmed editorial plan; no Threads write'} for r in mapped]


def status(db):
    from semantic import signature,index_rows,load_index,HERE
    path=HERE/'data/semantic.npz'
    state='not_built'
    if path.exists():
        try:state='current_index' if load_index(str(path),path.stat().st_mtime_ns)['signature'].item()==signature(index_rows(db)) else 'stale'
        except ImportError:state='optional_dependencies_missing'
        except Exception as e:state='unavailable:'+type(e).__name__
    report=HERE/'data/import-report.json'
    info=json.loads(report.read_text('utf-8')) if report.exists() else {}
    counts={r[0]:r[1] for r in db.execute('SELECT status,count(*) FROM posts GROUP BY status')}
    source=db.execute("SELECT value FROM state WHERE key='official_archive_sha'").fetchone()
    return dict(info,source_sha256=source[0] if source else None,live_database=True,current_published=counts.get('published',0),current_scheduled=counts.get('scheduled',0),
                current_planned=counts.get('planned',0),db_posts_including_scheduled=sum(counts.values()),
                semantic_index=state,index_build=__import__('semantic').build_state(),model_inference='verified by /search semantic_status, not by index presence',
                metric_observations=db.execute('SELECT count(*) FROM metrics').fetchone()[0],
                last_acquisition=db.execute('SELECT max(acquired_at) FROM post_sources').fetchone()[0])


HOME='''<!doctype html><html lang="ru"><meta charset="utf-8"><title>HEX 2.0</title>
<h1>HEX 2.0 — редакционная память</h1>
<p>Проверяйте тему перед написанием. Совпадение персонажа не доказывает повтор сюжета.</p>
<form action="/workflow"><label>Тема <input name="q" required size="70"></label><button>Проверить тему</button></form>
<p><a href="/recent">Последние и запланированные</a> · <a href="/ideas">Идеи</a> ·
<a href="/retests">Повторные тесты</a> · <a href="/status">Состояние</a> · <a href="/intake">Обновить архив</a></p>
<p>Полный текст: /posts/НОМЕР. Обновление архива не публикует материалы и не меняет расписание Threads.</p></html>'''
