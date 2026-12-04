"""Independent technical checks; subjective checks remain explicit pending items."""
import hashlib,json,math,re
from core import digest,now,write_json
from pipeline import probe,timeline
from subtitles import layout

DIMENSIONS=('asr_accuracy','translation_fidelity','speech_sync','subtitle_readability','english_remnants','image_distortion','temporal_flicker','face_integrity','audio_naturalness')

def qc(project):
    render=project.read()['stages'].get('render')
    if not render:raise ValueError('Render a preview first')
    target=project.artifact('render','preview.mp4');source=project.path/'original.mp4'
    def work(out):
        checks=[];issues=[]
        original=json.loads(project.artifact('probe','probe.json').read_text('utf-8'))
        exported=project.tools.probe(target,out,out/'commands.log')
        v0=next(s for s in original['streams'] if s['codec_type']=='video');v1=next(s for s in exported['streams'] if s['codec_type']=='video')
        a0=[s for s in original['streams'] if s['codec_type']=='audio'];a1=[s for s in exported['streams'] if s['codec_type']=='audio']
        def add(name,passed,**evidence):checks.append(dict(name=name,passed=bool(passed),**evidence))
        def fps(value):
            a,b=value.split('/');return float(a)/float(b) if float(b) else 0
        duration=float(original['format']['duration']);end=float(exported['format']['duration'])
        tolerance=max(.12,2/max(1,fps(v0['avg_frame_rate'])))
        add('duration',abs(duration-end)<=tolerance,source=duration,output=end,tolerance=tolerance)
        add('dimensions',(v0['width'],v0['height'])==(v1['width'],v1['height']))
        add('fps',abs(fps(v0['avg_frame_rate'])-fps(v1['avg_frame_rate']))<.05,source=v0['avg_frame_rate'],output=v1['avg_frame_rate'])
        add('mp4_h264_yuv420',v1['codec_name']=='h264' and v1.get('pix_fmt')=='yuv420p' and 'mp4' in exported['format']['format_name'])
        project.tools.run([project.tools.ffmpeg,'-v','error','-xerror','-i',target,'-map','0:v:0','-map','0:a:0?','-f','null','-'],out,out/'decode.log')
        add('full_decode',True)
        add('audio_presence',bool(a0)==bool(a1))
        if a0 and a1:
            d0=float(a0[0].get('duration',duration));d1=float(a1[0].get('duration',end))
            add('audio_not_truncated',abs(d0-d1)<=.12,source=d0,output=d1)
            if render['result']['audio_mode']=='copy':
                hashes=[]
                for label,path in [('source',source),('output',target)]:
                    hashes.append(project.tools.run([project.tools.ffmpeg,'-v','error','-i',path,'-map','0:a:0','-c:a','copy','-f','hash','-hash','sha256','-'],out,out/'commands.log').strip())
                add('audio_compressed_payload_preserved',hashes[0]==hashes[1],source=hashes[0],output=hashes[1])
            # PCM peak/clip counts are measurable. Naturalness is not inferred.
            project.tools.run([project.tools.ffmpeg,'-v','info','-i',target,'-map','0:a:0','-af','astats=metadata=0:reset=0','-f','null','-'],out,out/'audio-measurements.log')
            peaks=[float(v) for v in re.findall(r'Peak level dB: ([-\d.]+)',(out/'audio-measurements.log').read_text('utf-8'))]
            add('decoded_peak_below_full_scale',bool(peaks) and max(peaks)<0,peak_dbfs=max(peaks) if peaks else None)
        cues=timeline(project)['cues'];_,readability=layout(cues,max_chars=int(project.read()['stages']['subtitles']['result']['style']['max_chars']))
        issues.extend(readability)
        add('subtitle_files_available',project.artifact('subtitles','ru.srt').is_file() and project.artifact('subtitles','ru.ass').is_file())
        add('delivery_file_readable',target.is_file() and target.stat().st_size>0,sha256=digest(target),bytes=target.stat().st_size)
        # Full-frame-sequence comparison of an untouched top region, when this
        # region is known to be outside the configured bottom subtitles.
        style=project.read()['stages']['subtitles']['result']['style']
        if project.read()['mode']=='clean' and style['position'] is None and style['margin_bottom']+3*style['font_size']<v0['height']*.4:
            crop_height=int(v0['height']*.6)//2*2
            filt=f'[0:v]crop=iw:{crop_height}:0:0[a];[1:v]crop=iw:{crop_height}:0:0[b];[a][b]psnr=stats_file=outside-overlay-psnr.log'
            project.tools.run([project.tools.ffmpeg,'-v','info','-i',source,'-i',target,'-filter_complex',filt,'-an','-f','null','-'],out,out/'image-comparison.log')
            text=(out/'image-comparison.log').read_text('utf-8');match=re.search(r'average:([\d.]+|inf)',text)
            value=float(match[1]) if match else None
            add('outside_overlay_psnr',value is not None and value>=30,average_db=value if value is not None and math.isfinite(value) else 'inf' if value else None,
                region=f'top {crop_height} pixels; excludes bottom subtitle area',not_a_face_or_flicker_certification=True)
        sample_times=sorted(set(round((c['start']+c['end'])/2,3) for c in cues))[:12]
        for i,t in enumerate(sample_times):
            project.tools.run([project.tools.ffmpeg,'-v','error','-ss',str(t),'-i',target,'-frames:v','1','-vf','scale=640:-2',f'output-{i:02}.jpg'],out,out/'commands.log')
        result={'status':'technical_pass_visual_review_pending' if all(c['passed'] for c in checks) else 'technical_fail',
                'checks':checks,'issues':issues,'review_dimensions':{d:'pending' for d in DIMENSIONS},
                'control_frames':len(sample_times),'full_visual_review':False,'automatic_quality_approval':False,
                'render_key':render['key'],'render_sha256':digest(target),'checked_at':now(),
                'restoration':project.read().get('embedded_text',{}).get('restoration'),
                'limits':['No automatic OCR/facial identity/flicker certification.','Clean/plate mode classification needs source inspection.','ASR/translation alignment is reviewed independently.']}
        write_json(out/'qc.json',result);return result
    return project.stage('qc',{'render':render['key'],'translation':project.read()['translation']['sha256']},work)

