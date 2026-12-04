"""Editorial media/visual idea catalog. HEX is accessed read-only over loopback."""
import contextlib,json,sqlite3,uuid
from urllib.parse import urlparse,quote
from urllib.request import urlopen
from core import now

@contextlib.contextmanager
def connect(root):
    db=sqlite3.connect(root/'catalog.sqlite');db.row_factory=sqlite3.Row
    db.executescript('''CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,kind TEXT NOT NULL,payload TEXT NOT NULL,updated_at TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS history(id TEXT,at TEXT,payload TEXT NOT NULL);''')
    try:
        with db:yield db
    finally:db.close()

def save(root,item):
    item=dict(item)
    if item.get('kind') not in ('video','image_idea','text_idea'):raise ValueError('Unknown media kind')
    if not (item.get('title') or '').strip():raise ValueError('Title required')
    if item['kind']=='video':item.setdefault('auto_title',False)
    # One source card per imported video; saving an incomplete metadata form
    # neither duplicates its project nor erases previously known fields.
    if item.get('kind')=='video' and item.get('project'):
        with connect(root) as db:
            old=next((json.loads(r[0]) for r in db.execute("SELECT payload FROM items WHERE kind='video'") if json.loads(r[0]).get('project')==item['project']),None)
        if old:
            for field,value in old.items():
                if item.get(field) in (None,'',[]) and field!='id':item[field]=value
            item['id']=old['id']
    if item['kind']=='video':
        item.setdefault('auto_title',False)
        item.setdefault('duplicate_check',{'result':'UNKNOWN','reason':'not checked'})
        for field in ('description','original_url','platform','channel','language','content_type','permission','hex_posts','processing_status','editorial_decision'):
            item.setdefault(field,[] if field=='hex_posts' else None)
        if item['content_type'] not in (None,'interview','behind_scenes','deleted_scene','voiceover','sketch','international_sketch','parody','film_scene','test_fixture','other'):
            raise ValueError('Unknown content type; use an explicit supported category')
        if item['content_type'] in ('sketch','international_sketch','parody') and (not item.get('platform') or not (item.get('channel') or item.get('channel_url'))):
            raise ValueError('Sketch/parody requires author channel name or channel URL and platform')
    else:
        for field in ('description','prompt','references','cultural_context','editorial_assessment'):
            item.setdefault(field,[] if field=='references' else None)
        item['image_generation_authorized']=False
    permission=item.get('permission') or 'unknown'
    if permission not in ('unknown','owned','licensed','permission_granted','denied'):raise ValueError('Invalid permission state')
    if permission in ('licensed','permission_granted') and not item.get('permission_evidence'):raise ValueError('Permission evidence required; attribution is insufficient')
    item['permission']=permission;item.setdefault('id',uuid.uuid4().hex[:24])
    with connect(root) as db:
        db.execute('INSERT OR REPLACE INTO items VALUES(?,?,?,?)',(item['id'],item['kind'],json.dumps(item,ensure_ascii=False),now()))
        db.execute('INSERT INTO history VALUES(?,?,?)',(item['id'],now(),json.dumps(item,ensure_ascii=False)))
    return item

def ensure_project(root,project):
    pid=project['id']
    with connect(root) as db:
        old=next((json.loads(r[0]) for r in db.execute("SELECT payload FROM items WHERE kind='video'") if json.loads(r[0]).get('project')==pid),None)
    if old:
        if old.get('auto_title') and old['title']!=project['source']['filename']:
            old['title']=project['source']['filename'];return save(root,old)
        return old
    return save(root,{'id':pid,'kind':'video','project':pid,'title':project['source']['filename'],'auto_title':True,
                      'permission':'unknown','processing_status':'imported','editorial_decision':'unreviewed','source_sha256':project['source']['sha256']})

def list_items(root):
    with connect(root) as db:items=[json.loads(r['payload']) for r in db.execute('SELECT payload FROM items ORDER BY updated_at DESC')]
    from core import child
    import re
    for item in items:
        pid=item.get('project')
        if isinstance(pid,str) and re.fullmatch('[a-f0-9]{24}',pid):
            path=child(root,pid)/'project.json'
            if path.exists():
                p=json.loads(path.read_text('utf-8'));item['processing_status']='qc_complete' if 'qc' in p['stages'] else 'preview_rendered' if 'render' in p['stages'] else 'transcribed' if 'transcript' in p['stages'] else 'imported'
    return items

def check_hex(root,item_id,text,base='http://127.0.0.1:8765'):
    parsed=urlparse(base)
    if parsed.scheme!='http' or parsed.hostname not in ('127.0.0.1','localhost') or parsed.username or parsed.password or parsed.path not in ('','/'):
        raise ValueError('Only local HEX, read-only integration')
    with connect(root) as db:
        row=db.execute('SELECT payload FROM items WHERE id=?',(item_id,)).fetchone()
        if not row:raise ValueError('Unknown catalog item')
        item=json.loads(row[0])
    try:
        with urlopen(base.rstrip('/')+'/check?q='+quote(text),timeout=15) as response:data=json.load(response)
        result={'at':now(),'query':text,'source':'live_local_HEX','result':data}
    except (OSError,ValueError) as e:result={'at':now(),'query':text,'source':'live_local_HEX','error':type(e).__name__,'result':'UNKNOWN'}
    item['duplicate_check']=result;return save(root,item)
