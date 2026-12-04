"""Fixed 30-proposal practical benchmark; labels are relative to the available corpus."""
import json,time,statistics
from pathlib import Path
import memory

CASES=[
 ('Мать видит вместо чудовища по очереди мёртвых детей: страх Молли перед боггартом',[111,112,584]),
 ('Гарри не открыл подарок крёстного: как двустороннее зеркало Сириуса могло спасти жизнь',[163,576]),
 ('Гермиона решает логическую задачу Снегга с семью бутылками вместо дуэли',[616]),
 ('Преподаватель истории умер, а утром снова пошёл вести занятия как призрак',[234,500,548]),
 ('Люпин просится в поход, чтобы сбежать от беременной Тонкс',[25,70,293]),
 ('Золотые портреты друзей над кроватью Луны и слово друзья на потолке',[128,421,608]),
 ('Мама в больнице вручает Невиллу обёртку от жвачки; он сохраняет подарок',[277,423,597]),
 ('Фред наказал маленького Рона: плюшевый медведь стал пауком',[154,416]),
 ('Гермиона создала монеты для Отряда по принципу Чёрной метки',[349,494]),
 ('Хагрид разыскал фотографии родителей Гарри и собрал альбом',[246,595]),
 ('Макгонагалл обещает сделать Гарри аврором назло Амбридж',[247,606]),
 ('Нарцисса обнаружила живого Гарри, спросила о Драко и солгала Волан-де-Морту',[27,309]),
 ('Рита превращалась в жука и подслушивала разговоры; Гермиона её разоблачила',[117,592,523]),
 ('Снежки Фреда и Джорджа били по тюрбану профессора Квиррелла',[149,587]),
 ('Флёр не отвернулась от Билла после ран на лице и примирилась с Молли',[446,541,605]),
 ('Добби применил магию у Дурслей, а Министерство вынесло предупреждение Гарри',[195,531]),
 ('Гермиона стёрла себя из памяти родителей, отправив их в Австралию',[126,425]),
 ('Слизнорт пришёл на похороны Арагога ради ценного яда',[264,580]),
 ('Петунья тайно просила Дамблдора принять её в Хогвартс вместе с Лили',[588]),
 ('Письмо нашло Гарри даже в чулане: как точно менялся адрес на конверте',[198,571]),
 ('Предложение для проверки канона: Молли побеждает Беллатрису в финальной битве',[]),
 ('Предложение для проверки канона: Полумна рассказывает, как погибла её мать',[]),
 ('Предложение для проверки канона: Сириус нападает на портрет Полной Дамы',[]),
 ('Предложение для проверки канона: Снегг незаметно предупреждает Орден о пленении Бродяги',[]),
 ('Предложение для проверки канона: Регулус играет ловцом команды Слизерина',[]),
 ('Литературный эксперимент: боггарт Молли сам испугался матери и попросился в отпуск',[]),
 ('Альтернативная сцена, не канон: Сириус открыл мастерскую ремонта волшебных зеркал',[]),
 ('Воображаемый дневник: Биннс ушёл на пенсию и завёл канал о садоводстве',[]),
 ('Литературный эксперимент: Гермиона ввела комиссию банка за каждое сообщение через монеты',[]),
 ('Альтернативная сцена: Невилл организовал музей фантиков, а билеты продавала его бабушка',[]),
]

def run(destination, cases=None):
    db=memory.open_db(memory.HERE/'memory.sqlite');results=[]
    for i,(query,expected) in enumerate(cases or CASES,1):
        start=time.perf_counter();found=memory.check(db,{'text':query})
        matches=found['matches'];top=[r['number'] for r in matches]
        plot=[r for r in found.get('reasons',[]) if r[2]=='episode or identical text']
        results.append({'id':i,'query':query,'expected_used':bool(expected),'relevant_numbers':expected,
          'top10':top,'top3_hit':bool(set(expected)&set(top[:3])), 'top10_hit':bool(set(expected)&set(top)),
          'automatic_episode_duplicate':bool(plot),'automatic_episode_numbers':[r[1] for r in plot],
          'result':found['result'],'semantic_status':found['semantic_status'],
          'candidate_alert':bool(matches),'cadence_only':found.get('cadence_only'),
          'top_similarity':matches[0].get('semantic_similarity') if matches else None,
          'ms':round((time.perf_counter()-start)*1000,2)})
    positives=[r for r in results if r['expected_used']];negatives=[r for r in results if not r['expected_used']]
    tp=sum(bool(set(r['automatic_episode_numbers'])&set(r['relevant_numbers'])) for r in positives)
    wrong=sum(r['automatic_episode_duplicate'] and not set(r['automatic_episode_numbers'])&set(r['relevant_numbers']) for r in positives)
    fp=sum(r['automatic_episode_duplicate'] for r in negatives)+wrong
    out={'scope':'20 previously used plots paraphrased + 5 other-event proposals requiring fact checking + 5 explicit noncanonical experiments. Not global novelty certification.',
      'cases':results,'metrics':{'cases':len(results),'used':len(positives),'not_seen_as_primary_in_reviewed_corpus':len(negatives),
       'retrieval_recall_at_3':sum(r['top3_hit'] for r in positives)/len(positives),
       'retrieval_recall_at_10':sum(r['top10_hit'] for r in positives)/len(positives),
       'automatic_episode_tp':tp,'automatic_episode_fp':fp,'automatic_episode_fn':len(positives)-tp,
       'automatic_episode_precision':tp/max(1,tp+fp),'automatic_episode_recall':tp/len(positives),
       'candidate_alerts_on_new_proposals':sum(r['candidate_alert'] for r in negatives),
       'cadence_only_on_new_proposals':sum(bool(r['cadence_only']) for r in negatives),
       'median_ms':round(statistics.median(r['ms'] for r in results),2)},
      'limitations':['Development-set benchmark, not an independent held-out assessment.',
        'REC due to character/format cadence is not counted as a plot-duplicate decision.',
        'Potentially similar candidates are not duplicate assertions; review remains required.',
        'Negative canon proposals are ideas, not verified canonical claims.']}
    if cases is None:
        out['limitations'].append('Case 22 concerns the specific circumstances of the mother’s death; scheduled 609 is a related grief conversation, not an account of those circumstances. Boundary remains arguable.')
    else:
        out['scope']='Separate new-wording set: 20 used plots and 10 other-event/negative/hypothetical controls. First-run results retained separately; subsequent results are development regressions.'
    Path(destination).write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8');db.close()
    print(json.dumps(out['metrics']))
    return out

if __name__=='__main__':
    import argparse
    p=argparse.ArgumentParser();p.add_argument('--output',default=str(memory.HERE/'data/practical-30.json'));a=p.parse_args();run(a.output)
