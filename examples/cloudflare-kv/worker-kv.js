/**
 * Magazyn JSON na Cloudflare KV — BEZ karty (plan Workers Free)
 *
 * API:
 *   PUT    /json/<klucz>   body: dowolny JSON      -> zapis
 *   GET    /json/<klucz>                            -> odczyt
 *   DELETE /json/<klucz>                            -> usuniecie
 *   GET    /json?prefix=users/                      -> lista kluczy
 *   GET    /health                                  -> status
 *
 * Bezpieczenstwo:
 *   Jesli ustawisz sekret AUTH_TOKEN (wrangler secret put AUTH_TOKEN),
 *   kazde zadanie musi miec naglowek: Authorization: Bearer <token>
 */

const PREFIX = "json/";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/health") {
      return Response.json({ ok: true, authRequired: Boolean(env.AUTH_TOKEN) });
    }

    // --- autoryzacja (jesli AUTH_TOKEN ustawiony) ---
    if (env.AUTH_TOKEN) {
      const auth = request.headers.get("Authorization") || "";
      if (auth !== `Bearer ${env.AUTH_TOKEN}`) {
        return Response.json({ error: "Unauthorized" }, { status: 401 });
      }
    }

    // --- lista kluczy: GET /json?prefix=users/ ---
    if (url.pathname === "/json" || url.pathname === "/json/") {
      if (request.method !== "GET") {
        return Response.json({ error: "Method not allowed" }, { status: 405 });
      }
      const prefix = url.searchParams.get("prefix") || "";
      const list = await env.JSON_STORE.list({ prefix: PREFIX + prefix, limit: 1000 });
      return Response.json({
        keys: list.keys.map((k) => ({ key: k.name.slice(PREFIX.length), size: undefined })),
        count: list.keys.length,
        truncated: !list.list_complete,
      });
    }

    // --- pojedynczy klucz: /json/<klucz> ---
    if (!url.pathname.startsWith("/json/")) {
      return Response.json({ error: "Nieznana sciezka. Uzyj /json/<klucz>" }, { status: 404 });
    }

    const key = PREFIX + decodeURIComponent(url.pathname.slice("/json/".length));
    if (key === PREFIX) {
      return Response.json({ error: "Podaj klucz, np. /json/users/123" }, { status: 400 });
    }

    switch (request.method) {
      case "PUT":
      case "POST": {
        let body;
        try {
          body = await request.json();
        } catch {
          return Response.json({ error: "Body musi byc poprawnym JSON-em" }, { status: 400 });
        }
        await env.JSON_STORE.put(key, JSON.stringify(body), {
          metadata: { updatedAt: new Date().toISOString() },
        });
        return Response.json({ ok: true, key: key.slice(PREFIX.length) });
      }

      case "GET": {
        // "json" => automatyczny JSON.parse po stronie KV
        const value = await env.JSON_STORE.get(key, "json");
        if (value === null) {
          return Response.json({ error: "Not found", key: key.slice(PREFIX.length) }, { status: 404 });
        }
        return Response.json(value);
      }

      case "DELETE": {
        await env.JSON_STORE.delete(key);
        return Response.json({ ok: true, deleted: key.slice(PREFIX.length) });
      }

      default:
        return Response.json({ error: "Method not allowed" }, { status: 405 });
    }
  },
};
