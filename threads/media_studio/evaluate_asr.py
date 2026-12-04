"""Score ASR only against a source-bound, explicitly listening-verified reference.

No model agreement, exported cloud transcript or synthetic result is ground truth.
This evaluator does not listen, align phonemes, identify speakers or certify quality.
"""
import argparse
import hashlib
import json
import re
import unicodedata
from pathlib import Path


def tokens(text):
    text = unicodedata.normalize('NFKC', text).casefold().replace('’', "'")
    return re.findall(r"[^\W_]+(?:'[^\W_]+)*", text, re.UNICODE)


def word_errors(reference, hypothesis):
    """Unit-cost word Levenshtein distance with deterministic S/D/I counts."""
    a, b = tokens(reference), tokens(hypothesis)
    rows = [[(0, 0, j) for j in range(len(b) + 1)]]
    for i, expected in enumerate(a, 1):
        row = [(0, i, 0)]
        for j, observed in enumerate(b, 1):
            previous = rows[-1]
            if expected == observed:
                row.append(previous[j - 1])
            else:
                s, d, ins = previous[j - 1]
                candidates = [(s + 1, d, ins)]
                s, d, ins = previous[j]
                candidates.append((s, d + 1, ins))
                s, d, ins = row[-1]
                candidates.append((s, d, ins + 1))
                row.append(min(candidates, key=sum))
        rows.append(row)
    s, d, ins = rows[-1][-1]
    return {'reference_words': len(a), 'substitutions': s, 'deletions': d,
            'insertions': ins, 'errors': s + d + ins,
            'wer': (s + d + ins) / len(a) if a else None}


def evaluate(reference, hypothesis, source_sha256):
    verification = reference.get('verification', {})
    trusted = (reference.get('source_sha256') == source_sha256
               and bool(re.fullmatch(r'[0-9a-f]{64}', source_sha256))
               and verification.get('status') == 'listening_verified'
               and bool(str(verification.get('reviewer', '')).strip())
               and bool(str(verification.get('evidence', '')).strip())
               and verification.get('unresolved_spans') == [])
    base = {'reference_status': verification.get('status', 'unverified'),
            'accuracy_measured': trusted, 'word_errors': None,
            'short_turns': None, 'term_occurrences': None,
            'speaker_diarization_tested': False,
            'normalization': 'NFKC, casefold, punctuation removed; apostrophes retained; no number/contraction expansion'}
    if not trusted:
        return dict(base, limitation='A complete listening-verified reference bound to this source SHA-256 is required')
    cues = reference['cues']
    if not cues or any(not c.get('text', '').strip() for c in cues):
        raise ValueError('Reference must contain nonempty verified cues')
    observed = hypothesis['cues']
    base['word_errors'] = word_errors(' '.join(c['text'] for c in cues),
                                      ' '.join(c['source'] for c in observed))
    # Midpoint assignment is deterministic and exposed; it is not forced alignment.
    all_words = [w for c in observed for w in c.get('words', [])]
    short = []
    terms = []
    for cue in cues:
        start, end = cue['start'], cue['end']
        if not 0 <= start < end:
            raise ValueError('Invalid reference interval')
        words = [w for w in all_words if start <= (w['start'] + w['end']) / 2 < end]
        text = ' '.join(w['text'] for w in words)
        if len(tokens(cue['text'])) <= 3:
            short.append({'id': cue['id'], 'start': start, 'end': end,
                          'measurable': bool(all_words),
                          'exact': tokens(text) == tokens(cue['text']) if all_words else None,
                          'errors': word_errors(cue['text'], text) if all_words else None})
        for term in cue.get('terms', []):
            needle = tokens(term)
            if not needle:
                raise ValueError('Empty term')
            expected = tokens(cue['text'])
            if not any(expected[i:i+len(needle)] == needle for i in range(len(expected))):
                raise ValueError('Annotated term missing from reference cue')
            found = tokens(text)
            terms.append({'cue': cue['id'], 'term': term, 'measurable': bool(all_words),
                          'detected': any(found[i:i+len(needle)] == needle for i in range(len(found))) if all_words else None})
    base.update(short_turns=short, term_occurrences=terms,
                short_turn_method='Hypothesis word midpoint inside reference [start,end); no tolerance; boundary errors count')
    return base


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--reference', type=Path, required=True)
    parser.add_argument('--hypothesis', type=Path, required=True)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    with args.source.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    result = evaluate(json.loads(args.reference.read_text('utf-8-sig')),
                      json.loads(args.hypothesis.read_text('utf-8-sig')), digest)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), 'utf-8')
