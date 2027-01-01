// Konfiguracja strony DAWID (Supabase) — JEDYNE miejsce na klucz publishable.
// Klucz publishable (sb_publishable_...) jest publiczny z zalozenia i bezpieczny
// na publicznej stronie: chroni go polityka RLS tylko-odczyt
// (sql/supabase_schema.sql). NIE wklejaj tu klucza secret (sb_secret_...) —
// on zyje wylacznie w GitHub Secrets (loader) i nigdy nie trafia na strone.
window.DAWID_SUPABASE_URL = "https://rrcyiegvacmmvzzkzeex.supabase.co";
window.DAWID_SUPABASE_ANON_KEY = "sb_publishable_pyJSYxs-k_U0e6utNtAVpQ_FoZPKGjv"; // <-- WKLEJ TUTAJ swoj sb_publishable_...
