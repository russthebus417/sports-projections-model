-- One leaderboard for the free games: everyone in the community and Russdex, by week, month or all time.
-- Run once in the Supabase SQL editor, after 20261228_9b_streak.sql. Safe to run twice.

do $$ begin
  if to_regclass('private.streak_entries') is null then raise exception 'Run 20261228_9b_streak.sql first, then this file.'; end if;
end $$;

-- p_game: 'all' (points from both), 'pickem' (points) or 'streak' (longest run in the period).
-- A Streak win counts 20 points in the overall table, the same as an even game in Pick'em.
create or replace function public.get_game_leaders(p_game text default 'all', p_period text default 'week')
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_today date := private.et_day(now());
  v_from date := case p_period when 'week' then private.et_week(private.et_day(now())) when 'month' then date_trunc('month', private.et_day(now()))::date else date '2000-01-01' end;
  v_game text := case when p_game in ('pickem', 'streak') then p_game else 'all' end;
begin
  return (
    with raw as (      -- every settled answer; an empty user_id is Russdex
      select s.user_id, s.won, s.points as pts, 'pickem' as game, 0::bigint as id from private.contest_scores s join private.contest_games c on c.game_id = s.game_id where c.day >= v_from and v_game <> 'streak'
      union all
      select e.user_id, e.result = 'won', case when e.result = 'won' then 20 else 0 end, 'streak', e.id from private.streak_entries e join private.streak_props q on q.id = e.prop_id where e.result in ('won', 'lost') and q.day >= v_from and v_game <> 'pickem'
    ), runs as (
      select z.user_id, max(z.n) as best from (
        select r.user_id, r.k, count(*) filter (where r.won) as n from (select x.user_id, x.won, count(*) filter (where not x.won) over (partition by x.user_id order by x.id) as k from raw x where x.game = 'streak') r group by 1, 2) z group by 1
    ), tot as (
      select r.user_id, count(*) filter (where r.won) as w, count(*) filter (where not r.won) as l, sum(r.pts) as pts from raw r
      left join public.profiles p on p.user_id = r.user_id where r.user_id is null or not p.is_banned group by 1
    ), ranked as (
      select t.*, coalesce(u.best, 0) as best, case when v_game = 'streak' then coalesce(u.best, 0) else t.pts end as n,
        rank() over (order by case when v_game = 'streak' then coalesce(u.best, 0) else t.pts end desc, t.w desc, t.l) as pos
      from tot t left join runs u on u.user_id is not distinct from t.user_id
    )
    select jsonb_build_object('game', v_game, 'players', count(*) filter (where r.user_id is not null),
      'rows', coalesce(jsonb_agg(jsonb_build_object('rx', r.user_id is null, 'user_id', r.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge, 'n', r.n, 'w', r.w, 'l', r.l, 'pos', r.pos)
        order by r.pos, p.username nulls last) filter (where r.pos <= 50 or r.user_id is null or r.user_id = v_uid), '[]'::jsonb),
      'me', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id = v_uid), 0), 'l', coalesce(sum(r.l) filter (where r.user_id = v_uid), 0)),
      'others', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id is not null and r.user_id is distinct from v_uid), 0), 'l', coalesce(sum(r.l) filter (where r.user_id is not null and r.user_id is distinct from v_uid), 0),
        'people', count(*) filter (where r.user_id is not null and r.user_id is distinct from v_uid)),
      'rx', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id is null), 0), 'l', coalesce(sum(r.l) filter (where r.user_id is null), 0)))
    from ranked r left join public.profiles p on p.user_id = r.user_id);
end;
$$;
revoke all on function public.get_game_leaders(text, text) from public;
grant execute on function public.get_game_leaders(text, text) to anon, authenticated;

notify pgrst, 'reload schema';
