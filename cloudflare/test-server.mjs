// Disposable in-memory integration server. Never deploy this entrypoint.
import http from 'node:http';
import worker from './worker.mjs';
import { testDatabase } from './test-support.mjs';

const { binding } = testDatabase();
const server = http.createServer(async (req, res) => {
  try {
    const buffers = [];
    for await (const part of req) buffers.push(part);
    const result = await worker.fetch(new Request('http://127.0.0.1' + req.url, {
      method: req.method, headers: req.headers, body: Buffer.concat(buffers),
    }), { DB: binding, API_TOKEN: process.env.GRN_D1_API_TOKEN,
      ENVIRONMENT: 'test', DATABASE_LABEL: 'local-memory-test' });
    res.writeHead(result.status, Object.fromEntries(result.headers));
    res.end(await result.text());
  } catch {
    res.writeHead(500); res.end('{}');
  }
});
server.listen(0, '127.0.0.1', () => console.log(server.address().port));
