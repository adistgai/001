/**
 * Cloudflare KV jako magazyn JSON (BEZ karty - plan Workers Free)
 *
 * Przygotowanie:
 *   npx wrangler login
 *   npx wrangler kv namespace create JSON_STORE   -> skopiuj id do wrangler.toml
 *   npx wrangler dev
 *
 * Test:
 *   curl -X PUT http://localhost:8787/users/123 -d '{"imie":"Jan"}'
 *   curl http://localhost:8787/users/123
 */
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1); // np. "users/123"

    if (!key) {
      return Response.json(
        { error: "Podaj klucz, np. /users/123" },
        { status: 400 }
      );
    }

    // ZAPIS: PUT /users/123  z body JSON
    if (request.method === "PUT") {
      const body = await request.json();
      await env.JSON_STORE.put(key, JSON.stringify(body));
      return Response.json({ ok: true, key });
    }

    // ODCZYT: GET /users/123  ("json" = automatyczny JSON.parse)
    if (request.method === "GET") {
      const val = await env.JSON_STORE.get(key, "json");
      if (!val) return new Response("Not found", { status: 404 });
      return Response.json(val);
    }

    // USUWANIE: DELETE /users/123
    if (request.method === "DELETE") {
      await env.JSON_STORE.delete(key);
      return Response.json({ ok: true, deleted: key });
    }

    return new Response("Method not allowed", { status: 405 });
  },
};
