/**
 * Cloudflare Worker + binding R2 (BEZ kluczy S3)
 * Worker ma bezposredni dostep do bucketa przez env.JSON_BUCKET
 *
 * Uruchomienie:
 *   npx wrangler login
 *   npx wrangler r2 bucket create moje-jsony
 *   npx wrangler dev
 *
 * Test:
 *   curl -X PUT https://twoj-worker.workers.dev/users/123.json -d '{"imie":"Jan"}'
 *   curl https://twoj-worker.workers.dev/users/123.json
 */
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const key = url.pathname.slice(1); // np. "users/123.json"

    if (!key) {
      return Response.json({ error: "Podaj sciezke, np. /users/123.json" }, { status: 400 });
    }

    // ZAPIS: PUT /users/123.json  z body JSON
    if (request.method === "PUT") {
      const body = await request.json();
      await env.JSON_BUCKET.put(key, JSON.stringify(body, null, 2), {
        httpMetadata: { contentType: "application/json" },
      });
      return Response.json({ ok: true, key });
    }

    // ODCZYT: GET /users/123.json
    if (request.method === "GET") {
      const obj = await env.JSON_BUCKET.get(key);
      if (!obj) return new Response("Not found", { status: 404 });
      return new Response(obj.body, {
        headers: { "Content-Type": "application/json" },
      });
    }

    // LISTA: GET /?prefix=users/
    if (request.method === "GET" && url.searchParams.has("prefix")) {
      const prefix = url.searchParams.get("prefix");
      const listed = await env.JSON_BUCKET.list({ prefix });
      return Response.json(listed.objects.map((o) => o.key));
    }

    // USUWANIE: DELETE /users/123.json
    if (request.method === "DELETE") {
      await env.JSON_BUCKET.delete(key);
      return Response.json({ ok: true, deleted: key });
    }

    return new Response("Method not allowed", { status: 405 });
  },
};
