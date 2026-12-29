-- Game-day community features: where community picks lean on each matchup.
-- Read-only and aggregate only: returns counts per market and side, never who made a pick.
-- Banned accounts are left out. Purely additive (one new function).
create or replace function public.get_community_split(p_game_ids text[])
returns jsonb
language sql
stable
security invoker
set search_path = ''
as $$
  with ids as (
    select distinct x as game_id
    from unnest(coalesce(p_game_ids, '{}'::text[])) as x
    where x is not null and length(x) between 3 and 80
    limit 40
  ),
  counted as (
    select p.game_id, p.market, p.side, count(*)::integer as n
    from public.picks p
    join public.profiles pr on pr.user_id = p.user_id
    join ids on ids.game_id = p.game_id
    where not pr.is_banned
      and p.status <> 'void'
    group by p.game_id, p.market, p.side
  ),
  per_market as (
    select game_id, market,
      jsonb_build_object(
        'total', sum(n)::integer,
        'sides', jsonb_object_agg(side, n)
      ) as m
    from counted
    group by game_id, market
  ),
  per_game as (
    select game_id, jsonb_object_agg(market, m) as markets
    from per_market
    group by game_id
  )
  select coalesce(jsonb_object_agg(game_id, markets), '{}'::jsonb) from per_game;
$$;

comment on function public.get_community_split(text[]) is
  'Aggregate community pick counts per game, market and side. No user identities. Banned accounts excluded.';

revoke all on function public.get_community_split(text[]) from public;
grant execute on function public.get_community_split(text[]) to anon, authenticated;
