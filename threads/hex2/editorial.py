"""Read-only diversity and transparent, speculative idea-bank screening."""
import json
import hashlib
from collections import Counter
from datetime import datetime, timezone, timedelta
from pathlib import Path
import memory
from catalog import classify

WEEKLY_BALANCE={'canon':14,'video':7,'short_humor':4,'image':3}


def diversity(db, at=None, target=None):
    at=datetime.fromisoformat((at or memory.now()).replace('Z','+00:00'))
    since=at-timedelta(days=7);counts=Counter()
    for r in db.execute("SELECT * FROM posts WHERE status IN ('published','scheduled') AND at IS NOT NULL"):
        dt=datetime.fromisoformat(r['at'].replace('Z','+00:00'))
        if not since<=dt<=at:continue
        a=json.loads(r['annotations']);delivery=a.get('codes',{}).get('delivery',[])
        kind='video' if r['format']=='VID' else 'image' if r['format'] in ('IMG','CAR') else 'short_humor' if 'HUM' in delivery and len(r['text'] or '')<500 else 'canon'
        counts[kind]+=1
    target=target or WEEKLY_BALANCE
    return {'window_end':at.isoformat(),'counts':dict(counts),'test_target':target,
            'gap':{k:v-counts[k] for k,v in target.items()},
            'note':'Test balance, not scheduling authorization. Video pause remains in effect until an explicit editorial decision.'}


# Questions are speculative experiments, not assertions about canonical powers.
# Each concept/premise pair is a different hypothetical problem. Similar archive
# entries are retained as risk evidence, never presented as guaranteed new canon.
CONCEPTS='''Распределяющая шляпа
Омут памяти
Маховик времени
Карта Мародёров
Зеркало Еиналеж
Омнинокль
Самопишущее перо
Непреложный обет
Феликс Фелицис
Сыворотка правды
Оборотное зелье
Любовное зелье
Бузинная палочка
Мантия-невидимка
Воскрешающий камень
Волшебные портреты
Движущиеся фотографии
Говорящие письма
Портключ
Летучий порох
Магический автобус
Совиная почта
Квиддичный снитч
Самопомешивающийся котёл
Сумка с расширенным пространством
Боггарт
Патронус
Фестрал
Гиппогриф
Нюхлер
Феникс
Дементор
Домовой эльф
Мандрагора
Растение Дьявольские силки
Трансфигурация
Заклятие памяти
Щитовые чары
Трансгрессия
Книжный рассказчик'''.splitlines()
PREMISES=[
 ('privacy','Какую норму приватности пришлось бы обсудить, если бы {x} появился в обычной школе?', 'DEB','TXT'),
 ('access','Как организовать равный доступ, если {x} доступен лишь одному человеку в городе?', 'DEB','TXT'),
 ('consent','Как выглядело бы информированное согласие на эксперимент, в котором участвует {x}?','THR','TXT'),
 ('failure','Написать короткую комическую сцену: {x} работает по инструкции, но пользователь понял задачу буквально.','HUM','TXT'),
 ('report','Воображаемый кот-репортёр берёт интервью о том, как {x} изменил бы повседневную профессию. Не приписывать артефакту новых канонических свойств.','HUM','CAR'),
 ('review','Создать пародийный отзыв о том, как {x} мог бы выглядеть в немагическом каталоге услуг. Все выдумки обозначить.','HUM','IMG')]


def build_bank(db, output):
    rows=[];seen=set();internal=[]
    for concept in CONCEPTS:
        for mode,template,delivery,fmt in PREMISES:
            text=template.format(x=concept)
            key=hashlib.sha256((concept+'|'+mode).encode()).hexdigest()[:16]
            if text in seen:raise ValueError('Duplicate idea')
            seen.add(text)
            a=classify(concept+' '+text,fmt)
            a['codes']['delivery']=[delivery]
            # Do not let the input format create semantic matches.
            found=memory.search(db,{'text':concept+' '+text})
            matches=found['matches'][:5]
            risk='SIM' if matches and (matches[0]['same_episode'] or matches[0]['lexical_similarity']>=0.15 or matches[0].get('semantic_similarity',0)>=.6) else 'UNK'
            rows.append({'id':'idea-'+key,'title':concept+' — '+mode,'description':text,
                         'hex': ' | '.join('-'.join(v) for v in a['codes'].values() if v),
                         'characters':a['primary_characters'],'episode':'hypothesis-'+key,
                         'format':fmt,'classification':a['codes'],'risk':risk,
                         'archive_matches':[{'number':m['number'],'kind':m.get('kind'),'reply_key':m.get('reply_key'),'url':m.get('url'),'score':m['score']} for m in matches],
                         'knowledge_status':'literary_experiment' if mode in ('failure','report','review') else 'hypothesis',
                         'canon_claims':False,'review_required':True})
    # Explicitly flag shared concepts: different angles do not prove unique themes.
    for concept in CONCEPTS:
        internal.append({'concept':concept,'related_ideas':[r['id'] for r in rows if r['title'].startswith(concept+' — ')]})
    from idea_audit import audit_bank
    audit=audit_bank(rows)
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps({'ideas':rows,'audit_summary':audit,'internal_overlap_groups':internal,
        'screened_against_records':db.execute('SELECT count(*) FROM posts').fetchone()[0],
        'limitations':['240 screened candidates, not 240 verified unique canonical episodes.',
                       'Related concept variants are explicitly linked; review before choosing.',
                       'No candidate asserts hypothetical abilities as canon.']},ensure_ascii=False,indent=2),encoding='utf-8')
    return {'candidates':len(rows),'internal_related_groups':len(internal),'exact_duplicates':0}


if __name__=='__main__':
    with memory.open_db(memory.HERE/'memory.sqlite') as db:
        print(json.dumps(build_bank(db,memory.HERE/'data/ideas.json'),ensure_ascii=False))
