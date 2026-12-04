"""Hand-calculated metric examples; no media or pretrained models required."""
import copy
import sys
import unittest
import json
import tempfile
import types
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).parent))
from evaluate_asr import evaluate, tokens, word_errors
from benchmark_asr import benchmark


class AccuracyEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.sha = 'a' * 64
        self.reference = {'source_sha256': self.sha,
                          'verification': {'status': 'listening_verified', 'reviewer': 'test reviewer',
                                           'evidence': 'Unit-test example only', 'unresolved_spans': []},
                          'cues': [{'id': 'one', 'start': 0, 'end': 1, 'text': 'Draco Malfoy', 'terms': ['Draco Malfoy']},
                                   {'id': 'two', 'start': 1, 'end': 2, 'text': 'Yes'}]}
        self.hypothesis = {'cues': [{'source': 'Draco Malfoy yes', 'words': [
            {'start': 0, 'end': .4, 'text': 'Draco'}, {'start': .4, 'end': .8, 'text': 'Malfoy'},
            {'start': 1.1, 'end': 1.3, 'text': 'yes'}]}]}

    def test_hand_calculated_insertion_deletion_substitution(self):
        self.assertEqual(word_errors('a b c', 'a x c d')['errors'], 2)
        self.assertEqual(word_errors('a b c', 'a c')['deletions'], 1)
        self.assertIsNone(word_errors('', 'hello')['wer'])
        self.assertEqual(word_errors('a', 'a b c')['wer'], 2)

    def test_punctuation_unicode_and_apostrophe_policy(self):
        self.assertEqual(tokens('“Don’t,” DRACO!'), ["don't", 'draco'])
        self.assertEqual(word_errors("don't", 'do not')['errors'], 2)

    def test_unverified_cloud_or_model_agreement_has_no_accuracy(self):
        for status in ['cloud_export', 'draft', 'models_agree', '']:
            self.reference['verification']['status'] = status
            result = evaluate(self.reference, self.hypothesis, self.sha)
            self.assertFalse(result['accuracy_measured'])
            self.assertIsNone(result['word_errors'])

    def test_wrong_source_unresolved_or_missing_evidence_blocks_score(self):
        for field, value in [('evidence', ''), ('reviewer', ''), ('unresolved_spans', ['unclear word'])]:
            ref = copy.deepcopy(self.reference); ref['verification'][field] = value
            self.assertFalse(evaluate(ref, self.hypothesis, self.sha)['accuracy_measured'])
        self.assertFalse(evaluate(self.reference, self.hypothesis, 'b'*64)['accuracy_measured'])

    def test_short_turns_and_real_term_occurrences(self):
        result = evaluate(self.reference, self.hypothesis, self.sha)
        self.assertEqual(result['word_errors']['wer'], 0)
        self.assertTrue(all(x['exact'] for x in result['short_turns']))
        self.assertTrue(result['term_occurrences'][0]['detected'])
        self.hypothesis['cues'][0]['words'][-1].update(start=2, end=2.1)
        result = evaluate(self.reference, self.hypothesis, self.sha)
        self.assertFalse(result['short_turns'][1]['exact'])

    def test_missing_word_times_are_unknown_and_absent_terms_not_invented(self):
        self.hypothesis['cues'][0]['words'] = []
        result = evaluate(self.reference, self.hypothesis, self.sha)
        self.assertIsNone(result['short_turns'][0]['exact'])
        self.assertIsNone(result['term_occurrences'][0]['detected'])
        self.reference['cues'][0]['terms'] = ['Hogwarts']
        with self.assertRaises(ValueError):
            evaluate(self.reference, self.hypothesis, self.sha)


class BenchmarkIsolationTests(unittest.TestCase):
    def test_unavailable_model_does_not_prevent_next_measurement(self):
        class LocalFixtureTools:
            ffmpeg = 'unit-test-only'
            def run(self, args, cwd, log, **kwargs):
                if '--offline' not in args:
                    Path(args[-1]).write_bytes(b'unit-test audio placeholder')
                    return
                cache = Path(args[args.index('--cache') + 1])
                if not cache.is_absolute():
                    raise AssertionError('Worker cache must remain valid after cwd changes')
                Path(args[3]).write_text(json.dumps({'seconds': 1, 'cues': [], 'review_issues': [], 'model_files': {}}))
                Path(log).write_text(json.dumps({'seconds': 2, 'peak_child_rss_bytes': 100,
                                                'sampled_child_cpu_seconds': 1}))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'unit-test.mp4'; source.write_bytes(b'not real media')
            utils = types.ModuleType('faster_whisper.utils')
            utils.download_model = lambda *a, **kw: root
            with patch.dict(sys.modules, {'faster_whisper.utils': utils}):
                report = benchmark(source, root / 'output', Path('relative-cache'),
                                   [{'name': 'missing', 'revision': None}, {'name': 'mutable', 'revision': 'main'},
                                    {'name': 'test-only', 'revision': 'a'*40}],
                                   LocalFixtureTools())
            self.assertEqual([m['state'] for m in report['models']], ['unavailable', 'unavailable', 'measured'])
            self.assertIsNone(report['models'][0]['seconds'])
            self.assertIn('40-character', report['models'][1]['error'])
            self.assertIsNone(report['models'][2]['accuracy']['word_errors'])
            self.assertEqual(source.read_bytes(), b'not real media')

    def test_previous_measurements_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); source = root / 'input.mp4'; source.write_bytes(b'test')
            output = root / 'output'; output.mkdir(); prior = output / 'asr-16k.wav'; prior.write_bytes(b'prior')
            with self.assertRaisesRegex(ValueError, 'fresh output'):
                benchmark(source, output, root / 'cache', [], None)
            self.assertEqual(prior.read_bytes(), b'prior')
