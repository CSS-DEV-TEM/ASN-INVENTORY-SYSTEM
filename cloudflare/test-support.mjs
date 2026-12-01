// Local test binding only. Production uses Cloudflare's env.DB.
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';

export function testDatabase() {
  const sqlite = new DatabaseSync(':memory:');
  sqlite.exec(readFileSync(new URL('./migrations/0001_initial.sql', import.meta.url), 'utf8'));
  const binding = {
    prepare(sql) {
      let values = [];
      const statement = {
        bind(...args) { values = args; return statement; },
        async first(column) {
          const row = sqlite.prepare(sql).get(...values);
          return row ? (column ? row[column] : row) : null;
        },
        execute() {
          const prepared = sqlite.prepare(sql);
          if (/^SELECT\b/i.test(sql)) return { results: prepared.all(...values), success: true };
          return { results: [], success: true, meta: prepared.run(...values) };
        },
      };
      return statement;
    },
    async batch(statements) {
      sqlite.exec('BEGIN');
      try {
        const result = statements.map(statement => statement.execute());
        sqlite.exec('COMMIT');
        return result;
      } catch (error) {
        sqlite.exec('ROLLBACK');
        throw error;
      }
    },
  };
  return { sqlite, binding };
}
