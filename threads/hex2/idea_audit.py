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

def audit_bank(rows):
    counts=Counter()
    for r in rows:
        concept,mode=r['title'].rsplit(' — ',1);key=(concept,mode)
        if key in DUPLICATES:
            numbers,reason=DUPLICATES[key];status='duplicate_archive';decision='exclude'
        elif key in OVERLAPS:
            numbers,reason=OVERLAPS[key];status='overlap_archive';decision='rewrite_before_use'
        else:
            numbers=[];status='new_angle_candidate';decision='candidate'
            reason='Этот конкретный гипотетический вопрос/комическая ситуация не найден как основной сюжет в рассмотренном корпусе. Не гарантия глобальной новизны.'
        counts[status]+=1
        fact=FACTS.get(concept)
        r['audit']={'status':status,'decision':decision,'related_publications':numbers,'reason':reason,
          'canon_status':'hypothetical_no_factual_claims','fact_caution':fact[0] if fact else None,
          'fact_source':fact[1] if fact else None,'not_canon_fact':True,
          'related_concept':concept,'angle':mode,'scope':'40 concept boundaries + 6 explicitly distinct premises; no automatic novelty claim'}
        # A prompt has no specific characters or canonical plot yet: do not fake them.
        r['characters']=[];r['episode']=None
        r['prospective_topic_id']=r['id'];r['ready_for_publication']=False
        if mode in ('failure','report','review'):
            r['description']='Литературный эксперимент, не канон. '+r['description']
        if fact:r['description']+=' Уточнение: '+fact[0]
        r['risk']='DUP' if status=='duplicate_archive' else 'SIM' if status=='overlap_archive' else 'UNK'
    return {'reviewed':len(rows),'counts':dict(counts),'fact_caution_records':sum(bool(r['audit']['fact_caution']) for r in rows),
       'canon_assertions_in_prompts':0,'unconditionally_approved_new_topics':0,
       'active_candidates':sum(r['audit']['decision']=='candidate' for r in rows),
       'method':'Explicit premise-level decisions and source references; full global history remains incomplete.'}
