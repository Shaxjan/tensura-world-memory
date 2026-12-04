"""Explicit premise-level audit of all 40 concepts x 6 angles, not cosine labels."""
from collections import Counter

DUPLICATES={
 ('Карта Мародёров','privacy'):([338],'Наблюдение за личной жизнью через Карту уже является главным смыслом поста.'),
 ('Любовное зелье','consent'):([89,430],'Вопрос согласия при применении любовного зелья уже разобран.'),
 ('Любовное зелье','review'):([308],'Пародийные потребительские отзывы на Амортенцию уже опубликованы.'),
}
OVERLAPS={
 ('Боггарт','privacy'):([435],'Камера, отсутствие наблюдателя и раскрытие страха уже обсуждались; нормативный угол требует уточнения.'),
 ('Сыворотка правды','privacy'):([71],'Есть спор о правде и деле Сириуса; школьный сценарий отличается, но пересечение существенно.'),
 ('Дементор','consent'):([63],'Этика воздействия дементоров уже использована в обсуждении Азкабана.'),
 ('Маховик времени','failure'):([404],'Юмор о бытовом использовании времени уже есть; нужен иной конфликт.'),
 ('Омут памяти','privacy'):([411],'Любопытство к чужим воспоминаниям уже обыгрывалось.'),
 ('Домовой эльф','access'):([74,108],'Права и доступ к свободе эльфов уже обсуждались; не называть живое существо услугой.'),
 ('Любовное зелье','privacy'):([89,430,322],'Близко к теме принуждения и личных границ; конкретизировать отличие.'),
 ('Самопишущее перо','privacy'):([442],'Уже есть тема журналистского вмешательства Риты; требуется иной конкретный сценарий.'),
}

FACTS={
 'Любовное зелье':('Не называть действие настоящей любовью; обсессия и согласие — разные вещи.',
 'https://www.harrypotter.com/features/love-potion-guide-hogwarts-most-intoxicating-tonic'),
 'Сыворотка правды':('Не представлять сыворотку безотказным доказательством: возможны сопротивление и противоядие.',
 'https://www.harrypotter.com/fact-file/plants-and-potions/veritaserum'),
 'Воскрешающий камень':('Не приписывать камню полноценное возвращение умершего к жизни.',
 'https://www.harrypotter.com/fact-file/objects/the-resurrection-stone'),
 'Маховик времени':('Не утверждать произвольное безопасное изменение прошлого: конкретные ограничения требуют отдельной проверки.',None),
 'Омнинокль':('Не превращать свойства наблюдения и повтора в универсальное чтение мыслей или предсказание будущего без источника.',None),
 'Омут памяти':('Не объявлять наблюдаемое воспоминание автоматически полным и объективным доказательством без проверки контекста.',None),
}

# These remain angles of a known theme, never newly discovered canon events.
REWRITES={
 ('Боггарт','privacy'):'Фанатская гипотеза: школьный архив хранит список страхов после занятия с боггартом. Кто вправе потребовать его удаления? Не обсуждать камеру или поведение без наблюдателя.',
 ('Сыворотка правды','privacy'):'Фанатская гипотеза: после добровольного учебного опыта с сывороткой ученик отзывает разрешение хранить протокол. Обсудить срок хранения и право на отзыв, а не расследование дела Сириуса.',
 ('Дементор','consent'):'Литературная дискуссия: на вымышленном городском слушании требуют независимого надзора за любым контактом с дементорами. Сравнить добровольность и институциональное принуждение; не пересказывать устройство Азкабана.',
 ('Маховик времени','failure'):'Литературный эксперимент, не канон: бухгалтерия получила два отчёта об одном отработанном часе и требует единственную квитанцию. Комедия о правилах отчётности; не инструкция по изменению прошлого.',
 ('Омут памяти','privacy'):'Фанатская гипотеза: владелец воспоминания разрешил один просмотр, а зритель хочет пересказать его третьему лицу. Обсудить границу согласия на пересказ, не разыгрывать тайный просмотр Гарри.',
 ('Домовой эльф','access'):'Литературная дискуссия: вымышленный совет составляет договор с добровольно нанятым эльфом. Сам работник определяет условия и право уйти; не описывать живое существо как услугу или доступный ресурс.',
 ('Любовное зелье','privacy'):'Фанатская гипотеза: редактор школьного каталога решает, нужно ли раскрывать состав подарка, который может содержать любовное зелье. Новый ракурс известной темы личных границ, не новый эпизод и не романтизация принуждения.',
 ('Самопишущее перо','privacy'):'Литературный эксперимент, не канон: ученик проверяет макет интервью и обнаруживает реплики, которых не произносил. Обсудить согласование цитат до печати; не пересказывать слежку Риты.',
}