def review(project,dimension,status,editor,reason):
    if dimension not in DIMENSIONS or status not in ('pass','fail','not_applicable'):raise ValueError('Unknown review dimension/status')
    if not editor.strip() or not reason.strip():raise ValueError('Review requires editor and evidence/reason')
    data=project.read();render=data['stages'].get('render')
    if not render:raise ValueError('No preview')
    data.setdefault('reviews',{}).setdefault(render['key'],{})[dimension]={'status':status,'editor':editor,'reason':reason,'at':now()}
    project.save(data);project.event('quality_review',dimension=dimension,render_key=render['key'],status=status,editor=editor,reason=reason)
    return acceptance(project)

def acceptance(project):
    data=project.read();render=data['stages'].get('render');q=data['stages'].get('qc')
    reviews=data.get('reviews',{}).get(render['key'],{}) if render else {}
    t=data.get('translation')
    technical=bool(render and q and t and t['status']=='approved' and render['result']['translation_revision']==t['revision']
                   and render['result']['subtitles_key']==data['stages']['subtitles']['key']
                   and q['result']['render_key']==render['key'] and all(c['passed'] for c in q['result']['checks']))
    fail=[d for d,v in reviews.items() if v['status']=='fail']
    pending=[d for d in DIMENSIONS if d not in reviews]
    issues=q['result']['issues'] if q else []
    ready=technical and not fail and not pending and not any(i['code'] in ('E05','E07') for i in issues)
    return {'status':'reviewed_preview' if ready else 'rejected' if fail else 'review_pending','technical_pass':technical,
            'failed_dimensions':fail,'pending_dimensions':pending,'ready_for_editorial_selection':ready,
            'publication_authorized':False,'strict_v4':ready and data['mode']=='clean'}
