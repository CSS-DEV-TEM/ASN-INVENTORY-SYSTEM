import test from 'node:test';
import assert from 'node:assert/strict';
import { randomUUID } from 'node:crypto';
import worker, { rpc } from './worker.mjs';
import { TABLES } from './schema.mjs';
import { testDatabase } from './test-support.mjs';

const token = 'local-test-only-token-with-32-characters';
function record(table, key, data = {}) {
  const cfg = TABLES[table];
  return { key, values: cfg.headers.map(h => h === cfg.key ? key : data[h] || '') };
}
const change = (table, revision, put, del = []) => ({ table, revision, put, delete: del });
const apply = changes => ({ op: 'apply', request_id: randomUUID(), changes });

test('Worker rejects missing/wrong credentials and does not expose data', async () => {
  const { binding } = testDatabase();
  for (const auth of ['', 'Bearer wrong']) {
    const response = await worker.fetch(new Request('https://test/v1/rpc', {
      method: 'POST', headers: { Authorization: auth, 'Content-Type': 'application/json' }, body: '{"op":"status"}',
    }), { DB: binding, API_TOKEN: token });
    assert.equal(response.status, 401);
  }
});

test('batch commits all tables and safely replays the same request', async () => {
  const { binding } = testDatabase();
  const request = apply([
    change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', 'ASN1')]),
    change('ASN_DETAIL', 0, [record('ASN_DETAIL', 'ASN1|0000123', { 'HU ID': '0000123', QTY: '1320.125' })]),
  ]);
  assert.deepEqual(await rpc(request, binding), await rpc(request, binding));
  const read = await rpc({ op: 'read', table: 'ASN_DETAIL' }, binding);
  assert.equal(read.rows.length, 1);
  assert.equal(read.rows[0]['HU ID'], '0000123');
  assert.equal(read.rows[0].QTY, '1320.125');
});

test('stale revision rejects every table in the batch', async () => {
  const { binding } = testDatabase();
  await rpc(apply([change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', 'A')])]), binding);
  await assert.rejects(rpc(apply([
    change('ASN_DETAIL', 0, [record('ASN_DETAIL', 'A|H')]),
    change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', 'B')]),
  ]), binding), /REVISION_CONFLICT/);
  assert.equal((await rpc({ op: 'read', table: 'ASN_DETAIL' }, binding)).rows.length, 0);
});

test('SQL constraint failure rolls back earlier writes and request ID', async () => {
  const { binding, sqlite } = testDatabase();
  const bad = record('ASN_DETAIL', 'bad'); bad.values[TABLES.ASN_DETAIL.headers.indexOf('LINE UID')] = '';
  // A test constraint forces the second write to fail after the first table changed.
  sqlite.exec('CREATE TRIGGER test_fail BEFORE INSERT ON asn_detail BEGIN SELECT RAISE(ABORT,\'TEST_FAILURE\'); END;');
  const request = apply([change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', 'A')]), change('ASN_DETAIL', 0, [record('ASN_DETAIL', 'A|H')])]);
  await assert.rejects(rpc(request, binding), /TEST_FAILURE/);
  assert.equal((await rpc({ op: 'read', table: 'ASN_SUMMARY' }, binding)).rows.length, 0);
  assert.equal(sqlite.prepare('SELECT count(*) AS n FROM _requests').get().n, 0);
});

test('read dependency changes block writes and pagination detects changes', async () => {
  const { binding } = testDatabase();
  await rpc(apply([change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', 'A')])]), binding);
  const request = apply([change('ASN_DETAIL', 0, [record('ASN_DETAIL', 'A|H')])]);
  request.checks = [{ table: 'ASN_DETAIL', revision: 0 }, { table: 'ASN_SUMMARY', revision: 0 }];
  await assert.rejects(rpc(request, binding), /REVISION_CONFLICT/);
  await assert.rejects(rpc({ op: 'read', table: 'ASN_SUMMARY', revision: 0 }, binding), /REVISION_CONFLICT/);
});

test('SQL input is data; unknown tables are refused', async () => {
  const { binding } = testDatabase();
  const key = "ASN'; DROP TABLE asn_detail; --";
  await rpc(apply([change('ASN_SUMMARY', 0, [record('ASN_SUMMARY', key)])]), binding);
  assert.equal((await rpc({ op: 'read', table: 'ASN_SUMMARY' }, binding)).rows[0]['ASN NO'], key);
  assert.equal((await rpc({ op: 'read', table: 'ASN_DETAIL' }, binding)).rows.length, 0);
  await assert.rejects(rpc({ op: 'read', table: 'constructor' }, binding));
});
