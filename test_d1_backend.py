"""Exercise Python -> authenticated Worker -> real SQLite, without cloud credentials."""
import os
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from urllib.error import URLError
from types import SimpleNamespace

import pandas as pd

import d1_backend as db
import data_store
import pipeline
import schema


@unittest.skipUnless(shutil.which('node'), 'Node 22+ is required for local Worker integration tests')
class D1IntegrationTests(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'GRN_DATA_BACKEND': 'd1',
            'GRN_D1_API_TOKEN': 'local-test-only-token-with-32-characters'})
        self.env.start()
        self.server = subprocess.Popen(['node', 'cloudflare/test-server.mjs'], cwd=Path(__file__).parent,
                                       stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        port = self.server.stdout.readline().strip()
        if not port.isdigit():
            self.server.terminate()
            self.env.stop()
            self.fail('Local Worker test server did not start; Node 22+ required')
        os.environ['GRN_D1_API_URL'] = 'http://127.0.0.1:' + port
        self.addCleanup(self.close_server)

    def close_server(self):
        self.server.terminate()
        self.server.wait(timeout=10)
        self.server.stdout.close()
        self.env.stop()

    def add_asn(self, asn='A', hu='0000123', qty='1320'):
        with db.transaction():
            db.upsert('ASN_DETAIL', [{'LINE UID': asn+'|'+hu, 'ASN NO': asn, 'HU ID': hu,
                'ASN LINE': '1', 'QTY': qty, 'ITEM NUMBER': 'HTRM-MTR', 'LOT NUMBER': '000LOT',
                'UOM': 'MTR', 'KORBER GRN': schema.K_PENDING, 'AX GRN': schema.AX_NA}])
            db.upsert('ASN_SUMMARY', [{'ASN NO': asn, 'TOTAL LINES': '1', 'TOTAL QTY': qty,
                'STATUS': schema.S_AWAITING_INVENTORY, 'OVERALL': schema.S_AWAITING_INVENTORY,
                'KORBER GRN': schema.K_PENDING, 'AX GRN': schema.AX_NA}])

    def inventory(self, qty):
        rows = pd.DataFrame([{'PALLET': '0000123', 'ACTUAL QTY': str(qty), 'ITEM NUMBER': 'HTRM-MTR',
            'LOT NUMBER': '000LOT', 'ASN NUMBER': 'A', 'GRN NUMBER': 'TEST-GRN', 'UOM': 'MTR'}])
        return pipeline.from_sheet_rows(rows.reindex(columns=schema.INVENTORY_HEADERS, fill_value=''))

    def reconcile(self, inv):
        return pipeline.auto_reconcile(inv, {'check_item': True, 'check_lot': True,
            'check_asn': True, 'flag_extra': False}, user='local-test', make_email=False,
            settings={'COMPANY': 'EFL'})

    def test_full_workflow_mismatch_resolution_and_completed_protection(self):
        self.add_asn()
        self.add_asn('WAITING', 'NO-STOCK', '5')
        with data_store.transaction():
            self.assertEqual(pipeline.merge_inventory(self.inventory(1319))['added'], 1)
            result = self.reconcile(self.inventory(1319))
        self.assertEqual(result['stats']['mismatch'], 1)
        self.assertEqual(db.get_df('DISCREPANCY').iloc[0]['STATUS'], schema.D_OPEN)
        self.assertEqual(db.get_df('ASN_SUMMARY').set_index('ASN NO').loc['WAITING','OVERALL'], schema.S_AWAITING_INVENTORY)
        with data_store.transaction():
            self.assertEqual(pipeline.merge_inventory(self.inventory(1320))['updated'], 1)
            self.reconcile(self.inventory(1320))
        issue = db.get_df('DISCREPANCY').iloc[0]
        self.assertEqual(issue['STATUS'], schema.D_RESOLVED)
        self.assertEqual(issue['INV QTY'], '1319')
        self.assertEqual(db.get_df('ASN_DETAIL').set_index('ASN NO').loc['A','INV QTY'], '1320')
        self.assertEqual(pipeline.record_ax_completion(['A'], 'TEST-AX', '2026-12-01', 'tester'), 1)
        self.assertEqual(pipeline.merge_inventory(self.inventory(1320))['unchanged'], 1)
        self.reconcile(self.inventory(1320))
        completed = db.get_df('ASN_SUMMARY').set_index('ASN NO').loc['A']
        self.assertEqual(completed['OVERALL'], schema.S_COMPLETE)
        self.assertEqual(completed['AX GRN NO'], 'TEST-AX')
        with self.assertRaises(ValueError):
            pipeline.record_ax_completion(['A'], 'OTHER-AX', '2026-12-01', 'tester')

    def test_stale_screen_is_rejected_and_unchanged_rows_are_not_written(self):
        self.add_asn()
        stale = db.get_df('ASN_SUMMARY')
        db.upsert('ASN_SUMMARY', [{'ASN NO': 'A', 'REMARK': 'other operator'}])
        stale.loc[0, 'REMARK'] = 'stale overwrite'
        with self.assertRaises(db.D1Conflict):
            db.overwrite('ASN_SUMMARY', stale)
        before = db._request({'op': 'read', 'table': 'ASN_SUMMARY'})['revision']
        db.overwrite('ASN_SUMMARY', db.get_df('ASN_SUMMARY'))
        self.assertEqual(db._request({'op': 'read', 'table': 'ASN_SUMMARY'})['revision'], before)

    def race(self, operation):
        """Two independent operator transactions read before either may commit."""
        ready = Barrier(2)
        def operator(number):
            try:
                with db.transaction():
                    operation(number)
                    ready.wait(timeout=15)
                return 'saved'
            except db.D1Conflict:
                return 'conflict'
        with ThreadPoolExecutor(max_workers=2) as pool:
            return list(pool.map(operator, range(2)))

    def test_two_operators_edit_same_asn_without_lost_update(self):
        self.add_asn()
        outcomes = self.race(lambda n: db.upsert('ASN_SUMMARY', [
            {'ASN NO': 'A', 'REMARK': f'operator-{n}'}]))
        self.assertCountEqual(outcomes, ['saved', 'conflict'])
        rows = db.get_df('ASN_SUMMARY')
        self.assertEqual(len(rows), 1)
        winner = outcomes.index('saved')
        self.assertEqual(rows.iloc[0]['REMARK'], f'operator-{winner}')
        # The rejected operator explicitly refreshes and saves a reviewed change.
        db.upsert('ASN_SUMMARY', [{'ASN NO': 'A', 'REMARK': 'reviewed-after-refresh'}])
        self.assertEqual(db.get_df('ASN_SUMMARY').iloc[0]['REMARK'], 'reviewed-after-refresh')

    def test_simultaneous_duplicate_inventory_upload_is_not_duplicated(self):
        self.add_asn()
        outcomes = self.race(lambda n: pipeline.merge_inventory(self.inventory(1320)))
        self.assertCountEqual(outcomes, ['saved', 'conflict'])
        self.assertEqual(len(db.get_df('INVENTORY')), 1)
        revision = db._request({'op': 'read', 'table': 'INVENTORY'})['revision']
        result = pipeline.merge_inventory(self.inventory(1320))
        self.assertEqual(result['unchanged'], 1)
        self.assertEqual(result['added'], 0)
        self.assertEqual(db._request({'op': 'read', 'table': 'INVENTORY'})['revision'], revision)

    def test_simultaneous_ax_completion_keeps_one_reference_and_atomic_state(self):
        self.add_asn()
        with db.transaction():
            pipeline.merge_inventory(self.inventory(1320))
            self.reconcile(self.inventory(1320))
        outcomes = self.race(lambda n: pipeline.record_ax_completion(
            ['A'], f'AX-{n}', '2026-12-01', f'operator-{n}'))
        self.assertCountEqual(outcomes, ['saved', 'conflict'])
        reference = f"AX-{outcomes.index('saved')}"
        summary = db.get_df('ASN_SUMMARY').iloc[0]
        self.assertEqual(summary['OVERALL'], schema.S_COMPLETE)
        self.assertEqual(summary['AX GRN NO'], reference)
        self.assertEqual(len(db.get_df('AX_GRN')), 1)
        self.assertEqual(db.get_df('AX_GRN').iloc[0]['AX GRN NO'], reference)
        self.assertTrue((db.get_df('ASN_DETAIL')['AX GRN'] == schema.AX_DONE).all())
        self.assertFalse((db.get_df('PENDING')['STATUS'] == 'OPEN').any())

    def test_nested_operation_exception_rolls_back_every_table(self):
        with self.assertRaisesRegex(ValueError, 'abort'):
            with db.transaction():
                self.add_asn()
                raise ValueError('abort')
        self.assertTrue(db.get_df('ASN_DETAIL').empty)
        self.assertTrue(db.get_df('ASN_SUMMARY').empty)

    def test_read_failure_is_not_returned_as_empty_data(self):
        with patch.dict(os.environ, {'GRN_D1_API_TOKEN': 'wrong-token'}):
            with self.assertRaises(db.D1Error):
                db.get_df('ASN_DETAIL')

    def test_lost_response_after_commit_retries_same_request_without_duplicates(self):
        opener = db.build_opener(db._NoRedirect())
        attempts = []
        def send(request, **kwargs):
            body = json.loads(request.data)
            if body['op'] == 'apply':
                attempts.append(body['request_id'])
                if len(attempts) == 1:
                    # Real Worker commits, then simulate losing its response.
                    with opener.open(request, **kwargs) as response:
                        response.read()
                    raise URLError('simulated response lost after commit')
            return opener.open(request, **kwargs)
        with patch.object(db, 'build_opener', return_value=SimpleNamespace(open=send)), \
             patch.object(db.time, 'sleep'):
            self.add_asn()
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])
        for table in ['ASN_DETAIL', 'ASN_SUMMARY']:
            result = db._request({'op': 'read', 'table': table})
            self.assertEqual(len(result['rows']), 1)
            self.assertEqual(result['revision'], 1)

    def test_connection_lost_before_commit_leaves_no_partial_save(self):
        opener = db.build_opener(db._NoRedirect())
        attempts = []
        def send(request, **kwargs):
            body = json.loads(request.data)
            if body['op'] == 'apply':
                attempts.append(body['request_id'])
                raise URLError('simulated unavailable connection')
            return opener.open(request, **kwargs)
        with patch.object(db, 'build_opener', return_value=SimpleNamespace(open=send)), \
             patch.object(db.time, 'sleep'):
            with self.assertRaisesRegex(db.D1Error, 'refresh to verify'):
                self.add_asn()
        self.assertEqual(len(attempts), 3)
        self.assertEqual(len(set(attempts)), 1)
        for table in ['ASN_DETAIL', 'ASN_SUMMARY']:
            result = db._request({'op': 'read', 'table': table})
            self.assertEqual(result['rows'], [])
            self.assertEqual(result['revision'], 0)
        self.add_asn()  # Connectivity restored; a fresh save succeeds.
        self.assertEqual(len(db.get_df('ASN_DETAIL')), 1)
        self.assertEqual(len(db.get_df('ASN_SUMMARY')), 1)

    def test_network_read_failure_raises_instead_of_returning_empty_database(self):
        with patch.object(db, 'build_opener', return_value=SimpleNamespace(
                open=lambda *args, **kwargs: (_ for _ in ()).throw(URLError('offline')))), \
             patch.object(db.time, 'sleep'):
            with self.assertRaises(db.D1Error):
                db.get_df('ASN_DETAIL')

    def test_pagination_and_exact_identifier_decimal_values(self):
        rows = [{'LINE UID': f'A|{i:06}', 'ASN NO': 'A', 'HU ID': f'{i:06}', 'QTY': '0.125'} for i in range(505)]
        db.upsert('ASN_DETAIL', rows)
        frame = db.get_df('ASN_DETAIL')
        self.assertEqual(len(frame), 505)
        self.assertEqual(frame.iloc[0]['HU ID'], '000000')
        self.assertEqual(frame.iloc[-1]['QTY'], '0.125')

    def test_snapshot_import_verification_and_target_guards(self):
        import json
        from tools.migrate_d1 import digest, import_snapshot, verify_snapshot
        tables = {key: [] for key in schema.SHEETS}
        tables['ASN_SUMMARY'] = pd.DataFrame([{'ASN NO': 'BACKUP-ASN', 'TOTAL QTY': '0.125'}]).reindex(
            columns=schema.ASN_SUMMARY_HEADERS, fill_value='').to_dict('records')
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'backup.json'
            path.write_text(json.dumps({'schema_version': 1, 'tables': tables, 'sha256': digest(tables)}), encoding='utf-8')
            with self.assertRaisesRegex(RuntimeError, 'Target'):
                import_snapshot(path, 'wrong-target')
            import_snapshot(path, 'local-memory-test')
            verify_snapshot(path, 'local-memory-test')
            with self.assertRaisesRegex(RuntimeError, 'empty'):
                import_snapshot(path, 'local-memory-test')