def audit_bank(rows):
    counts=Counter()
    for r in rows:
        concept,mode=r['title'].rsplit(' — ',1);key=(concept,mode)
        if key in DUPLICATES:
            numbers,reason=DUPLICATES[key];status='duplicate_archive';decision='exclude'
        elif key in OVERLAPS:
            numbers,reason=OVERLAPS[key];status='reworked_known_theme';decision='candidate_with_overlap'
        else:
            numbers=[];status='new_angle_candidate';decision='candidate'
            reason='Этот конкретный гипотетический вопрос/комическая ситуация не найден как основной сюжет в рассмотренном корпусе. Не гарантия глобальной новизны.'
        counts[status]+=1
        fact=FACTS.get(concept)
        r['audit']={'status':status,'decision':decision,'related_publications':numbers,'reason':reason,
          'canon_status':'hypothetical_no_factual_claims','fact_caution':fact[0] if fact else None,
          'fact_source':fact[1] if fact else None,'not_canon_fact':True,
          'related_concept':concept,'angle':mode,'scope':'40 concept boundaries + 6 explicitly distinct premises; no automatic novelty claim'}
        if key in REWRITES:
            r.setdefault('original_description',r['description'])
            r['description']=REWRITES[key]
            r['audit'].update(revision_reason='Specific conflict rewritten; related archive theme retained explicitly.',
                              content_type='new_angle_known_theme',new_episode=False)
        else:
            r['audit']['content_type']='humor_literary' if mode in ('failure','report','review') else 'fan_hypothesis'
        r['template_family']=mode
        # A prompt has no specific characters or canonical plot yet: do not fake them.
        r['characters']=[];r['episode']=None
        r['prospective_topic_id']=r['id'];r['ready_for_publication']=False
        if key not in REWRITES and mode in ('failure','report','review') and not r['description'].startswith('Литературный эксперимент, не канон.'):
            r['description']='Литературный эксперимент, не канон. '+r['description']
        if fact and fact[0] not in r['description']:r['description']+=' Уточнение: '+fact[0]
        r['risk']='DUP' if status=='duplicate_archive' else 'SIM' if key in OVERLAPS else 'UNK'
    # Exact premise repetition is excluded; template/concept similarity is visible
    # but does not collapse different situations into one canonical event.
    normalized={};internal=[]
    for r in rows:
        key=' '.join(r['description'].lower().split())
        if key in normalized:
            internal.append([normalized[key],r['id']]);r['audit'].update(decision='exclude',status='duplicate_bank',duplicate_of=normalized[key])
        else:normalized[key]=r['id']
    return {'reviewed':len(rows),'counts':dict(counts),'fact_caution_records':sum(bool(r['audit']['fact_caution']) for r in rows),
       'canon_assertions_in_prompts':0,'unconditionally_approved_new_topics':0,
       'active_candidates':sum(r['audit']['decision'] in ('candidate','candidate_with_overlap') for r in rows),
       'reworked_known_themes':sum(r['audit']['status']=='reworked_known_theme' for r in rows),
       'exact_internal_duplicates':internal,'template_families':dict(Counter(r['template_family'] for r in rows)),
       'method':'Explicit premise-level decisions and source references; full global history remains incomplete.'}
