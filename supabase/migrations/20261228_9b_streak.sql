-- Streak, rebuilt: a daily board of questions, one live pick at a time, pick again as soon as it's final.
-- Monthly boards for the longest run and the most wins, with Russdex as the one to beat.
-- Run once in the Supabase SQL editor, after 20261228_9_chat.sql. Safe to run twice.

do $$ begin
  if to_regclass('private.game_messages') is null then raise exception 'Run 20261228_9_chat.sql first, then this file.'; end if;
end $$;

-- 1. Questions and picks --------------------------------------------------------------------------------------------------------
create table if not exists private.streak_props (
  id bigint generated always as identity primary key,
  game_id text not null references public.games(game_id) on delete cascade,
  day date not null, sport text not null, market text not null check (market in ('moneyline', 'spread', 'total')),
  away text not null, home text not null,
  line numeric,                          -- spread from the away team's side, or the total. Set once someone has picked it.
  pa numeric not null, pb numeric not null,      -- the books' chance: a is away or over, b is home or under
  ma numeric, mb numeric,                        -- Russdex's chance
  status text not null default 'open' check (status in ('open', 'final', 'void')), winner text check (winner in ('a', 'b')),
  unique (game_id, market)
);
create index if not exists idx_streak_props_day on private.streak_props (day);
create table if not exists private.streak_entries (      -- user_id is empty for Russdex
  id bigint generated always as identity primary key,
  user_id uuid references public.profiles(user_id) on delete cascade,
  prop_id bigint not null references private.streak_props(id) on delete cascade,
  side text not null check (side in ('a', 'b')), picked_at timestamptz not null default now(),
  result text check (result in ('won', 'lost', 'void'))
);
create unique index if not exists idx_streak_entries_one_live on private.streak_entries (coalesce(user_id, '00000000-0000-0000-0000-000000000000'::uuid)) where result is null;
create index if not exists idx_streak_entries_user on private.streak_entries (user_id, id);
create index if not exists idx_streak_entries_prop on private.streak_entries (prop_id);
alter table private.streak_props enable row level security; alter table private.streak_entries enable row level security;
revoke all on private.streak_props, private.streak_entries from public, anon, authenticated;

-- 2. The sync writes the board, grades it, and plays Russdex's hand ----------------------------------------------------------------
create or replace function private.update_streak()
returns void language plpgsql security definer set search_path = '' as $$
declare
  v_today date := private.et_day(now());
  v_hour integer := extract(hour from now() at time zone 'America/New_York');
