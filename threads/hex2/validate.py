"""Acceptance checks and reproducible search-payload measurements on new data."""
import json
import time
import statistics
import hashlib
from pathlib import Path
import memory


def run():
    db=memory.open_db(memory.HERE/'memory.sqlite')
    report=json.loads((memory.HERE/'data/import-report.json').read_text('utf-8'))
    posts=db.execute("SELECT * FROM posts WHERE status='published'").fetchall()
    scheduled=db.execute("SELECT * FROM posts WHERE status='scheduled'").fetchall()
    assert len(posts)==report.get('current_published',report['posts'])
    assert len(scheduled)==report.get('current_scheduled',report['scheduled'])
    active=db.execute("SELECT * FROM posts WHERE status!='cancelled'").fetchall()
    total=len(active)
    assert len({r['number'] for r in active})==total
    assert all(json.loads(r['annotations']).get('codes') for r in active)
    assert all(json.loads(r['annotations']).get('episode') for r in active)
    queries=['Молли видит боггарта и боится за детей','Биннс после смерти продолжает вести уроки',
             'Сириус зеркало Гарри','Регулус крестраж пещера','Гермиона логика бутылочки загадка Снегга']
    timings=[];examples=[]
    for query in queries:
        start=time.perf_counter();result=memory.search(db,{'text':query});timings.append(time.perf_counter()-start)
        assert result['searched']==total and len(result['matches'])<=10
        assert result['searched_replies']==report['replies']
        encoded=json.dumps(result,ensure_ascii=False)
        assert all('text' not in r and 'media' not in r for r in result['matches'])
        examples.append({'query':query,'numbers':[r['number'] for r in result['matches']],
                         'payload_bytes':len(encoded.encode()),'approx_tokens_chars_div_3':round(len(encoded)/3)})
    molly=memory.search(db,{'text':queries[0]})['matches']
    assert molly[0]['episode']=='molly-boggart' and molly[0]['same_episode']
    binns=memory.search(db,{'text':queries[1]})['matches']
    assert binns[0]['episode']=='binns-death-teaching' and binns[0]['same_episode']
    paraphrase=memory.search(db,{'text':'Преподаватель истории умер, но всё равно каждое утро приходит на занятия как призрак'})
    if paraphrase['semantic_status']=='ready':
        assert paraphrase['matches'][0]['episode']=='binns-death-teaching'
    for row in posts[::50]:
        if not row['text']:continue
        exact=memory.search(db,{'text':row['text']})['matches']
        assert any(r['number']==row['number'] and r['exact'] for r in exact)
    assert memory.check(db,{'text':'Совершенно неизвестное содержание ZXQ'})['result']=='UNK'
    from semantic import reply_rows
    reply=next(r for r in reply_rows(db) if len(r['text'])>200)
    reply_matches=memory.search(db,{'text':reply['text']})['matches']
    assert any(r.get('reply_key')==reply['source_key'] and r['number'] is None for r in reply_matches)
    before=[(r['number'],r['source_key']) for r in db.execute('SELECT * FROM posts ORDER BY number')]
    m=memory.card(db,posts[0],True)
    assert 'text' in m
    unknown_metrics=db.execute('SELECT count(*) FROM posts WHERE number NOT IN (SELECT number FROM metrics)').fetchone()[0]
    raw=''.join((r['text'] or '') for r in posts)
    result={'acceptance':'PASS for imported corpus and covered episode rules; editorial review still required',
            'imported_published':len(posts),'scheduled':len(scheduled),'searched_records':total,
            'searched_replies':report['replies'],
            'reply_search_without_publication_number':'PASS',
            'unreviewed_topics':sum(json.loads(r['annotations'])['episode'].startswith('unreviewed-') for r in posts+scheduled),
            'missing_metrics_records':unknown_metrics,'semantic_examples':examples,
            'median_search_ms':round(statistics.median(timings)*1000,2),'max_search_ms':round(max(timings)*1000,2),
            'full_published_text_bytes':len(raw.encode()),'full_text_approx_tokens_chars_div_3':round(len(raw)/3),
            'typical_card_approx_tokens':round(statistics.median(x['approx_tokens_chars_div_3'] for x in examples)),
            'approx_token_reduction_percent':round(100*(1-statistics.median(x['approx_tokens_chars_div_3'] for x in examples)/max(1,len(raw)/3)),2),
            'token_estimate_method':'Unicode characters / 3; approximate, not a model tokenizer',
            'history_complete':False,'publication_numbers_sha256':hashlib.sha256(json.dumps(before).encode()).hexdigest()}
    result['semantic_status']=paraphrase['semantic_status']
    import curation
    result['episode_review']=curation.summary(db)
    result['paraphrase_without_character_name']=[{'number':m['number'],'similarity':m['semantic_similarity']} for m in paraphrase['matches'][:3]]
    (memory.HERE/'data/acceptance.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=False,indent=2));db.close()


if __name__=='__main__':run()