class BackendChoiceTests(unittest.TestCase):
    def test_request_identifies_app_to_cloudflare(self):
        import io
        from types import SimpleNamespace
        from unittest.mock import Mock
        send = Mock(return_value=io.BytesIO(b'{"ok":true}'))
        with patch.object(db, '_config', return_value=('https://example.invalid', 'test-token')), \
             patch.object(db, 'build_opener', return_value=SimpleNamespace(open=send)):
            self.assertTrue(db._request({'op': 'status'})['ok'])
        self.assertEqual(send.call_args.args[0].get_header('User-agent'), 'EFL-Receiving-Control/1.0')

    def test_edge_403_is_not_reported_as_wrong_secret(self):
        import io
        from types import SimpleNamespace
        from urllib.error import HTTPError
        from unittest.mock import Mock
        error = HTTPError('https://example.invalid', 403, 'Forbidden', {'Content-Type':'text/plain'}, io.BytesIO(b'error code: 1010'))
        with patch.object(db, '_config', return_value=('https://example.invalid', 'test-token')), \
             patch.object(db, 'build_opener', return_value=SimpleNamespace(open=Mock(side_effect=error))):
            with self.assertRaisesRegex(db.D1Error, 'before it reached the Worker'):
                db._request({'op': 'status'})

    def test_invalid_backend_never_silently_falls_back(self):
        with patch.dict(os.environ, {'GRN_DATA_BACKEND': 'invalid'}):
            with self.assertRaises(ValueError):
                data_store.backend_name()
