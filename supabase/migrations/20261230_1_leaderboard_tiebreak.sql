-- Apply when this pull request is merged, together with the matching frontend.
-- Leaderboard ties: higher win percentage (pushes excluded), then more wins.
-- Ranking only; no stored picks, grades, permissions or model data change.
begin;
set local lock_timeout = '5s';

CREATE OR REPLACE FUNCTION private.award_weekly_crown(p_week date)
 RETURNS boolean
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare v_week date := private.cw_week(p_week); v_top record;
begin
  if v_week + 7 > private.et_day(now()) then return false; end if;          -- the week isn't over
  if exists (select 1 from private.weekly_crowns c where c.week_start = v_week) then return false; end if;
  select p.user_id, pr.username, round(coalesce(sum(p.net_units), 0), 2) net, count(*) filter (where p.status = 'won') w,
         count(*) filter (where p.status = 'lost') l, count(*) filter (where p.status = 'push') pu, count(*) n
    into v_top
  from public.picks p join public.profiles pr on pr.user_id = p.user_id join public.games g on g.game_id = p.game_id
  where not pr.is_banned and p.status in ('won', 'lost', 'push') and not p.custom
    and private.cw_week(private.et_day(g.start_utc)) = v_week
  group by p.user_id, pr.username
  having count(*) >= 10
  order by 3 desc, coalesce((count(*) filter (where p.status = 'won'))::numeric / nullif((count(*) filter (where p.status = 'won')) + (count(*) filter (where p.status = 'lost')), 0), 0) desc, 4 desc, pr.username
  limit 1;
  if not found then return false; end if;
  insert into private.weekly_crowns (week_start, user_id, username, net_units, wins, losses, pushes, graded)
  values (v_week, v_top.user_id, v_top.username, v_top.net, v_top.w, v_top.l, v_top.pu, v_top.n)
  on conflict (week_start) do nothing;
  return true;
end;
$function$;

CREATE OR REPLACE FUNCTION private.board(p_week date, p_sport text, p_group uuid, p_from date DEFAULT NULL::date)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
  with s as (
    select x.user_id, sum(x.points) as pts, count(*) filter (where x.won) as w, count(*) filter (where not x.won) as l
    from private.contest_scores x
    where (p_week is null or x.week = p_week) and (p_from is null or x.week >= p_from) and (p_sport = 'all' or x.sport = p_sport) group by 1
  ), who as (
    select null::uuid as user_id
    union all select m.user_id from private.group_members m where m.group_id = p_group
    union all select s.user_id from s where p_group is null and s.user_id is not null
  )
  select coalesce(jsonb_agg(jsonb_build_object('rx', w.user_id is null, 'user_id', w.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge,
    'points', coalesce(s.pts, 0), 'w', coalesce(s.w, 0), 'l', coalesce(s.l, 0)) order by coalesce(s.pts, 0) desc, coalesce((coalesce(s.w, 0))::numeric / nullif((coalesce(s.w, 0)) + (coalesce(s.l, 0)), 0), 0) desc, coalesce(s.w, 0) desc, p.username), '[]'::jsonb)
  from who w left join s on s.user_id is not distinct from w.user_id left join public.profiles p on p.user_id = w.user_id
  where w.user_id is null or not p.is_banned;
$function$;

