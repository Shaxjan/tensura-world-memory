"""Strict cue validation, editable bilingual timeline, safe SRT/ASS rendering."""
import html,math,re,textwrap

def seconds(text):
    m=re.fullmatch(r'(\d{1,3}):(\d{2}):(\d{2})[,.](\d{3})',text.strip())
    if not m or int(m[2])>59 or int(m[3])>59:raise ValueError('Invalid subtitle timestamp')
    return int(m[1])*3600+int(m[2])*60+int(m[3])+int(m[4])/1000
def stamp(value,ass=False):
    units=100 if ass else 1000;n=round(value*units)
    h,n=divmod(n,3600*units);m,n=divmod(n,60*units);s,f=divmod(n,units)
    return f'{h}:{m:02}:{s:02}.{f:02}' if ass else f'{h:02}:{m:02}:{s:02},{f:03}'
def parse_srt(text):
    result=[]
    for block in re.split(r'\n\s*\n',text.lstrip('\ufeff').replace('\r\n','\n').strip()):
        lines=block.splitlines()
        if not lines:continue
        if lines[0].strip().isdigit():lines=lines[1:]
        if not lines or '-->' not in lines[0] or len(lines)<2:raise ValueError('Malformed SRT block')
        a,b=lines[0].split('-->')
        caption=html.unescape(re.sub(r'</?(?:i|b|u)>','', '\n'.join(lines[1:]),flags=re.I)).strip()
        result.append({'id':f'c{len(result)+1:04}','start':seconds(a),'end':seconds(b),'source':caption,'translation':''})
    validate(result)
    return result
def validate(cues,duration=None,translated=False):
    if not isinstance(cues,list) or not cues:raise ValueError('Empty timeline')
    previous=0;ids=set()
    for c in cues:
        if not isinstance(c.get('id'),str) or c['id'] in ids:raise ValueError('Missing or duplicate cue ID')
        ids.add(c['id'])
        a,b=c.get('start'),c.get('end')
        if any(isinstance(t,bool) or not isinstance(t,(int,float)) or not math.isfinite(t) for t in (a,b)):raise ValueError('Non-finite timing')
        if a<0 or b<=a or a<previous-.001:raise ValueError('Invalid or overlapping timing; merge/retime cues explicitly')
        if duration is not None and b>duration+.05:raise ValueError('Cue extends beyond video')
        if not isinstance(c.get('source'),str) or not c['source'].strip():raise ValueError('Original phrase required')
        if translated and (not isinstance(c.get('translation'),str) or not c['translation'].strip()):raise ValueError('Every cue needs a Russian translation')
        for field in ('source','translation'):
            if any(ord(ch)<32 and ch not in '\n\t' for ch in c.get(field,'')):raise ValueError('Control character in subtitle')
        previous=b
    return cues
def srt(cues,field='translation'):
    return '\n\n'.join(f'{i}\n{stamp(c["start"])} --> {stamp(c["end"])}\n{c[field]}' for i,c in enumerate(cues,1))+'\n'
def layout(cues,max_chars=38,max_lines=2,max_cps=20):
    issues=[];lines={}
    for c in cues:
        text=' '.join(c['translation'].split())
        wrapped=textwrap.wrap(text,width=max_chars,break_long_words=False,break_on_hyphens=False)
        lines[c['id']]=wrapped
        if len(wrapped)>max_lines or any(len(l)>max_chars for l in wrapped):issues.append({'code':'E07','cue':c['id'],'reason':'subtitle overflow'})
        cps=len(text)/(c['end']-c['start'])
        if cps>max_cps:issues.append({'code':'E05','cue':c['id'],'reason':'reading speed','cps':round(cps,2)})
        if c['end']-c['start']<.6:issues.append({'code':'E05','cue':c['id'],'reason':'short display interval'})
        if re.search('[A-Za-z]',text):issues.append({'code':'E01','cue':c['id'],'reason':'Latin text in Russian cue; check names/intentional quotation'})
    return lines,issues
def ass(cues,width,height,style=None):
    cfg={'font':'Arial','font_size':round(height*.036),'color':'FFFFFF','outline':2,'shadow':1,
         'margin_bottom':round(height*.16),'margin_horizontal':round(width*.07),'max_chars':38,'fade_ms':80,'position':None}
    if style:cfg.update(style)
    if set(cfg)-{'font','font_size','color','outline','shadow','margin_bottom','margin_horizontal','max_chars','fade_ms','position'}:raise ValueError('Unknown style option')
    if not re.fullmatch(r'[\w -]{1,60}',cfg['font']) or not re.fullmatch('[0-9A-Fa-f]{6}',cfg['color']):raise ValueError('Invalid font/color')
    cfg['color']=cfg['color'].upper()
    ranges={'font_size':(8,height*.1),'outline':(0,6),'shadow':(0,6),'margin_bottom':(0,height*.7),'margin_horizontal':(0,width*.25),'max_chars':(12,65),'fade_ms':(0,500)}
    for k,(low,high) in ranges.items():
        if isinstance(cfg[k],bool) or not isinstance(cfg[k],(int,float)) or not low<=cfg[k]<=high:raise ValueError('Style out of range: '+k)
    if int(cfg['max_chars'])!=cfg['max_chars']:raise ValueError('max_chars must be an integer')
    if cfg['position'] is not None:
        xy=cfg['position']
        if not isinstance(xy,(list,tuple)) or len(xy)!=2 or any(type(v)!=int for v in xy) or not (0<=xy[0]<=width and 0<=xy[1]<=height):raise ValueError('Subtitle position outside frame')
    wrapped,issues=layout(cues,max_chars=int(cfg['max_chars']))
    rgb=cfg['color'];color='&H00'+rgb[4:6]+rgb[2:4]+rgb[:2]
    header=f'''[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{cfg['font']},{cfg['font_size']},{color},&H000000FF,&H00151515,&H80000000,0,0,0,0,100,100,0,0,1,{cfg['outline']},{cfg['shadow']},2,{cfg['margin_horizontal']},{cfg['margin_horizontal']},{cfg['margin_bottom']},1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    def literal(text):return text.replace('\\','＼').replace('{','｛').replace('}','｝')
    body=[]
    for c in cues:
        text=r'\N'.join(literal(t) for t in wrapped[c['id']])
        fade=min(int(cfg['fade_ms']),int((c['end']-c['start'])*100))
        position='' if cfg['position'] is None else f'\\an5\\pos({cfg["position"][0]},{cfg["position"][1]})'
        body.append(f'Dialogue: 0,{stamp(c["start"],True)},{stamp(c["end"],True)},Default,,0,0,0,,{{\\fad({fade},{fade}){position}}}'+text)
    return header+'\n'.join(body)+'\n',cfg,issues
