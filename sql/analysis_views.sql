-- DAWID: agregaty do analiz "wszystkie kraje" (materialized views, tylko odczyt).
-- Uruchom po sql/supabase_schema.sql, a potem po każdym loadzie mecze:
--   select public.refresh_analysis();
-- Widoki zawierają wyłącznie zagregowane liczby (bez pojedynczych meczów).

create or replace function public.season_of(d date) returns text
language sql immutable as $$
  select case when extract(month from d) >= 7
    then extract(year from d)::int || '/' || right((extract(year from d)::int + 1)::text, 2)
    else (extract(year from d)::int - 1)::text || '/' || right(extract(year from d)::int::text, 2)
  end
$$;

drop materialized view if exists public.agg_month;
drop materialized view if exists public.agg_league_season;
drop materialized view if exists public.agg_score;
drop materialized view if exists public.agg_ht;
drop materialized view if exists public.agg_time;
drop materialized view if exists public.agg_calib;
drop materialized view if exists public.agg_team;

-- Miesiąc (wszystkie kraje)
create materialized view public.agg_month as
select to_char(date_trunc('month', date), 'YYYY-MM') as month,
  count(*)::int as n,
  sum(ft_home + ft_away)::int as goals,
  count(*) filter (where ft_home = ft_away)::int as draws,
  count(*) filter (where ft_home > 0 and ft_away > 0)::int as btts,
  count(*) filter (where ft_home + ft_away > 2)::int as over25,
  count(*) filter (where ft_home > ft_away)::int as hw,
  count(*) filter (where ft_home < ft_away)::int as aw
from public.matches
where ft_home is not null and ft_away is not null
group by 1
with data;

-- Kraj x liga x sezon
create materialized view public.agg_league_season as
select country, league, public.season_of(date) as season,
  count(*)::int as n,
  sum(ft_home + ft_away)::int as goals,
  count(*) filter (where ft_home = ft_away)::int as draws,
  count(*) filter (where ft_home > 0 and ft_away > 0)::int as btts,
  count(*) filter (where ft_home + ft_away > 2)::int as over25,
  count(*) filter (where ft_home > ft_away)::int as hw,
  count(*) filter (where ft_home < ft_away)::int as aw
from public.matches
where ft_home is not null and ft_away is not null
group by 1, 2, 3
with data;

-- Rozkład wyników (ft_home, ft_away)
create materialized view public.agg_score as
select ft_home, ft_away, count(*)::int as n
from public.matches
where ft_home is not null and ft_away is not null
group by 1, 2
with data;

-- Prowadzenie do przerwy -> wynik końcowy
create materialized view public.agg_ht as
select
  case when ht_home > ht_away then '1' when ht_home < ht_away then '2' else 'X' end as ht_res,
  case when ft_home > ft_away then '1' when ft_home < ft_away then '2' else 'X' end as ft_res,
  count(*)::int as n
from public.matches
where ft_home is not null and ft_away is not null
  and ht_home is not null and ht_away is not null
group by 1, 2
with data;

-- Dzień tygodnia (0 = niedziela) x godzina rozpoczęcia z kickoff_time
create materialized view public.agg_time as
select extract(dow from date)::int as wd,
  nullif(substring(kickoff_time from '(\d{1,2}):\d{2}'), '')::int as hour,
  count(*)::int as n,
  sum(ft_home + ft_away)::int as goals
from public.matches
where ft_home is not null and ft_away is not null
group by 1, 2
with data;

-- Kalibracja: devig prawdopodobieństwo gospodarza (10 kubełków) vs. wygrane
create materialized view public.agg_calib as
select least(9, floor(p * 10))::int as bucket,
  count(*)::int as n,
  sum(p)::float8 as ps,
  count(*) filter (where ft_home > ft_away)::int as hw
from (
  select ft_home, ft_away,
    (1 / odds_home) / ((1 / odds_home) + (1 / odds_draw) + (1 / odds_away)) as p
  from public.matches
  where ft_home is not null and ft_away is not null
    and odds_home > 1 and odds_draw > 1 and odds_away > 1
) x
group by 1
with data;

-- Drużyna x liga (statystyki z obu stron: dom i wyjazd)
create materialized view public.agg_team as
with x as (
  select country, league, home as team, true as is_home, ft_home as f, ft_away as a
  from public.matches
  where ft_home is not null and ft_away is not null
  union all
  select country, league, away, false, ft_away, ft_home
  from public.matches
  where ft_home is not null and ft_away is not null
)
select country, league, team,
  count(*)::int as p,
  count(*) filter (where f > a)::int as w,
  count(*) filter (where f = a)::int as d,
  count(*) filter (where f < a)::int as l,
  sum(f)::int as gf,
  sum(a)::int as ga,
  count(*) filter (where is_home)::int as hp,
  count(*) filter (where is_home and f > a)::int as hw,
  count(*) filter (where not is_home)::int as ap,
  count(*) filter (where not is_home and f > a)::int as aw,
  count(*) filter (where f > 0 and a > 0)::int as btts
from x
group by 1, 2, 3
with data;


-- Drużyna x liga x sezon (tabele końcowe sezonu)
create materialized view public.agg_team_season as
with x as (
  select country, league, public.season_of(date) as season, home as team, true as is_home, ft_home as f, ft_away as a
  from public.matches
  where ft_home is not null and ft_away is not null
  union all
  select country, league, public.season_of(date), away, false, ft_away, ft_home
  from public.matches
  where ft_home is not null and ft_away is not null
)
select country, league, season, team,
  count(*)::int as p,
  count(*) filter (where f > a)::int as w,
  count(*) filter (where f = a)::int as d,
  count(*) filter (where f < a)::int as l,
  sum(f)::int as gf,
  sum(a)::int as ga,
  count(*) filter (where is_home)::int as hp,
  count(*) filter (where is_home and f > a)::int as hw,
  count(*) filter (where not is_home)::int as ap,
  count(*) filter (where not is_home and f > a)::int as aw,
  count(*) filter (where f > 0 and a > 0)::int as btts
from x
group by 1, 2, 3, 4
with data;

-- Uprawnienia: tylko odczyt agregatów dla kluczy publishable/authenticated.
do $$
declare v text;
begin
  foreach v in array array['agg_month', 'agg_league_season', 'agg_score', 'agg_ht', 'agg_time', 'agg_calib', 'agg_team', 'agg_team_season'] loop
    execute format('grant select on public.%I to anon, authenticated', v);
  end loop;
end $$;

-- Odświeżenie po loadzie (tylko service_role).
create or replace function public.refresh_analysis() returns void
language plpgsql security definer set search_path = public as $$
begin
  refresh materialized view public.agg_month;
  refresh materialized view public.agg_league_season;
  refresh materialized view public.agg_score;
  refresh materialized view public.agg_ht;
  refresh materialized view public.agg_time;
  refresh materialized view public.agg_calib;
  refresh materialized view public.agg_team;
  refresh materialized view public.agg_team_season;
end $$;

revoke execute on function public.refresh_analysis() from public, anon, authenticated;
grant execute on function public.refresh_analysis() to service_role;