CREATE OR REPLACE FUNCTION private.close_season(p_season date)
 RETURNS integer
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare v_next date := (p_season + interval '1 month')::date; v_n integer := 0;
begin
  if v_next > private.et_day(now()) then return 0; end if;
  if exists (select 1 from private.season_results r where r.season = p_season) then return 0; end if;
  insert into private.season_divisions (season, user_id, division)
  select p_season, pr.user_id, 1 from public.profiles pr on conflict do nothing;

  with s as (select * from private.season_standings(p_season)),
  sized as (
    select s.*, count(*) filter (where s.graded >= 5) over (partition by s.division) as eligible,
      row_number() over (partition by s.division order by s.graded >= 5 desc, s.place, s.net_units desc, s.wins desc, s.user_id) as pos
    from s
  ), moved as (
    select z.*, case
      when z.graded < 5 then 0
      when z.division < 4 and z.pos <= greatest(1, floor(z.eligible * 0.25)) then 1
      when z.division > 1 and z.eligible >= 4 and z.pos > z.eligible - greatest(1, floor(z.eligible * 0.25))
        and z.pos > greatest(1, floor(z.eligible * 0.25)) then -1
      else 0 end as mv
    from sized z
  )
  insert into private.season_results (season, user_id, division, place, net_units, graded, movement, next_division)
  select p_season, m.user_id, m.division, case when m.graded >= 5 then m.pos::integer end, m.net_units, m.graded, m.mv,
    greatest(1, least(4, m.division + m.mv))
  from moved m;
  get diagnostics v_n = row_count;

  insert into private.season_divisions (season, user_id, division)
  select v_next, r.user_id, r.next_division from private.season_results r where r.season = p_season
  on conflict (season, user_id) do nothing;
  return v_n;
end;
$function$;

CREATE OR REPLACE FUNCTION private.season_standings(p_season date)
 RETURNS TABLE(user_id uuid, division smallint, net_units numeric, graded integer, wins integer, place integer)
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
  with stats as (
    select p.user_id, round(coalesce(sum(p.net_units), 0), 2) net, count(*)::integer n, count(*) filter (where p.status = 'won')::integer w, count(*) filter (where p.status = 'lost')::integer l
    from public.picks p join public.games g on g.game_id = p.game_id
    where p.status in ('won', 'lost', 'push') and not p.custom and private.cw_month(private.et_day(g.start_utc)) = p_season
    group by p.user_id
  ), members as (
    select pr.user_id, coalesce(sd.division, 1)::smallint division
    from public.profiles pr left join private.season_divisions sd on sd.user_id = pr.user_id and sd.season = p_season
    where not pr.is_banned
  )
  select m.user_id, m.division, coalesce(s.net, 0), coalesce(s.n, 0), coalesce(s.w, 0),
    (rank() over (partition by m.division order by coalesce(s.n, 0) >= 5 desc, coalesce(s.net, 0) desc, coalesce((coalesce(s.w, 0))::numeric / nullif((coalesce(s.w, 0)) + (coalesce(s.l, 0)), 0), 0) desc, coalesce(s.w, 0) desc))::integer
  from members m left join stats s on s.user_id = m.user_id
$function$;

CREATE OR REPLACE FUNCTION private.streak_board(p_kind text)
 RETURNS jsonb
 LANGUAGE sql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
  select coalesce(jsonb_agg(z.j order by z.v desc, z.tie desc, z.win_tie desc, z.name), '[]'::jsonb) from (
    select case p_kind when 'cur' then t.cur when 'wins' then t.wins_month else t.best_month end as v, coalesce((t.wins_month)::numeric / nullif((t.wins_month) + (t.losses_month), 0), 0) as tie, t.wins_month as win_tie, coalesce(p.username, '') as name,
      jsonb_build_object('rx', t.user_id is null, 'user_id', t.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge,
        'n', case p_kind when 'cur' then t.cur when 'wins' then t.wins_month else t.best_month end, 'w', t.wins_month, 'l', t.losses_month) as j
    from private.streak_table() t left join public.profiles p on p.user_id = t.user_id where t.user_id is null or not p.is_banned
    order by 1 desc, 2 desc, 3 desc, 4 limit 25) z where z.v > 0;
$function$;

