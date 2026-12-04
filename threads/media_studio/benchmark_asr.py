"""Sequential offline CPU comparison; originals/transcripts stay in a local output folder.

Pre-download pinned weights separately. Download time never becomes inference time.
This program cannot create a listening-verified reference or approve a translation.
"""
import argparse
import json
import re
import sys
from pathlib import Path

from core import Tools, digest, write_json
from evaluate_asr import evaluate


def benchmark(source, output, cache, models, tools, reference=None):
    source = Path(source).resolve()
    output = Path(output).resolve()
    cache = Path(cache).resolve()
    output.mkdir(parents=True, exist_ok=True)
    sha = digest(source)
    audio = output / 'asr-16k.wav'
    if audio.exists():
        raise ValueError('Use a fresh output folder; prior measurements must not be overwritten')
    tools.run([tools.ffmpeg, '-v', 'error', '-i', source, '-map', '0:a:0', '-vn',
               '-ac', '1', '-ar', '16000', '-c:a', 'pcm_s16le', audio],
              output, output / 'audio-command.log')
    report = {'source_sha256': sha, 'source_bytes': source.stat().st_size,
              'audio_sha256': digest(audio), 'device': 'cpu', 'compute_type': 'int8',
              'threads': 4, 'beam_size': 5, 'vad_filter': True,
              'speaker_diarization': False, 'repetitions': 1,
              'download_time_included': False, 'cold_os_cache_guaranteed': False,
              'resource_scope': 'Sampled worker process tree RSS/CPU, 100ms interval; not whole-machine RAM or GPU',
              'models': []}
    worker = Path(__file__).resolve().with_name('asr_worker.py')
    for model in models:
        name, revision = model['name'], model.get('revision')
        item = {'name': name, 'revision': revision, 'state': 'unavailable',
                'seconds': None, 'peak_child_rss_bytes': None, 'accuracy': None}
        report['models'].append(item)
        try:
            if not revision:
                raise ValueError('Pinned revision unavailable; model access/download failed')
            if not isinstance(revision, str) or not re.fullmatch(r'[0-9a-f]{40}', revision):
                raise ValueError('Full 40-character model commit required; mutable branches are not reproducible')
            from faster_whisper.utils import download_model
            # No network or weight download is allowed inside this measured run.
            download_model(name, cache_dir=str(cache), revision=revision, local_files_only=True)
            folder = output / str(len(report['models']))
            folder.mkdir()
            tools.run([sys.executable, worker, audio, folder / 'transcript.json', '--model', name,
                       '--cache', cache, '--revision', revision, '--language', 'en', '--offline'],
                      folder, folder / 'worker.log', timeout=1800)
            data = json.loads((folder / 'transcript.json').read_text('utf-8'))
            profile = json.loads((folder / 'worker.log').read_text('utf-8').splitlines()[0])
            item.update(state='measured', seconds=profile['seconds'],
                        worker_seconds=data['seconds'], peak_child_rss_bytes=profile['peak_child_rss_bytes'],
                        sampled_child_cpu_seconds=profile['sampled_child_cpu_seconds'],
                        cues=len(data['cues']),
                        low_confidence_flags=len(data['review_issues']),
                        model_files=data['model_files'],
                        transcript_sha256=digest(folder / 'transcript.json'),
                        worker_sha256=digest(worker))
            item['accuracy'] = evaluate(reference or {}, data, sha)
        except Exception as exc:
            item['error'] = str(exc)
        write_json(output / 'benchmark.json', report)
    if digest(source) != sha:
        raise ValueError('Source changed during benchmark')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cache', required=True, type=Path)
    parser.add_argument('--models', required=True, type=Path,
                        help='JSON array of name/revision objects; revisions must be fixed')
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--ffmpeg', required=True)
    parser.add_argument('--ffprobe', required=True)
    args = parser.parse_args()
    ref = json.loads(args.reference.read_text('utf-8-sig')) if args.reference else None
    result = benchmark(args.source, args.output, args.cache,
                       json.loads(args.models.read_text('utf-8-sig')),
                       Tools(args.ffmpeg, args.ffprobe), ref)
    print(json.dumps(result, ensure_ascii=False, indent=2))
