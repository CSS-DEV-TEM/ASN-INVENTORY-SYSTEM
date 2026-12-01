import { TABLES } from './schema.mjs';

const MAX_BYTES = 1800000;
const MAX_STATEMENTS = 45; // Reserve room under the Workers Free D1 query limit.
const q = name => '"' + name.replaceAll('"', '""') + '"';
const reply = (body, status = 200) => Response.json(body, {
  status, headers: { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' },
});
class InputError extends Error {}

async function authorized(request, env) {
  if (!env.API_TOKEN || env.API_TOKEN.length < 32) return false;
  const supplied = request.headers.get('Authorization') || '';
  const enc = new TextEncoder();
  const [a, b] = await Promise.all([supplied, 'Bearer ' + env.API_TOKEN].map(
    value => crypto.subtle.digest('SHA-256', enc.encode(value))));
  const aa = new Uint8Array(a), bb = new Uint8Array(b);
  let difference = 0;
  for (let i = 0; i < aa.length; i++) difference |= aa[i] ^ bb[i];
  return difference === 0;
}

function table(key) {
  if (typeof key !== 'string' || !Object.hasOwn(TABLES, key)) throw new InputError('Unknown table');
  return TABLES[key];
}

// Bound JSON chunks avoid SQL interpolation, parameter-count limits and huge batches.
function chunks(items) {
  const result = [];
  let current = [], bytes = 2;
  for (const item of items) {
    const size = new TextEncoder().encode(JSON.stringify(item)).length + 1;
    if (size > 100000) throw new InputError('Record too large');
    if (bytes + size > 100000 && current.length) {
      result.push(JSON.stringify(current)); current = []; bytes = 2;
    }
    current.push(item); bytes += size;
  }
  if (current.length) result.push(JSON.stringify(current));
  return result;
}

export async function rpc(input, db) {
  if (input.op === 'status') {
    const version = await db.prepare('SELECT version FROM _schema_version').first('version');
    const tables = {};
    // Batch in one transaction so counts belong to a consistent view.
    const keys = Object.keys(TABLES);
    const results = await db.batch(keys.map(k => db.prepare(`SELECT count(*) AS n FROM ${q(TABLES[k].name)}`)));
    keys.forEach((k, i) => { tables[k] = { count: results[i].results[0].n, headers: TABLES[k].headers }; });
    return { schema_version: version, tables };
  }
  if (input.op === 'read') {
    const cfg = table(input.table);
    const cursor = input.cursor === null || input.cursor === undefined ? 0 : input.cursor;
    if (!Number.isSafeInteger(cursor) || cursor < 0) throw new InputError('Invalid cursor');
    const results = await db.batch([
      db.prepare('SELECT revision FROM _revisions WHERE table_name=?').bind(input.table),
      db.prepare(`SELECT rowid AS _cursor, ${cfg.headers.map(q).join(',')} FROM ${q(cfg.name)} WHERE rowid>? ORDER BY rowid LIMIT 501`).bind(cursor),
    ]);
    const revision = results[0].results[0].revision;
    if (input.revision !== null && input.revision !== undefined && input.revision !== revision) {
      const error = new Error('REVISION_CONFLICT'); throw error;
    }
    const rows = results[1].results;
    const more = rows.length > 500;
    if (more) rows.pop();
    return { revision, headers: cfg.headers, cursor: more ? rows.at(-1)._cursor : null,
      rows: rows.map(row => Object.fromEntries(cfg.headers.map(h => [h, row[h]]))) };
  }
  if (input.op !== 'apply') throw new InputError('Unknown operation');
  if (typeof input.request_id !== 'string' || !/^[a-f0-9-]{36}$/.test(input.request_id)) throw new InputError('Invalid request ID');
  if (!Array.isArray(input.changes) || !input.changes.length || input.changes.length > Object.keys(TABLES).length) throw new InputError('Invalid changes');
  const prior = await db.prepare('SELECT result FROM _requests WHERE request_id=?').bind(input.request_id).first('result');
  if (prior) return JSON.parse(prior);
  const statements = [], seen = new Set(), revisions = {};
  const checks = input.checks || input.changes;
  if (!Array.isArray(checks) || checks.length > Object.keys(TABLES).length) throw new InputError('Invalid checks');
  for (const check of checks) {
    table(check.table);
    if (seen.has(check.table) || !Number.isSafeInteger(check.revision) || check.revision < 0) throw new InputError('Invalid revision check');
    seen.add(check.table);
    statements.push(db.prepare('INSERT INTO _revision_guard VALUES (?,?)').bind(check.table, check.revision));
  }
  const changed = new Set();
  for (const change of input.changes) {
    table(change.table);
    if (changed.has(change.table) || !checks.some(c => c.table === change.table && c.revision === change.revision)) throw new InputError('Invalid table revision');
    changed.add(change.table);
  }
  statements.push(db.prepare('DELETE FROM _revision_guard'));
  for (const change of input.changes) {
    const cfg = table(change.table);
    if (!Array.isArray(change.put) || !Array.isArray(change.delete)) throw new InputError('Invalid records');
    const keys = new Set();
    for (const row of change.put) {
      if (typeof row.key !== 'string' || !row.key || keys.has(row.key) || !Array.isArray(row.values)
        || row.values.length !== cfg.headers.length || row.values.some(v => typeof v !== 'string')) throw new InputError('Invalid record');
      keys.add(row.key);
      if (cfg.key && row.key !== row.values[cfg.headers.indexOf(cfg.key)].trim()) throw new InputError('Key mismatch');
    }
    if (change.delete.some(k => typeof k !== 'string' || !k)) throw new InputError('Invalid deletion keys');
    for (const chunk of chunks(change.delete)) {
      statements.push(db.prepare(`DELETE FROM ${q(cfg.name)} WHERE _row_key IN (SELECT value FROM json_each(?))`).bind(chunk));
    }
    for (const chunk of chunks(change.put)) {
      const columns = ['_row_key', ...cfg.headers].map(q).join(',');
      const values = ["json_extract(value,'$.key')", ...cfg.headers.map((_, i) => `json_extract(value,'$.values[${i}]')`)].join(',');
      const update = cfg.headers.map(h => `${q(h)}=excluded.${q(h)}`).join(',');
      statements.push(db.prepare(`INSERT INTO ${q(cfg.name)} (${columns}) SELECT ${values} FROM json_each(?) WHERE 1 ON CONFLICT(_row_key) DO UPDATE SET ${update}`).bind(chunk));
    }
    statements.push(db.prepare('UPDATE _revisions SET revision=revision+1 WHERE table_name=?').bind(change.table));
    revisions[change.table] = change.revision + 1;
  }
  const result = { ok: true, revisions };
  statements.push(db.prepare('INSERT INTO _requests(request_id,result) VALUES (?,?)').bind(input.request_id, JSON.stringify(result)));
  if (statements.length > MAX_STATEMENTS) throw new InputError('Operation too large; import fewer rows per operation');
  try {
    await db.batch(statements);
  } catch (error) {
    // Concurrent retry of the same request can reach the batch at the same time.
    const committed = await db.prepare('SELECT result FROM _requests WHERE request_id=?').bind(input.request_id).first('result');
    if (committed) return JSON.parse(committed);
    throw error;
  }
  return result;
}

export default {
  async fetch(request, env) {
    if (new URL(request.url).pathname !== '/v1/rpc') return reply({ error: 'Not found' }, 404);
    if (request.method !== 'POST') return reply({ error: 'Method not allowed' }, 405);
    if (!await authorized(request, env)) return reply({ error: 'Unauthorized' }, 401);
    if (!request.headers.get('Content-Type')?.startsWith('application/json')) return reply({ error: 'JSON required' }, 415);
    try {
      const text = await request.text();
      if (new TextEncoder().encode(text).length > MAX_BYTES) return reply({ error: 'Request too large' }, 413);
      const input = JSON.parse(text);
      if (!input || typeof input !== 'object' || Array.isArray(input)) throw new InputError('Invalid input');
      // Use the primary for read-after-write consistency; replicas are not enabled.
      const result = await rpc(input, env.DB);
      if (input.op === 'status') {
        result.environment = env.ENVIRONMENT || 'unconfigured';
        result.database_label = env.DATABASE_LABEL || 'unconfigured';
      }
      return reply(result);
    } catch (error) {
      if (String(error.message).includes('REVISION_CONFLICT')) return reply({ error: 'Data changed; refresh before saving' }, 409);
      if (error instanceof InputError || error instanceof SyntaxError) return reply({ error: error.message }, 400);
      // Never return SQL, credentials or stored record contents to the caller.
      return reply({ error: 'Database operation failed' }, 500);
    }
  },
};
