// Counts copies of the install prompt: one total per UTC day, and nothing about who copied it.
interface Env {
  ASSETS: { fetch(request: Request): Promise<Response> };
  DB: { prepare(sql: string): { run(): Promise<unknown> } };
}

const COUNT = `INSERT INTO copies (day, count) VALUES (date('now'), 1)
  ON CONFLICT (day) DO UPDATE SET count = count + 1`;

export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    if (new URL(request.url).pathname !== '/copied') return env.ASSETS.fetch(request);
    if (request.method !== 'POST') return new Response(null, { status: 405, headers: { Allow: 'POST' } });
    // Keeps out other sites and simple scripts. A script can still fake it.
    if (request.headers.get('Sec-Fetch-Site') !== 'same-origin') return new Response(null, { status: 403 });
    await env.DB.prepare(COUNT).run();
    return new Response(null, { status: 204 });
  },
};
