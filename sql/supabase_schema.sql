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

-- ---------------------------------------------------------------------------
-- Warstwa kursów z momentem zapisu (odblokowuje devig, EV i CLV)
-- ---------------------------------------------------------------------------
create table if not exists public.odds (
  id bigint generated always as identity primary key,
  country text not null,
  match_id text not null,
  date date not null,
  book text not null,                     -- stabilny identyfikator bukmachera
  market text not null default '1x2',
  home_odds numeric not null,
  draw_odds numeric,
  away_odds numeric not null,
  fetched_at timestamptz not null,        -- moment zapisu kursu (proweniencja)
  is_closing boolean not null default false,
  source_sha256 text,
  updated_at timestamptz not null default now()
);

create unique index if not exists odds_unique_snapshot
  on public.odds (country, match_id, book, market, fetched_at, is_closing);
create index if not exists odds_country_date_idx
  on public.odds (country, date desc);
create index if not exists odds_match_idx
  on public.odds (country, match_id);

-- ---------------------------------------------------------------------------
-- Predykcje walk-forward (zapisane przed kickoffem, bez wycieku danych)
-- ---------------------------------------------------------------------------
create table if not exists public.predictions (
  id bigint generated always as identity primary key,
  country text not null,
  match_id text not null,
  date date not null,
  model text not null default 'poisson_dc',
  version text not null default 'v2',
  prediction_at timestamptz not null,
  kickoff timestamptz,
  p_home numeric not null,
  p_draw numeric not null,
  p_away numeric not null,
  odds_home numeric,
  odds_draw numeric,
  odds_away numeric,
  odds_closing_home numeric,
  odds_closing_draw numeric,
  odds_closing_away numeric,
  result_1x2 text,                        -- '1' / 'X' / '2', NULL przed meczem
  lambda_home numeric,
  lambda_away numeric,
  rho numeric,
  created_at timestamptz not null default now(),
  constraint predictions_prediction_before_kickoff
    check (kickoff is null or prediction_at < kickoff)
);

create unique index if not exists predictions_unique
  on public.predictions (country, match_id, model, version, prediction_at);
create index if not exists predictions_country_date_idx
  on public.predictions (country, date desc);

-- ---------------------------------------------------------------------------
-- Rejestr zakładów (ledger) — flat 1u jako baza, opcjonalnie CLV
-- ---------------------------------------------------------------------------
create table if not exists public.bet_ledger (
  id bigint generated always as identity primary key,
  date date not null,
  country text not null,
  match_id text not null,
  market text not null,
  selection text not null,
  odds numeric not null,
  odds_closing numeric,
  p_model numeric not null,
  p_devig numeric not null,
  p_devig_closing numeric,
  ev numeric,
  clv numeric,
  stake numeric not null default 1,
  outcome integer not null check (outcome in (0, 1)),
  strategy text not null default 'flat1u',
  prediction_at timestamptz,
  placed_at timestamptz not null default now()
);

create unique index if not exists bet_ledger_unique
  on public.bet_ledger (country, match_id, market, selection, strategy);
create index if not exists bet_ledger_date_idx
  on public.bet_ledger (date desc);

-- ---------------------------------------------------------------------------
-- Kanoniczny słownik drużyn (stabilne aliasy dla H2H i beniaminków)
-- ---------------------------------------------------------------------------
create table if not exists public.team_aliases (
  country text not null,
  alias text not null,
  canonical text not null,
  primary key (country, alias)
);

-- Widok katalogu lig dla panelu (zamiast wklejonego w HTML katalogu statycznego)
create or replace view public.league_catalog as
select country, league,
       count(*)::int as played,
       min(date) as first_date,
       max(date) as last_date,
       count(*) filter (where odds_home is not null)::int as with_odds
from public.matches
where ft_home is not null and ft_away is not null
group by country, league;

-- RLS: klucz publishable ma wyłącznie odczyt wszystkich tabel pochodnych.
do $$
declare
  t text;
begin
  foreach t in array array['odds', 'predictions', 'bet_ledger', 'team_aliases'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('drop policy if exists "public read %I" on public.%I', t, t);
    execute format('create policy "public read %I" on public.%I for select to anon, authenticated using (true)', t, t);
    execute format('grant select on public.%I to anon', t);
  end loop;
  grant select on public.league_catalog to anon;
end $$;