CREATE OR REPLACE FUNCTION public.get_game_leaders(p_game text DEFAULT 'all'::text, p_period text DEFAULT 'week'::text)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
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
        rank() over (order by case when v_game = 'streak' then coalesce(u.best, 0) else t.pts end desc, coalesce((t.w)::numeric / nullif((t.w) + (t.l), 0), 0) desc, t.w desc) as pos
      from tot t left join runs u on u.user_id is not distinct from t.user_id
    )
    select jsonb_build_object('tiebreak', true, 'game', v_game, 'players', count(*) filter (where r.user_id is not null),
      'rows', coalesce(jsonb_agg(jsonb_build_object('rx', r.user_id is null, 'user_id', r.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge, 'n', r.n, 'w', r.w, 'l', r.l, 'pos', r.pos)
        order by r.pos, p.username nulls last) filter (where r.pos <= 50 or r.user_id is null or r.user_id = v_uid), '[]'::jsonb),
      'me', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id = v_uid), 0), 'l', coalesce(sum(r.l) filter (where r.user_id = v_uid), 0)),
      'others', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id is not null and r.user_id is distinct from v_uid), 0), 'l', coalesce(sum(r.l) filter (where r.user_id is not null and r.user_id is distinct from v_uid), 0),
        'people', count(*) filter (where r.user_id is not null and r.user_id is distinct from v_uid)),
      'rx', jsonb_build_object('w', coalesce(sum(r.w) filter (where r.user_id is null), 0), 'l', coalesce(sum(r.l) filter (where r.user_id is null), 0)))
    from ranked r left join public.profiles p on p.user_id = r.user_id);
end;
$function$;

CREATE OR REPLACE FUNCTION public.get_group(p_group uuid)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare v_uid uuid := private.player(); v private.groups%rowtype; v_week date := private.et_week(private.et_day(now())); v_from date;
begin
  if not exists (select 1 from private.group_members m where m.group_id = p_group and m.user_id = v_uid) then raise exception 'GROUP_NOT_FOUND: You are not in that group.'; end if;
  select * into v from private.groups where id = p_group;
  v_from := private.et_week(private.et_day(v.created_at));
  return jsonb_build_object('id', v.id, 'name', v.name, 'code', v.code, 'sport', v.sport, 'owner', private.group_owner(p_group), 'week', v_week, 'survivor', v.survivor_start is not null, 'pool_start', v.survivor_start,
    'board', private.board(v_week, v.sport, p_group), 'last', private.board(v_week - 7, v.sport, p_group), 'all', private.board(null, v.sport, p_group, v_from),
    'streaks', (select jsonb_agg(jsonb_build_object('rx', w.user_id is null, 'user_id', w.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'cur', coalesce(t.cur, 0), 'month', coalesce(t.best_month, 0), 'wins', coalesce(t.wins_month, 0), 'w', coalesce(t.wins_month, 0), 'l', coalesce(t.losses_month, 0))
        order by coalesce(t.best_month, 0) desc, coalesce((coalesce(t.wins_month, 0))::numeric / nullif((coalesce(t.wins_month, 0)) + (coalesce(t.losses_month, 0)), 0), 0) desc, coalesce(t.wins_month, 0) desc, w.user_id is null, p.username)
      from (select null::uuid as user_id union all select m.user_id from private.group_members m where m.group_id = p_group) w
      left join private.streak_table() t on t.user_id is not distinct from w.user_id left join public.profiles p on p.user_id = w.user_id where w.user_id is null or not p.is_banned),
    'pool', case when v.survivor_start is not null then (
      select jsonb_agg(jsonb_build_object('rx', w.user_id is null, 'user_id', w.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'out', w.out_week,
        'late', w.user_id is not null and private.et_week(private.et_day(w.joined_at)) > v.survivor_start,
        'picks', (select coalesce(jsonb_agg(jsonb_build_object('week', s.week, 'sport', s.sport, 'result', s.result, 'side', case when w.user_id is not distinct from v_uid or g.start_utc <= now() then s.side end, 'locked', g.start_utc <= now()) order by s.week), '[]'::jsonb)
          from private.survivor_picks s join public.games g on g.game_id = s.game_id where s.group_id = p_group and s.user_id is not distinct from w.user_id))
        order by w.out_week desc nulls first, w.user_id is null, p.username)
      from (select null::uuid as user_id, null::timestamptz as joined_at, private.survivor_in(p_group, null) as out_week
        union all select m.user_id, m.joined_at, private.survivor_in(p_group, m.user_id) from private.group_members m where m.group_id = p_group) w
      left join public.profiles p on p.user_id = w.user_id where w.user_id is null or not p.is_banned) end,
    'choices', case when v.survivor_start <= v_week then (
      select coalesce(jsonb_agg(z order by (z->>'p')::numeric desc), '[]'::jsonb) from (
        select jsonb_build_object('game', g.game_id, 'sport', g.sport, 'side', r.side, 'vs', case when r.side = g.away_abbr then g.home_abbr else g.away_abbr end, 'at', r.side = g.away_abbr, 'start', g.start_utc, 'p', round(r.fair, 3), 'rx', round(r.model, 3)) as z
        from public.games g join private.market_refs r on r.game_id = g.game_id and r.market = 'moneyline' and r.side in (g.away_abbr, g.home_abbr)
        where g.status = 'scheduled' and g.start_utc > now() and private.et_week(private.et_day(g.start_utc)) = v_week and g.sport in ('nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb') and (v.sport = 'all' or g.sport = v.sport)
          and not exists (select 1 from private.survivor_picks u where u.group_id = p_group and u.user_id = v_uid and u.sport = g.sport and u.side = r.side and u.week <> v_week)
        order by r.fair desc limit 80) q) end);