begin
  -- One good question per game (two for the NFL), all close to even by the books. Half-point lines only, so nothing ends in a tie.
  insert into private.streak_props (game_id, day, sport, market, away, home, line, pa, pb, ma, mb)
  select game_id, v_today, sport, market, away_abbr, home_abbr, line, fa / (fa + fb), fb / (fa + fb), ma, mb from (
    select z.*, row_number() over (partition by z.sport order by z.n, abs(z.fa - z.fb), z.start_utc, z.game_id) as k,
      (select count(*) from private.streak_props q where q.sport = z.sport and q.day = v_today) as have
    from (
      select g.game_id, g.sport, g.away_abbr, g.home_abbr, g.start_utc, a.market, a.line, a.fair as fa, b.fair as fb, a.model as ma, b.model as mb,
        row_number() over (partition by g.game_id order by case when a.market = 'moneyline' then 0 when (a.market = 'spread') = (hashtext(g.game_id) % 2 = 0) then 1 else 2 end) as n
      from public.games g
      join private.market_refs a on a.game_id = g.game_id and ((a.market in ('moneyline', 'spread') and a.side = g.away_abbr) or (a.market = 'total' and a.side = 'over'))
      join private.market_refs b on b.game_id = g.game_id and b.market = a.market and b.side = case when a.market = 'total' then 'under' else g.home_abbr end
      where g.status = 'scheduled' and g.away_abbr <> g.home_abbr and g.sport in ('nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb', 'soccer')
        and private.et_day(g.start_utc) = v_today and g.start_utc > now() + interval '20 minutes' and (v_hour >= 8 or g.start_utc < now() + interval '3 hours')
        and not exists (select 1 from private.streak_props q where q.game_id = g.game_id)
        and case when a.market = 'moneyline' then g.sport <> 'soccer' and a.fair / (a.fair + b.fair) between 0.38 and 0.62
          else a.line is not null and abs(a.line * 2) % 2 = 1 and a.fair / (a.fair + b.fair) between 0.42 and 0.58 end
    ) z where z.n <= case when z.sport = 'nfl' then 2 else 1 end
  ) x where k + have <= case sport when 'nfl' then 32 when 'ncaaf' then 8 when 'soccer' then 4 else 5 end
  on conflict (game_id, market) do nothing;

  -- Until someone picks it, a question follows the market. After that the line stays put for everyone.
  update private.streak_props q set line = a.line, pa = a.fair / (a.fair + b.fair), pb = b.fair / (a.fair + b.fair), ma = a.model, mb = b.model
  from public.games g, private.market_refs a, private.market_refs b
  where q.status = 'open' and g.game_id = q.game_id and g.status = 'scheduled' and g.start_utc > now()
    and a.game_id = q.game_id and a.market = q.market and a.side = case when q.market = 'total' then 'over' else q.away end
    and b.game_id = q.game_id and b.market = q.market and b.side = case when q.market = 'total' then 'under' else q.home end
    and (q.market = 'moneyline' or abs(a.line * 2) % 2 = 1)
    and not exists (select 1 from private.streak_entries e where e.prop_id = q.id);

  with res as (
    select q.id, case when gr.game_id is null or gr.is_void then null
      else private.grade_side(q.sport, q.market, case when q.market = 'total' then 'over' else q.away end, q.line, q.away, q.home, gr.away_score, gr.home_score) end as r
    from private.streak_props q join public.games g on g.game_id = q.game_id left join public.game_results gr on gr.game_id = q.game_id
    where q.status = 'open' and (gr.game_id is not null or g.status in ('canceled', 'postponed') or g.start_utc < now() - interval '3 days')
  )
  update private.streak_props q set status = case when res.r in ('won', 'lost') then 'final' else 'void' end, winner = case res.r when 'won' then 'a' when 'lost' then 'b' end from res where q.id = res.id;
  update private.streak_entries e set result = case when q.status = 'void' then 'void' when q.winner = e.side then 'won' else 'lost' end
  from private.streak_props q where q.id = e.prop_id and e.result is null and q.status <> 'open';

  -- Russdex plays by the same rules: one at a time, its most confident side among games starting in the next few hours.
  if v_hour >= 8 and not exists (select 1 from private.streak_entries e where e.user_id is null and e.result is null) then
    insert into private.streak_entries (user_id, prop_id, side)
    select null, q.id, case when q.ma >= q.mb then 'a' else 'b' end from private.streak_props q join public.games g on g.game_id = q.game_id
    where q.status = 'open' and q.ma is not null and q.mb is not null and g.status = 'scheduled' and g.start_utc > now() and g.start_utc < now() + interval '5 hours'
    order by greatest(q.ma, q.mb) desc, q.id limit 1;
  end if;
end;
$$;

-- 3. Streaks. A void changes nothing. The current run carries over; the monthly ones start fresh on the 1st. ---------------------------
create or replace function private.streak_table()
returns table (user_id uuid, cur bigint, best_all bigint, best_month bigint, wins_month bigint, losses_month bigint)
language sql stable security definer set search_path = '' as $$
  with e as (
    select x.user_id, x.id, x.result = 'won' as won, q.day >= date_trunc('month', private.et_day(now()))::date as this_month
    from private.streak_entries x join private.streak_props q on q.id = x.prop_id where x.result in ('won', 'lost')
  ), r as (select e.*, count(*) filter (where not e.won) over (partition by e.user_id order by e.id) as run from e),
  t as (select r.user_id, r.run, count(*) filter (where r.won) as n, count(*) filter (where r.won and r.this_month) as m, count(*) filter (where not r.won and r.this_month) as l from r group by 1, 2)
  select t.user_id, (array_agg(t.n order by t.run desc))[1], max(t.n), max(t.m), sum(t.m)::bigint, sum(t.l)::bigint from t group by 1;
