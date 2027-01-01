-- DAWID: baza meczów w Supabase (Postgres) pod stronę na GitHub Pages.
-- Jak użyć: Supabase Dashboard -> SQL Editor -> New query -> wklej całą treść
-- tego pliku -> Run. Można bezpiecznie uruchomić ponownie (idempotentne).
--
-- Tabela jest celowo "chuda": tylko pola pojedynczego meczu potrzebne do
-- wyświetlania i zapytań na żywo (~915 tys. wierszy mieści się w darmowym
-- planie 500 MB). Pełne archiwum JSON (cele, kursy per bookmaker itd.)
-- pozostaje w Tigris Storage.

create table if not exists public.matches (
  id bigint generated always as identity primary key,
  country text not null,                  -- slug kraju, np. 'poland'
  match_id text not null,                 -- kanoniczne id z normalized/v1 ('źródło:id')
  date date not null,
  league text not null default '',
  home text not null,
  away text not null,
  ht_home integer,
  ht_away integer,
  ft_home integer,                        -- NULL dla meczów nierozegranych
  ft_away integer,
  played boolean not null default true,   -- false, gdy brak wyniku FT
  kickoff_time text,
  odds_home numeric,                      -- be_odds (rynek), nullable
  odds_draw numeric,
  odds_away numeric,
  updated_at timestamptz not null default now()
);

-- Klucz upsertu loadera (na tym indeksie działa on_conflict=country,match_id).
create unique index if not exists matches_country_match_id_uq
  on public.matches (country, match_id);

create index if not exists matches_country_date_idx
  on public.matches (country, date desc);
create index if not exists matches_date_idx
  on public.matches (date desc);
create index if not exists matches_country_league_idx
  on public.matches (country, league);

-- Bezpieczeństwo: RLS włączone + polityka tylko-odczyt dla klucza anon
-- (klucz anon jest publiczny z założenia — chroni go właśnie RLS; strona na
-- GitHub Pages używa go wyłącznie do SELECT-ów). Zapis wchodzi tylko przez
-- klucz service_role (loader w CI), który omija RLS.
alter table public.matches enable row level security;

drop policy if exists "public read matches" on public.matches;
create policy "public read matches"
  on public.matches
  for select
  to anon, authenticated
  using (true);

-- Uprawnienia tabelowe dla roli anon (klucz publishable): Postgres sprawdza
-- GRANT-y przed RLS, bez tego odczyt zwraca permission denied.
grant select on public.matches to anon;

-- Migracja istniejącej tabeli (ta sama sekcja na dole pliku działa też przy
-- ponownym uruchomieniu całego pliku na już istniejącej bazie):
alter table public.matches alter column ft_home drop not null;
alter table public.matches alter column ft_away drop not null;
alter table public.matches add column if not exists played boolean not null default true;