end;
$function$;

CREATE OR REPLACE FUNCTION public.get_leaderboard(p_period text DEFAULT 'week'::text, p_limit integer DEFAULT 50)
 RETURNS TABLE(user_id uuid, username text, avatar_version bigint, wins bigint, losses bigint, pushes bigint, graded_count bigint, net_units numeric, follower_count bigint)
 LANGUAGE sql
 STABLE
 SET search_path TO ''
AS $function$
  select p.user_id, pr.username, pr.avatar_version, count(*) filter (where p.status = 'won'), count(*) filter (where p.status = 'lost'), count(*) filter (where p.status = 'push'),
    count(*), round(coalesce(sum(p.net_units), 0), 2), (select count(*) from public.follows f where f.followed_id = p.user_id)
  from public.picks p join public.profiles pr on pr.user_id = p.user_id
  where not pr.is_banned and p.status in ('won', 'lost', 'push') and not p.custom
    and (p_period = 'all' or (p_period = 'week' and p.graded_at >= now() - interval '7 days'))
  group by p.user_id, pr.username, pr.avatar_version
  having count(*) >= 10
  order by 8 desc, coalesce((count(*) filter (where p.status = 'won'))::numeric / nullif((count(*) filter (where p.status = 'won')) + (count(*) filter (where p.status = 'lost')), 0), 0) desc,
    count(*) filter (where p.status = 'won') desc, pr.username
  limit greatest(1, least(coalesce(p_limit, 50), 100));
$function$;

