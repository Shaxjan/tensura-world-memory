"""Normalize freshly observed Threads scheduled cards, without touching Threads."""
import re,hashlib
from datetime import datetime,timedelta
from urllib.parse import urlparse
import memory

WEEKDAYS={'понедельник':0,'вторник':1,'среду':2,'четверг':3,'пятницу':4,'субботу':5,'воскресенье':6}

def normalize(document):
    url=urlparse(document.get('source_page',''))
    if document.get('source')!='threads_live' or document.get('account')!='mirpottera' or document.get('capture_kind')!='scheduled_ui' or url.hostname not in ('www.threads.com','threads.com') or url.path!='/drafts/':
        raise ValueError('Expected observed author-scoped scheduled UI capture')
    acquired=datetime.fromisoformat(document['acquired_at'].replace('Z','+00:00'))
    if acquired.tzinfo is None:raise ValueError('Capture needs timezone')
    offset=document['timezone_offset']
    if offset!='+07:00':raise ValueError('Expected observed GMT+7 scheduled labels')
    current=datetime.fromisoformat(document['observed_local_date']+'T00:00:00'+offset)
    if abs((acquired.astimezone(current.tzinfo).date()-current.date()).days)>0:
        raise ValueError('Relative labels require the capture local date, not the export date')
    rows=[]
    for card in document['scheduled_cards']:
        if card.get('author')!='Фото профиля mirpottera':raise ValueError('Unexpected scheduled author')
        text=card['text'].strip();slot=card['display_slot']
        if not text or not slot.endswith('GMT+7'):raise ValueError('Incomplete scheduled card')
        match=re.search(r'(\d{2}):(\d{2}) GMT\+7$',slot)
        if not match:raise ValueError('Unrecognized schedule time')
        day=1 if 'завтра' in slot else 0 if 'сегодня' in slot else None
        if day is None:
            day=next(((n-current.weekday())%7 for name,n in WEEKDAYS.items() if re.search(r'\b'+name+r'\b',slot)),None)
        if day is None:raise ValueError('Unrecognized schedule date')
        at=(current+timedelta(days=day)).replace(hour=int(match[1]),minute=int(match[2]))
        # A stable content+absolute-slot identity; relative labels never form the key.
        key='live:scheduled:'+hashlib.sha256((memory.fold(text)+'|'+at.isoformat()).encode()).hexdigest()[:24]
        rows.append({'source_key':key,'status':'scheduled','text':text,'at':at.isoformat(),
                     'format':card.get('format'),'media':[],'scheduled_precision':'minute',
                     'scheduled_display':slot,'source_page':document['source_page']})
    if not rows:raise ValueError('Empty scheduled capture does not cancel known entries')
    return dict(document,records=rows)
