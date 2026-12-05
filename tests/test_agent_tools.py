import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from agent_tools import inspect_snapshot, source_context, validate_map


class AgentToolsTests(unittest.TestCase):
    def test_task_paths_exist(self):
        self.assertEqual(validate_map(), [])

    def test_python_and_declarative_sources_resolve_without_fetching(self):
        bonn = source_context('bonn-de-events')
        self.assertIn('scripts/nrw_events/sources/bonn.py', bonn['files'])
        self.assertTrue(bonn['test_references'])
        for record in bonn['test_references']:
            self.assertTrue((ROOT / record['path']).is_file())
        self.assertIn('scripts/nrw_events/ical.py', source_context('wachtberg')['files'])
        with self.assertRaises(ValueError):
            source_context('missing-source')

    def test_exact_record_alias_source_url_and_bounded_full_output(self):
        event = {'event_id': 'event-abc', 'title': 'A', 'previous_event_ids': ['old-id'], 'link': 'https://example.test/detail', 'description': 'large text'}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'snapshot.json'
            path.write_text(json.dumps({'events': [event, event], 'run_id': 'recorded'}))
            for query in ('old-id', 'https://www.veranstaltungen-bonn.de/veranstaltungen/event-abc/', event['link']):
                result = inspect_snapshot(query, path, limit=1)
                self.assertEqual(result['match_count'], 2)
                self.assertEqual(result['omitted'], 1)
                self.assertNotIn('description', result['matches'][0]['record'])
            self.assertEqual(inspect_snapshot('event-abc', path, full=True)['matches'][0]['record']['description'], 'large text')
            self.assertEqual(inspect_snapshot('not-found', path)['match_count'], 0)
            path.write_text('{}')
            with self.assertRaises(ValueError):
                inspect_snapshot('event-abc', path)

    def test_inspects_published_event_arrays_and_object_stages(self):
        from types import SimpleNamespace

        from nrw_events.snapshot_publication import _publish_snapshots

        event = {'event_id': 'published-id', 'title': 'Published event',
                 'previous_event_ids': ['old-id'], 'link': 'https://example.test/event',
                 'description': 'Full description'}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            settings = SimpleNamespace(
                json_out=str(root / 'events.json'),
                meta_json_out=str(root / 'metadata.json'),
                highlights_json_out=str(root / 'highlights.json'),
                series_ledger_json=str(root / 'series.json'),
            )
            outputs = _publish_snapshots(
                settings, [event, {**event, 'event_id': 'another-published-id',
                                   'previous_event_ids': ['another-old-id']}],
                {'generated_at': '2026-09-06T00:00:00Z', 'run_status': 'healthy'},
                'recorded-run',
            )
            for output in ('events', 'immutable_events'):
                path = Path(outputs[output])
                for query in ('published-id', 'old-id', event['link']):
                    with self.subTest(output=output, query=query):
                        result = inspect_snapshot(query, path, limit=1)
                        # Two occurrences can share their source URL, but a
                        # published snapshot must retain distinct current IDs.
                        expected = 2 if query == event['link'] else 1
                        self.assertEqual(result['match_count'], expected)
                        self.assertEqual(result['omitted'], expected - 1)
                        self.assertEqual(result['matches'][0]['section'], 'events')
                        self.assertNotIn('description', result['matches'][0]['record'])
                        self.assertIsNone(result['run_id'])
                        self.assertIsNone(result['generated_at'])
            stage = root / 'stage.json'
            stage.write_text(json.dumps({'events': [], 'early_announcements': [event],
                                         'run_id': 'recorded-stage'}))
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/agent_tools.py'), 'inspect', 'published-id',
                 '--snapshot', outputs['events'], '--stage', str(stage), '--full', '--limit', '1'],
                check=False, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            stages = json.loads(result.stdout)['stages']
            self.assertEqual(stages[0]['matches'][0]['record'], event)
            self.assertEqual(stages[1]['matches'][0]['section'], 'early_announcements')
            self.assertEqual(stages[1]['run_id'], 'recorded-stage')

    def test_empty_published_array_reports_no_matches(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'events.json'
            path.write_text('[]')
            result = subprocess.run(
                [sys.executable, str(ROOT / 'scripts/agent_tools.py'), 'inspect', 'missing',
                 '--snapshot', str(path)], check=False, capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 1, result.stderr)
            stage = json.loads(result.stdout)['stages'][0]
            self.assertEqual(stage['match_count'], 0)
            self.assertEqual(stage['matches'], [])

    def test_logged_runner_preserves_failure_exit_and_complete_log(self):
        spec = importlib.util.spec_from_file_location('agent_test_runner', ROOT / 'scripts/agent_test_runner.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            directory = Path(folder)
            code = module.run([sys.executable, '-c', "print('first failure evidence'); print('x'*20000); raise SystemExit(7)"], directory)
            self.assertEqual(code, 7)
            summary = json.loads((directory / 'summary.json').read_text())
            self.assertEqual(summary['exit_code'], 7)
            self.assertGreater(summary['log_bytes'], 20000)
            self.assertIn('first failure evidence', (directory / 'tests.log').read_text())

    def test_component_id_resolves_to_its_grouped_adapter(self):
        context = source_context('bornheim-events')
        self.assertEqual(context['source']['id'], 'regional-html-calendars')
        self.assertIn('scripts/nrw_events/sources/regional_html.py', context['files'])

    def test_context_accepts_a_source_id_without_the_source_keyword(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/agent_tools.py'), 'context', 'bornheim-events'], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)['source']['id'], 'regional-html-calendars')

    def test_unknown_topic_suggests_topics_that_own_matching_files(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/agent_tools.py'), 'context', 'snapshot'], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('try: archive', result.stderr)

    def test_cli_rejects_unknown_source(self):
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/agent_tools.py'), 'context', 'source', 'does-not-exist'], check=False, capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Unknown source', result.stderr)