CREATE OR REPLACE FUNCTION public.get_recap(p_username text, p_back integer DEFAULT 0)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare v public.profiles%rowtype; v_week date := private.et_week(private.et_day(now())) - 7 * greatest(0, least(coalesce(p_back, 0), 12)); v_board jsonb;
begin
  select * into v from public.profiles p where p.username_lower = lower(coalesce(p_username, '')) and not p.is_banned;
  if not found then return null; end if;
  v_board := private.board(v_week, 'all', null);
  return (with k as (select p.*, g.away_abbr, g.home_abbr from public.picks p join public.games g on g.game_id = p.game_id where p.user_id = v.user_id and p.status in ('won', 'lost', 'push') and private.et_week(private.et_day(g.start_utc)) = v_week)
    select jsonb_build_object('username', v.username, 'week', v_week,
      'picks', (select jsonb_build_object('w', count(*) filter (where status = 'won'), 'l', count(*) filter (where status = 'lost'), 'p', count(*) filter (where status = 'push'), 'units', round(coalesce(sum(net_units), 0), 2),
          'expected', round(coalesce(sum(market_prob) filter (where status <> 'push'), 0), 1), 'rx_n', count(*) filter (where rx_status in ('won', 'lost', 'push')),
          'rx_units', round(coalesce(sum(rx_units) filter (where rx_status in ('won', 'lost', 'push')), 0), 2), 'you_units', round(coalesce(sum(net_units) filter (where rx_status in ('won', 'lost', 'push')), 0), 2)) from k),
      'best', (select jsonb_build_object('market', market, 'side', side, 'line', line, 'price', price, 'units', net_units, 'away', away_abbr, 'home', home_abbr) from k where status = 'won' order by net_units desc, price desc limit 1),
      'pickem', (select b || jsonb_build_object('rank', n) from (select b, rank() over (order by (b->>'points')::int desc, coalesce(((b->>'w')::bigint)::numeric / nullif(((b->>'w')::bigint) + ((b->>'l')::bigint), 0), 0) desc, (b->>'w')::bigint desc) as n from jsonb_array_elements(v_board) b where not (b->>'rx')::boolean) z where b->>'user_id' = v.user_id::text),
      'players', jsonb_array_length(v_board) - 1, 'rx', (select b from jsonb_array_elements(v_board) b where (b->>'rx')::boolean),
      'streak', (select jsonb_build_object('cur', r.cur, 'best', r.best) from private.streak_rows() r where r.user_id = v.user_id)));
end;
$function$;

CREATE OR REPLACE FUNCTION public.get_season_ladder(p_division integer DEFAULT NULL::integer)
 RETURNS jsonb
 LANGUAGE plpgsql
 STABLE SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare v_season date := private.cw_month(private.et_day(now())); v_div smallint; v_uid uuid := auth.uid();
begin
  select coalesce(sd.division, 1) into v_div from public.profiles pr left join private.season_divisions sd on sd.user_id = pr.user_id and sd.season = v_season
    where pr.user_id = v_uid;
  v_div := coalesce(p_division, v_div, 1);
  if v_div not between 1 and 4 then v_div := 1; end if;
  return jsonb_build_object(
    'season', v_season, 'division', v_div, 'division_name', private.cw_division_name(v_div), 'ends', (v_season + interval '1 month')::date,
    'my_division', (select coalesce(sd.division, 1) from public.profiles pr left join private.season_divisions sd on sd.user_id = pr.user_id and sd.season = v_season where pr.user_id = v_uid),
    'rows', (select coalesce(jsonb_agg(jsonb_build_object('place', case when s.graded >= 5 then s.place end, 'user_id', s.user_id, 'username', pr.username,
                'avatar_version', pr.avatar_version, 'net_units', s.net_units, 'graded', s.graded, 'wins', s.wins,
                'losses', (select count(*) from public.picks lp join public.games lg on lg.game_id = lp.game_id
                           where lp.user_id = s.user_id and lp.status = 'lost' and not lp.custom
                             and private.cw_month(private.et_day(lg.start_utc)) = v_season),
                'zone', case when s.graded < 5 then 'none'
                             when s.division < 4 and s.place <= greatest(1, floor(cnt.eligible * 0.25)) then 'up'
                             when s.division > 1 and cnt.eligible >= 4 and s.place > cnt.eligible - greatest(1, floor(cnt.eligible * 0.25))
                               and s.place > greatest(1, floor(cnt.eligible * 0.25)) then 'down'
                             else 'stay' end) order by s.graded >= 5 desc, s.place, pr.username), '[]'::jsonb)
             from private.season_standings(v_season) s join public.profiles pr on pr.user_id = s.user_id
             cross join lateral (select count(*) filter (where t.graded >= 5) as eligible from private.season_standings(v_season) t where t.division = v_div) cnt
             where s.division = v_div),
    'last', (select jsonb_build_object('season', r.season, 'division', r.division, 'movement', r.movement, 'next_division', r.next_division, 'place', r.place)
             from private.season_results r where r.user_id = v_uid order by r.season desc limit 1));
end;
$function$;

commit;