$$;
-- Same shape as before, for the weekly recap.
create or replace function private.streak_rows()
returns table (user_id uuid, cur bigint, best bigint) language sql stable security definer set search_path = '' as $$ select t.user_id, t.cur, t.best_all from private.streak_table() t $$;

create or replace function private.streak_board(p_kind text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select coalesce(jsonb_agg(z.j order by z.v desc, z.tie desc, z.name), '[]'::jsonb) from (
    select case p_kind when 'cur' then t.cur when 'wins' then t.wins_month else t.best_month end as v, case p_kind when 'wins' then -t.losses_month else t.wins_month end as tie, coalesce(p.username, '') as name,
      jsonb_build_object('rx', t.user_id is null, 'user_id', t.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge,
        'n', case p_kind when 'cur' then t.cur when 'wins' then t.wins_month else t.best_month end, 'w', t.wins_month, 'l', t.losses_month) as j
    from private.streak_table() t left join public.profiles p on p.user_id = t.user_id where t.user_id is null or not p.is_banned
    order by 1 desc, 2 desc, 3 limit 25) z where z.v > 0;
$$;

create or replace function private.streak_player(p_user uuid)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('cur', coalesce(t.cur, 0), 'best', coalesce(t.best_all, 0), 'month', coalesce(t.best_month, 0), 'w', coalesce(t.wins_month, 0), 'l', coalesce(t.losses_month, 0),
    'last', (select coalesce(jsonb_agg(y.result order by y.id), '[]'::jsonb) from (select e.id, e.result from private.streak_entries e where e.user_id is not distinct from p_user and e.result in ('won', 'lost') order by e.id desc limit 10) y),
    'live', (select jsonb_build_object('prop', e.prop_id, 'side', e.side) from private.streak_entries e where e.user_id is not distinct from p_user and e.result is null))
  from (select 1) o left join private.streak_table() t on t.user_id is not distinct from p_user;
$$;

create or replace function public.get_streak()
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := auth.uid(); v_today date := private.et_day(now());
begin
  return jsonb_build_object('month', to_char(v_today, 'FMMonth'), 'me', case when v_uid is not null then private.streak_player(v_uid) end, 'rx', private.streak_player(null),
    'props', (select coalesce(jsonb_agg(jsonb_build_object('id', q.id, 'game', q.game_id, 'sport', q.sport, 'away', q.away, 'home', q.home, 'start', g.start_utc, 'live', g.status = 'live', 'market', q.market, 'line', q.line,
        'pa', round(q.pa, 3), 'pb', round(q.pb, 3), 'rx', case when q.ma > q.mb then 'a' when q.mb > q.ma then 'b' end, 'status', q.status, 'winner', q.winner,
        'open', q.status = 'open' and g.status = 'scheduled' and g.start_utc > now(), 'mine', m.side, 'result', m.result,
        'crowd', case when m.side is not null or g.start_utc <= now() then (select jsonb_build_object('a', count(*) filter (where e.side = 'a'), 'b', count(*) filter (where e.side = 'b')) from private.streak_entries e where e.prop_id = q.id and e.user_id is not null) end)
      order by g.start_utc, q.id), '[]'::jsonb)
      from private.streak_props q join public.games g on g.game_id = q.game_id
      left join lateral (select e.side, e.result from private.streak_entries e where e.prop_id = q.id and e.user_id = v_uid order by e.id desc limit 1) m on true
      where q.day = v_today or m.side is not null and m.result is null),
    'boards', jsonb_build_object('month', private.streak_board('month'), 'cur', private.streak_board('cur'), 'wins', private.streak_board('wins')));
end;
$$;

-- p_side 'a', 'b', or empty to take back a pick that hasn't started.
drop function if exists public.pick_streak(text, text);
create or replace function public.pick_streak(p_prop bigint, p_side text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_ok boolean;
begin
  perform 1 from public.profiles where user_id = v_uid for update;      -- one tap at a time per person
  if exists (select 1 from private.streak_entries e join private.streak_props q on q.id = e.prop_id join public.games g on g.game_id = q.game_id
      where e.user_id = v_uid and e.result is null and (q.status <> 'open' or g.status <> 'scheduled' or g.start_utc <= now())) then
    raise exception 'GAME_STARTED: Your pick is in play. You can pick again when it''s final.';
  end if;
  if coalesce(p_side, '') not in ('', 'a', 'b') then raise exception 'INVALID_PICK: Pick one of the two sides.'; end if;
  select q.status = 'open' and g.status = 'scheduled' and g.start_utc > now() into v_ok from private.streak_props q join public.games g on g.game_id = q.game_id where q.id = p_prop;
  if coalesce(p_side, '') <> '' and v_ok is not true then raise exception 'GAME_STARTED: That one has started. Pick another.'; end if;
  delete from private.streak_entries e where e.user_id = v_uid and e.result is null;
  if coalesce(p_side, '') <> '' then insert into private.streak_entries (user_id, prop_id, side) values (v_uid, p_prop, p_side); end if;
  return true;
end;
$$;

-- 4. The lobby, groups and sync, now using the new Streak ------------------------------------------------------------------------------
create or replace function public.get_games()
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_today date := private.et_day(now());
  v_week date := private.et_week(private.et_day(now()));
  v_board jsonb := private.board(private.et_week(private.et_day(now())), 'all', null);
begin
  return jsonb_build_object(
    'day', v_today, 'week', v_week,
    'games', (select coalesce(jsonb_agg(jsonb_build_object('id', c.game_id, 'sport', c.sport, 'away', c.away, 'home', c.home, 'start', g.start_utc, 'live', g.status = 'live',
        'pa', round(c.pa, 3), 'ph', round(c.ph, 3), 'pts_a', private.contest_points(c.pa), 'pts_h', private.contest_points(c.ph), 'rx', c.rx_side, 'status', c.status, 'winner', c.winner,
        'open', c.status = 'open' and g.status = 'scheduled' and g.start_utc > now(), 'streak', false, 'mine', m.side,
        'crowd', case when m.side is not null or g.start_utc <= now() then (select jsonb_build_object('a', count(*) filter (where p.side = c.away), 'h', count(*) filter (where p.side = c.home)) from private.contest_picks p where p.game_id = c.game_id) end)
      order by g.start_utc, c.game_id), '[]'::jsonb)
      from private.contest_games c join public.games g on g.game_id = c.game_id left join private.contest_picks m on m.game_id = c.game_id and m.user_id = v_uid
      where c.day = v_today or (c.day = v_today - 1 and c.status = 'open')),
    'streak', jsonb_build_object('today', null, 'rx_today', null, 'top', '[]'::jsonb,      -- the three empty ones keep pages opened before this update working
      'me', (select jsonb_build_object('cur', t.cur, 'best', t.best_all, 'month', t.best_month) from private.streak_table() t where t.user_id = v_uid),
      'rx', (select jsonb_build_object('cur', t.cur, 'best', t.best_all, 'month', t.best_month) from private.streak_table() t where t.user_id is null),
      'open', (select count(*) from private.streak_props q join public.games g on g.game_id = q.game_id where q.status = 'open' and g.status = 'scheduled' and g.start_utc > now()),
      'live', exists (select 1 from private.streak_entries e where e.user_id = v_uid and e.result is null)),
    'board', (select coalesce(jsonb_agg(b order by n), '[]'::jsonb) from jsonb_array_elements(v_board) with ordinality t(b, n) where n <= 10 or (b->>'rx')::boolean or b->>'user_id' = v_uid::text),
    'players', jsonb_array_length(v_board) - 1,
    'groups', (select coalesce(jsonb_agg(jsonb_build_object('id', g.id, 'name', g.name, 'sport', g.sport, 'survivor', g.survivor_start is not null,
        'members', (select count(*) from private.group_members x where x.group_id = g.id)) order by g.created_at), '[]'::jsonb)
      from private.groups g join private.group_members m on m.group_id = g.id where m.user_id = v_uid),
    'rivals', (select coalesce(jsonb_agg(jsonb_build_object('user_id', p.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge) order by p.username), '[]'::jsonb)
      from (select f.followed_id from public.follows f where f.follower_id = v_uid order by f.created_at desc limit 10) f join public.profiles p on p.user_id = f.followed_id where not p.is_banned)
  );
end;
$$;

create or replace function public.get_group(p_group uuid)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v private.groups%rowtype; v_week date := private.et_week(private.et_day(now())); v_from date;
begin
  if not exists (select 1 from private.group_members m where m.group_id = p_group and m.user_id = v_uid) then raise exception 'GROUP_NOT_FOUND: You are not in that group.'; end if;
  select * into v from private.groups where id = p_group;
  v_from := private.et_week(private.et_day(v.created_at));
  return jsonb_build_object('id', v.id, 'name', v.name, 'code', v.code, 'sport', v.sport, 'owner', private.group_owner(p_group), 'week', v_week, 'survivor', v.survivor_start is not null, 'pool_start', v.survivor_start,
    'board', private.board(v_week, v.sport, p_group), 'last', private.board(v_week - 7, v.sport, p_group), 'all', private.board(null, v.sport, p_group, v_from),
    'streaks', (select jsonb_agg(jsonb_build_object('rx', w.user_id is null, 'user_id', w.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'cur', coalesce(t.cur, 0), 'month', coalesce(t.best_month, 0), 'wins', coalesce(t.wins_month, 0))
        order by coalesce(t.best_month, 0) desc, coalesce(t.cur, 0) desc, w.user_id is null, p.username)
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
$$;

create or replace function private.update_contests()
returns void language plpgsql security definer set search_path = '' as $$
declare
  v_today date := private.et_day(now());
  v_hour integer := extract(hour from now() at time zone 'America/New_York');
  v_group record;
begin
  delete from private.groups g where not exists (select 1 from private.group_members m where m.group_id = g.id);
  -- Today's set: every NFL game, and the closest few of each other sport by the books' odds.
  insert into private.contest_games (game_id, sport, day, week, away, home, pa, ph, ma, mh)
  select game_id, sport, v_today, private.et_week(v_today), away_abbr, home_abbr, fa / (fa + fh), fh / (fa + fh), ma, mh from (
    select g.game_id, g.sport, g.away_abbr, g.home_abbr, a.fair as fa, h.fair as fh, a.model as ma, h.model as mh,
      row_number() over (partition by g.sport order by abs(a.fair - h.fair), g.start_utc, g.game_id) as n,
      (select count(*) from private.contest_games c where c.sport = g.sport and c.day = v_today) as have
    from public.games g
    join private.market_refs a on a.game_id = g.game_id and a.market = 'moneyline' and a.side = g.away_abbr
    join private.market_refs h on h.game_id = g.game_id and h.market = 'moneyline' and h.side = g.home_abbr
    where g.sport in ('nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb') and g.status = 'scheduled' and g.away_abbr <> g.home_abbr
      and private.et_day(g.start_utc) = v_today and g.start_utc > now() + interval '20 minutes' and (v_hour >= 8 or g.start_utc < now() + interval '3 hours')
      and not exists (select 1 from private.contest_games c where c.game_id = g.game_id)
  ) x where n + have <= case sport when 'nfl' then 16 when 'ncaaf' then 8 else 4 end
  on conflict (game_id) do nothing;

  -- Odds and Russdex's side follow the market until the start, the same for everyone.
  update private.contest_games c set pa = a.fair / (a.fair + h.fair), ph = h.fair / (a.fair + h.fair), ma = a.model, mh = h.model
  from public.games g, private.market_refs a, private.market_refs h
  where c.status = 'open' and g.game_id = c.game_id and g.status = 'scheduled' and g.start_utc > now()
    and a.game_id = c.game_id and a.market = 'moneyline' and a.side = c.away and h.game_id = c.game_id and h.market = 'moneyline' and h.side = c.home;
  update private.contest_games c
  set rx_side = case when coalesce(ma, pa) * private.contest_points(pa) >= coalesce(mh, ph) * private.contest_points(ph) then away else home end
  from public.games g where c.status = 'open' and g.game_id = c.game_id and (c.rx_side is null or (g.status = 'scheduled' and g.start_utc > now()));

  begin      -- on its own, so trouble in Streak can't hold up pick'em or survivor
    perform private.update_streak();
  exception when others then
    raise warning 'Streak update failed: %', sqlerrm;
  end;

  update private.contest_games c set
    status = case when gr.game_id is null or gr.is_void or gr.away_score is null or gr.home_score is null or gr.away_score = gr.home_score then 'void' else 'final' end,
    winner = case when gr.is_void or gr.away_score is null or gr.home_score is null then null when gr.away_score > gr.home_score then c.away when gr.home_score > gr.away_score then c.home end
  from public.games g left join public.game_results gr on gr.game_id = g.game_id
  where c.status = 'open' and g.game_id = c.game_id and (gr.game_id is not null or g.status in ('canceled', 'postponed') or g.start_utc < now() - interval '3 days');

  update private.survivor_picks s set result = case when gr.game_id is null or gr.is_void or gr.away_score is null or gr.home_score is null or gr.away_score = gr.home_score then 'push'
    when (gr.away_score > gr.home_score) = (s.side = g.away_abbr) then 'won' else 'lost' end
  from public.games g left join public.game_results gr on gr.game_id = g.game_id
  where s.result is null and g.game_id = s.game_id and (gr.game_id is not null or g.status in ('canceled', 'postponed') or g.start_utc < now() - interval '3 days');

  -- Russdex in each survivor pool: a strong favorite when one shows up, or the best left by Sunday.
  if v_hour >= 8 then
    for v_group in select g.id, g.sport from private.groups g where g.survivor_start <= v_today
      and not exists (select 1 from private.survivor_picks s where s.group_id = g.id and s.user_id is null and s.week = private.et_week(v_today))
    loop
      if private.survivor_in(v_group.id, null) is null then
        insert into private.survivor_picks (group_id, user_id, week, game_id, sport, side)
        select v_group.id, null, private.et_week(v_today), g.game_id, g.sport, r.side
        from public.games g join private.market_refs r on r.game_id = g.game_id and r.market = 'moneyline' and r.side in (g.away_abbr, g.home_abbr)
        where g.status = 'scheduled' and g.start_utc > now() and private.et_day(g.start_utc) = v_today and g.sport in ('nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb')
          and (v_group.sport = 'all' or g.sport = v_group.sport) and r.model is not null
          and (r.model >= 0.7 or extract(isodow from v_today) in (7, 1))
          and not exists (select 1 from private.survivor_picks u where u.group_id = v_group.id and u.user_id is null and u.sport = g.sport and u.side = r.side)
        order by r.model desc, g.game_id limit 1
        on conflict do nothing;
      end if;
    end loop;
  end if;
end;
$$;

-- The first version's tables go away once empty.
do $$ begin
  if to_regclass('private.streak_picks') is not null then
    if not exists (select 1 from private.streak_picks) then drop table private.streak_picks; end if;
  end if;
  if to_regclass('private.rx_streak') is not null then drop table private.rx_streak; end if;
end $$;

do $$ declare f text; begin
  foreach f in array array['private.update_streak()', 'private.update_contests()', 'private.streak_table()', 'private.streak_rows()', 'private.streak_board(text)', 'private.streak_player(uuid)', 'public.get_streak()', 'public.pick_streak(bigint,text)', 'public.get_games()', 'public.get_group(uuid)'] loop
    execute 'revoke all on function ' || f || ' from public, anon, authenticated';
    if f like 'public.%' then execute 'grant execute on function ' || f || ' to authenticated'; end if;
  end loop;
end $$;
grant execute on function public.get_games() to anon;
grant execute on function public.get_streak() to anon;

select private.update_contests();
notify pgrst, 'reload schema';
