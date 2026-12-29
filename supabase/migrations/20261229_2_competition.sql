-- Competitive community: head-to-head duels, weekly crowns, a monthly season ladder, and Bad Beat of the Week.
-- Additive only. No existing table, function, policy or job is changed.
-- Everything new lives in the private schema (not exposed by the Data API). The site reads and writes only through the RPCs below.
-- A separate pg_cron job (no secrets) expires, grades and awards every 10 minutes.

begin;

-- 1. Weeks run Monday to Sunday, Eastern time. (private.et_week is the Tuesday-to-Monday week used by survivor pools.)
create or replace function private.cw_week(p date) returns date language sql immutable set search_path = '' as $$
  select p - (extract(isodow from p)::int - 1)
$$;
create or replace function private.cw_month(p date) returns date language sql immutable set search_path = '' as $$
  select date_trunc('month', p::timestamp)::date
$$;

-- 2. Tables ---------------------------------------------------------------------------------------------------------------
create table if not exists private.duels (
  id uuid primary key default gen_random_uuid(),
  challenger_id uuid not null references public.profiles(user_id) on delete cascade,
  opponent_id uuid not null references public.profiles(user_id) on delete cascade,
  slate_day date not null,
  status text not null default 'pending' check (status in ('pending', 'active', 'declined', 'expired', 'canceled', 'done')),
  expires_at timestamptz not null,          -- the first game of that day's slate
  winner_id uuid references public.profiles(user_id) on delete set null,
  outcome text check (outcome in ('challenger', 'opponent', 'draw', 'void')),
  created_at timestamptz not null default now(),
  responded_at timestamptz,
  finished_at timestamptz,
  check (challenger_id <> opponent_id)
);
create index if not exists idx_duels_challenger on private.duels (challenger_id, created_at desc);
create index if not exists idx_duels_opponent on private.duels (opponent_id, created_at desc);
create index if not exists idx_duels_open on private.duels (status) where status in ('pending', 'active');

create table if not exists private.duel_picks (
  id uuid primary key default gen_random_uuid(),
  duel_id uuid not null references private.duels(id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  game_id text not null references public.games(game_id) on delete restrict,
  sport text not null,
  market text not null check (market in ('moneyline', 'spread', 'total')),
  side text not null,
  line numeric,
  price integer not null check (price <= -100 or price >= 100),
  book text not null,
  status text not null default 'pending' check (status in ('pending', 'won', 'lost', 'push', 'void')),
  net_units numeric(10, 4),
  created_at timestamptz not null default now(),
  unique (duel_id, user_id, game_id)
);
create index if not exists idx_duel_picks_game on private.duel_picks (game_id);

create table if not exists private.weekly_crowns (
  week_start date primary key,
  user_id uuid references public.profiles(user_id) on delete set null,
  username text not null,                  -- the name at the time, kept for history
  net_units numeric not null,
  wins integer not null,
  losses integer not null,
  pushes integer not null,
  graded integer not null,
  awarded_at timestamptz not null default now()
);
create index if not exists idx_weekly_crowns_user on private.weekly_crowns (user_id);

create table if not exists private.season_divisions (
  season date not null,                    -- first day of the month, Eastern time
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  division smallint not null check (division between 1 and 4),
  primary key (season, user_id)
);
create index if not exists idx_season_divisions_user on private.season_divisions (user_id);

create table if not exists private.season_results (
  season date not null,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  division smallint not null,
  place integer,
  net_units numeric not null default 0,
  graded integer not null default 0,
  movement smallint not null default 0,    -- 1 promoted, -1 relegated, 0 stayed
  next_division smallint not null,
  primary key (season, user_id)
);

create table if not exists private.bad_beats (
  pick_id uuid primary key references public.picks(id) on delete cascade,
  week_start date not null,
  margin numeric not null,                 -- how close the loss was, in points
  label text not null,
  found_at timestamptz not null default now()
);
create index if not exists idx_bad_beats_week on private.bad_beats (week_start);

create table if not exists private.bad_beat_votes (
  pick_id uuid not null references private.bad_beats(pick_id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (pick_id, user_id)
);
create index if not exists idx_bad_beat_votes_user on private.bad_beat_votes (user_id);

create table if not exists private.bad_beat_crowns (
  week_start date primary key,
  pick_id uuid references public.picks(id) on delete set null,
  votes integer not null,
  awarded_at timestamptz not null default now()
);

alter table private.duels enable row level security;
alter table private.duel_picks enable row level security;
alter table private.weekly_crowns enable row level security;
alter table private.season_divisions enable row level security;
alter table private.season_results enable row level security;
alter table private.bad_beats enable row level security;
alter table private.bad_beat_votes enable row level security;
alter table private.bad_beat_crowns enable row level security;
revoke all on private.duels, private.duel_picks, private.weekly_crowns, private.season_divisions, private.season_results,
  private.bad_beats, private.bad_beat_votes, private.bad_beat_crowns from public, anon, authenticated;

-- 3. Helpers --------------------------------------------------------------------------------------------------------------
create or replace function private.cw_name(p_uid uuid) returns text language sql stable security definer set search_path = '' as $$
  select p.username from public.profiles p where p.user_id = p_uid and not p.is_banned
$$;

-- The crown holder: the winner of the latest awarded week, unless that account is gone or banned.
create or replace function private.cw_holder() returns uuid language sql stable security definer set search_path = '' as $$
  select c.user_id from private.weekly_crowns c join public.profiles p on p.user_id = c.user_id and not p.is_banned
  order by c.week_start desc limit 1
$$;

create or replace function private.cw_division_name(p smallint) returns text language sql immutable set search_path = '' as $$
  select case p when 4 then 'Diamond' when 3 then 'Gold' when 2 then 'Silver' else 'Bronze' end
$$;

-- Open duels a person is part of.
create or replace function private.duel_open_count(p_uid uuid) returns integer language sql stable security definer set search_path = '' as $$
  select count(*)::integer from private.duels d where (d.challenger_id = p_uid or d.opponent_id = p_uid) and d.status in ('pending', 'active')
$$;

-- Expire unanswered challenges once the slate's first game starts, and cancel duels where someone was banned or left.
create or replace function private.duel_housekeeping() returns void language plpgsql security definer set search_path = '' as $$
begin
  update private.duels d set status = 'expired', finished_at = now()
  where d.status = 'pending' and d.expires_at <= now();
  update private.duels d set status = 'canceled', finished_at = now()
  where d.status in ('pending', 'active') and exists (
    select 1 from public.profiles p where p.user_id in (d.challenger_id, d.opponent_id) and p.is_banned);
end;
$$;

-- Grade duel picks with the same rules as community picks, at one unit each.
create or replace function private.grade_duel_picks() returns integer language plpgsql security definer set search_path = '' as $$
declare v_n integer;
begin
  update private.duel_picks dp
  set status = x.new_status,
      net_units = private.price_units(x.new_status, dp.price)
  from (
    select dp.id, case when gr.is_void or g.status in ('canceled', 'postponed') then 'void'
      else private.grade_side(dp.sport, dp.market, dp.side, dp.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) end as new_status
    from private.duel_picks dp
    join private.duels d on d.id = dp.duel_id and d.status = 'active'
    join public.games g on g.game_id = dp.game_id
    left join public.game_results gr on gr.game_id = dp.game_id
    where dp.status = 'pending' and (gr.game_id is not null or g.status in ('canceled', 'postponed'))
  ) x
  where dp.id = x.id and x.new_status is not null;
  get diagnostics v_n = row_count;
  return v_n;
end;
$$;

-- Settle active duels once every pick is graded and neither side can still add a pick.
create or replace function private.settle_duels() returns integer language plpgsql security definer set search_path = '' as $$
declare r record; v_n integer := 0; a record; b record; v_outcome text; v_open_slate boolean;
begin
  for r in select * from private.duels d where d.status = 'active' for update loop
    if exists (select 1 from private.duel_picks p where p.duel_id = r.id and p.status = 'pending') then continue; end if;
    select exists (select 1 from public.games g where private.et_day(g.start_utc) = r.slate_day and g.status = 'scheduled' and g.start_utc > now()) into v_open_slate;
    if v_open_slate and (
        (select count(*) from private.duel_picks p where p.duel_id = r.id and p.user_id = r.challenger_id) < 3
        or (select count(*) from private.duel_picks p where p.duel_id = r.id and p.user_id = r.opponent_id) < 3) then
      continue;   -- someone can still lock in picks on games that haven't started
    end if;
    select count(*) filter (where status = 'won') w, coalesce(sum(net_units), 0) u, count(*) n into a
      from private.duel_picks p where p.duel_id = r.id and p.user_id = r.challenger_id;
    select count(*) filter (where status = 'won') w, coalesce(sum(net_units), 0) u, count(*) n into b
      from private.duel_picks p where p.duel_id = r.id and p.user_id = r.opponent_id;
    if a.n = 0 and b.n = 0 then v_outcome := 'void';
    elsif a.n = 0 then v_outcome := 'opponent';
    elsif b.n = 0 then v_outcome := 'challenger';
    elsif a.w <> b.w then v_outcome := case when a.w > b.w then 'challenger' else 'opponent' end;
    elsif a.u <> b.u then v_outcome := case when a.u > b.u then 'challenger' else 'opponent' end;
    else v_outcome := 'draw';
    end if;
    update private.duels set status = 'done', outcome = v_outcome, finished_at = now(),
      winner_id = case v_outcome when 'challenger' then r.challenger_id when 'opponent' then r.opponent_id end
    where id = r.id;
    v_n := v_n + 1;
  end loop;
  return v_n;
end;
$$;

-- Weekly leaderboard for one Monday-to-Sunday week, same rules as get_leaderboard: graded, standard lines, not banned, at least 10 picks.
create or replace function private.award_weekly_crown(p_week date) returns boolean language plpgsql security definer set search_path = '' as $$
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
  order by 3 desc, 4 desc, 7 desc, pr.username
  limit 1;
  if not found then return false; end if;
  insert into private.weekly_crowns (week_start, user_id, username, net_units, wins, losses, pushes, graded)
  values (v_week, v_top.user_id, v_top.username, v_top.net, v_top.w, v_top.l, v_top.pu, v_top.n)
  on conflict (week_start) do nothing;
  return true;
end;
$$;

-- Season ladder. Everyone starts in Bronze. At the end of a month, the top of each division moves up and the bottom moves down.
create or replace function private.season_standings(p_season date)
returns table (user_id uuid, division smallint, net_units numeric, graded integer, wins integer, place integer)
language sql stable security definer set search_path = '' as $$
  with stats as (
    select p.user_id, round(coalesce(sum(p.net_units), 0), 2) net, count(*)::integer n, count(*) filter (where p.status = 'won')::integer w
    from public.picks p join public.games g on g.game_id = p.game_id
    where p.status in ('won', 'lost', 'push') and not p.custom and private.cw_month(private.et_day(g.start_utc)) = p_season
    group by p.user_id
  ), members as (
    select pr.user_id, coalesce(sd.division, 1)::smallint division
    from public.profiles pr left join private.season_divisions sd on sd.user_id = pr.user_id and sd.season = p_season
    where not pr.is_banned
  )
  select m.user_id, m.division, coalesce(s.net, 0), coalesce(s.n, 0), coalesce(s.w, 0),
    (rank() over (partition by m.division order by coalesce(s.n, 0) >= 5 desc, coalesce(s.net, 0) desc, coalesce(s.w, 0) desc))::integer
  from members m left join stats s on s.user_id = m.user_id
$$;

create or replace function private.close_season(p_season date) returns integer language plpgsql security definer set search_path = '' as $$
declare v_next date := (p_season + interval '1 month')::date; v_n integer := 0;
begin
  if v_next > private.et_day(now()) then return 0; end if;
  if exists (select 1 from private.season_results r where r.season = p_season) then return 0; end if;
  insert into private.season_divisions (season, user_id, division)
  select p_season, pr.user_id, 1 from public.profiles pr on conflict do nothing;

  with s as (select * from private.season_standings(p_season)),
  sized as (
    select s.*, count(*) filter (where s.graded >= 5) over (partition by s.division) as eligible,
      row_number() over (partition by s.division order by s.graded >= 5 desc, s.net_units desc, s.wins desc, s.user_id) as pos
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
$$;

-- How close a losing pick came, in points. Null when it isn't a narrow loss.
create or replace function private.bad_beat_margin(p_sport text, p_market text, p_side text, p_line numeric, p_away text, p_home text, p_away_score integer, p_home_score integer)
returns numeric language sql immutable set search_path = '' as $$
  select case
    when p_away_score is null or p_home_score is null then null
    when p_market in ('spread', 'total') and p_line is not null then
      case when m.miss > 0 and m.miss <= 1 then m.miss end
    when p_market = 'moneyline' and p_sport <> 'ufc' then
      case when m.gap > 0 and m.gap <= case when p_sport in ('nfl', 'ncaaf') then 8 when p_sport in ('nba', 'ncaab', 'wnba') then 3 else 1 end then m.gap end
  end
  from (select
    case when p_market = 'total' then abs(p_away_score + p_home_score - p_line)
         when p_side = p_away then -(p_away_score - p_home_score + coalesce(p_line, 0))
         else -(p_home_score - p_away_score + coalesce(p_line, 0)) end as miss,
    abs(p_away_score - p_home_score)::numeric as gap) m
$$;

create or replace function private.collect_bad_beats() returns integer language plpgsql security definer set search_path = '' as $$
declare v_n integer;
begin
  insert into private.bad_beats (pick_id, week_start, margin, label)
  select p.id, private.cw_week(private.et_day(g.start_utc)), x.margin,
    case
      when p.market = 'moneyline' then 'Lost by ' || trim_scale(x.margin) || case when x.margin = 1 then ' point' else ' points' end
      else 'Missed by ' || case when x.margin = 0.5 then 'half a point' else trim_scale(x.margin) || ' point' end
    end
  from public.picks p
  join public.games g on g.game_id = p.game_id
  join public.game_results gr on gr.game_id = p.game_id and not gr.is_void
  join public.profiles pr on pr.user_id = p.user_id and not pr.is_banned
  cross join lateral (select private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) as margin) x
  where p.status = 'lost' and x.margin is not null
    and private.cw_week(private.et_day(g.start_utc)) >= private.cw_week(private.et_day(now())) - 7
  on conflict (pick_id) do nothing;
  get diagnostics v_n = row_count;
  -- A pick that was deleted, or whose owner was banned, drops out with its votes.
  delete from private.bad_beats b where not exists (
    select 1 from public.picks p join public.profiles pr on pr.user_id = p.user_id where p.id = b.pick_id and not pr.is_banned);
  return v_n;
end;
$$;

create or replace function private.award_bad_beat(p_week date) returns boolean language plpgsql security definer set search_path = '' as $$
declare v_week date := private.cw_week(p_week); v_pick uuid; v_votes integer;
begin
  if v_week + 7 > private.et_day(now()) then return false; end if;
  if exists (select 1 from private.bad_beat_crowns c where c.week_start = v_week) then return false; end if;
  select b.pick_id, (select count(*) from private.bad_beat_votes v where v.pick_id = b.pick_id)::integer into v_pick, v_votes
  from private.bad_beats b
  where b.week_start = v_week
  order by 2 desc, b.margin asc, b.found_at asc
  limit 1;
  if v_pick is null then return false; end if;
  insert into private.bad_beat_crowns (week_start, pick_id, votes) values (v_week, v_pick, v_votes) on conflict do nothing;
  return true;
end;
$$;

-- The 10-minute job. Each step is separate so one failure never stops the others.
create or replace function private.update_competition() returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_today date := private.et_day(now()); v_out jsonb := '{}'::jsonb; v_n integer;
begin
  if not pg_try_advisory_xact_lock(20261229, 2) then return jsonb_build_object('ok', false, 'status', 'already_running'); end if;
  begin perform private.duel_housekeeping(); perform private.grade_duel_picks(); v_n := private.settle_duels(); v_out := v_out || jsonb_build_object('duels_settled', v_n);
  exception when others then raise warning 'Russdex duels update failed: %', sqlerrm; end;
  begin perform private.award_weekly_crown(private.cw_week(v_today) - 7);
  exception when others then raise warning 'Russdex crown update failed: %', sqlerrm; end;
  begin perform private.close_season((private.cw_month(v_today) - interval '1 month')::date);
    insert into private.season_divisions (season, user_id, division)
    select private.cw_month(v_today), pr.user_id, 1 from public.profiles pr
    where not exists (select 1 from private.season_divisions s where s.season = private.cw_month(v_today))
    on conflict do nothing;
  exception when others then raise warning 'Russdex season update failed: %', sqlerrm; end;
  begin v_n := private.collect_bad_beats(); perform private.award_bad_beat(private.cw_week(v_today) - 7); v_out := v_out || jsonb_build_object('bad_beats_found', v_n);
  exception when others then raise warning 'Russdex bad beat update failed: %', sqlerrm; end;
  return v_out || jsonb_build_object('ok', true);
end;
$$;

-- 4. Reading --------------------------------------------------------------------------------------------------------------
-- Crown holders by user, for marks next to usernames. Public.
create or replace function public.get_crowns()
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'holder', (select jsonb_build_object('user_id', c.user_id, 'username', p.username, 'week', c.week_start, 'net_units', c.net_units)
               from private.weekly_crowns c join public.profiles p on p.user_id = c.user_id and not p.is_banned order by c.week_start desc limit 1),
    'history', (select coalesce(jsonb_agg(jsonb_build_object('week', c.week_start, 'user_id', c.user_id, 'username', coalesce(p.username, c.username),
                  'net_units', c.net_units, 'wins', c.wins, 'losses', c.losses, 'graded', c.graded) order by c.week_start desc), '[]'::jsonb)
                from (select * from private.weekly_crowns order by week_start desc limit 26) c
                left join public.profiles p on p.user_id = c.user_id and not p.is_banned),
    'week', private.cw_week(private.et_day(now())))
$$;

create or replace function public.get_season_ladder(p_division integer default null)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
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
$$;

-- Duel record for a profile. Public, like the rest of a profile.
create or replace function public.get_duel_record(p_username text)
returns jsonb language sql stable security definer set search_path = '' as $$
  with who as (select p.user_id from public.profiles p where p.username_lower = lower(coalesce(p_username, '')) and not p.is_banned),
  d as (
    select d.*, case when d.challenger_id = who.user_id then 'challenger' else 'opponent' end as me
    from private.duels d join who on who.user_id in (d.challenger_id, d.opponent_id)
    join public.profiles a on a.user_id = d.challenger_id and not a.is_banned
    join public.profiles b on b.user_id = d.opponent_id and not b.is_banned
    where d.status = 'done' and d.outcome <> 'void'
  )
  select case when not exists (select 1 from who) then null else jsonb_build_object(
    'w', (select count(*) from d where d.outcome = d.me),
    'l', (select count(*) from d where d.outcome not in (d.me, 'draw')),
    'd', (select count(*) from d where d.outcome = 'draw'),
    'crowns', (select count(*) from private.weekly_crowns c join who on who.user_id = c.user_id),
    'recent', (select coalesce(jsonb_agg(jsonb_build_object('day', x.slate_day, 'opponent', x.opp, 'result', x.res) order by x.finished_at desc), '[]'::jsonb) from (
        select d.slate_day, d.finished_at, pr.username as opp,
          case when d.outcome = 'draw' then 'draw' when d.outcome = d.me then 'won' else 'lost' end as res
        from d join public.profiles pr on pr.user_id = case when d.me = 'challenger' then d.opponent_id else d.challenger_id end
        order by d.finished_at desc limit 5) x)
  ) end
$$;

-- One duel as seen by a participant. The other side's picks stay hidden until that game starts.
create or replace function private.duel_json(p_duel private.duels, p_uid uuid) returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'id', p_duel.id, 'day', p_duel.slate_day, 'status', p_duel.status, 'expires_at', p_duel.expires_at, 'outcome', p_duel.outcome,
    'role', case when p_duel.challenger_id = p_uid then 'challenger' else 'opponent' end,
    'winner_id', p_duel.winner_id, 'created_at', p_duel.created_at,
    'challenger', (select jsonb_build_object('user_id', p.user_id, 'username', p.username, 'avatar_version', p.avatar_version) from public.profiles p where p.user_id = p_duel.challenger_id),
    'opponent', (select jsonb_build_object('user_id', p.user_id, 'username', p.username, 'avatar_version', p.avatar_version) from public.profiles p where p.user_id = p_duel.opponent_id),
    'picks', (select coalesce(jsonb_agg(jsonb_build_object(
        'id', dp.id, 'user_id', dp.user_id, 'mine', dp.user_id = p_uid, 'game_id', dp.game_id, 'sport', dp.sport,
        'away', g.away_abbr, 'home', g.home_abbr, 'start_utc', g.start_utc, 'game_status', g.status,
        'hidden', dp.user_id <> p_uid and g.start_utc > now() and p_duel.status in ('pending', 'active'),
        'market', case when dp.user_id <> p_uid and g.start_utc > now() and p_duel.status in ('pending', 'active') then null else dp.market end,
        'side', case when dp.user_id <> p_uid and g.start_utc > now() and p_duel.status in ('pending', 'active') then null else dp.side end,
        'line', case when dp.user_id <> p_uid and g.start_utc > now() and p_duel.status in ('pending', 'active') then null else dp.line end,
        'price', case when dp.user_id <> p_uid and g.start_utc > now() and p_duel.status in ('pending', 'active') then null else dp.price end,
        'status', dp.status, 'net_units', dp.net_units, 'away_score', gr.away_score, 'home_score', gr.home_score,
        'locked', g.start_utc <= now() or g.status <> 'scheduled') order by g.start_utc, dp.created_at), '[]'::jsonb)
      from private.duel_picks dp join public.games g on g.game_id = dp.game_id left join public.game_results gr on gr.game_id = dp.game_id
      where dp.duel_id = p_duel.id))
$$;

create or replace function public.get_duels()
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player();
begin
  perform private.duel_housekeeping();
  perform private.grade_duel_picks();
  perform private.settle_duels();
  return jsonb_build_object(
    'me', v_uid,
    'open_count', private.duel_open_count(v_uid),
    'duels', (select coalesce(jsonb_agg(private.duel_json(d, v_uid) order by d.status in ('pending', 'active') desc, d.created_at desc), '[]'::jsonb)
              from (select * from private.duels x where v_uid in (x.challenger_id, x.opponent_id) order by x.created_at desc limit 30) d),
    'days', (select coalesce(jsonb_agg(jsonb_build_object('day', z.day, 'games', z.n, 'first', z.first) order by z.day), '[]'::jsonb) from (
              select private.et_day(g.start_utc) as day, count(*) as n, min(g.start_utc) as first
              from public.games g where g.status = 'scheduled' and g.start_utc > now()
                and private.et_day(g.start_utc) <= private.et_day(now()) + 6
              group by 1
              having min(g.start_utc) > now() + interval '10 minutes') z));
end;
$$;

-- Games and current lines for a duel slate, for locking in picks.
create or replace function public.get_duel_slate(p_day date)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := private.player();
begin
  return (select coalesce(jsonb_agg(jsonb_build_object('game_id', g.game_id, 'sport', g.sport, 'away', g.away_abbr, 'home', g.home_abbr, 'start_utc', g.start_utc,
      'quotes', (select coalesce(jsonb_agg(jsonb_build_object('market', q.market, 'side', q.side, 'line', q.line, 'price', q.price, 'book', q.book) order by q.market, q.side), '[]'::jsonb)
                 from public.quotes q where q.game_id = g.game_id and not q.is_stale and q.updated_at >= now() - interval '90 minutes')) order by g.start_utc, g.game_id), '[]'::jsonb)
    from public.games g where private.et_day(g.start_utc) = p_day and g.status = 'scheduled' and g.start_utc > now());
end;
$$;

create or replace function public.get_bad_beats(p_back integer default 0)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_week date := private.cw_week(private.et_day(now())) - 7 * greatest(0, least(coalesce(p_back, 0), 8)); v_uid uuid := auth.uid();
begin
  return jsonb_build_object('week', v_week, 'current', v_week = private.cw_week(private.et_day(now())),
    'beats', (select coalesce(jsonb_agg(x order by x.votes desc, x.margin asc), '[]'::jsonb) from (
      select b.pick_id, b.margin, b.label, pr.username, pr.avatar_version, p.user_id, p.sport, p.market, p.side, p.line, p.price,
        g.away_abbr, g.home_abbr, gr.away_score, gr.home_score,
        (select count(*) from private.bad_beat_votes v where v.pick_id = b.pick_id)::integer as votes,
        exists (select 1 from private.bad_beat_votes v where v.pick_id = b.pick_id and v.user_id = v_uid) as voted,
        exists (select 1 from private.bad_beat_crowns c where c.pick_id = b.pick_id) as crowned
      from private.bad_beats b
      join public.picks p on p.id = b.pick_id
      join public.profiles pr on pr.user_id = p.user_id and not pr.is_banned
      join public.games g on g.game_id = p.game_id
      left join public.game_results gr on gr.game_id = p.game_id
      where b.week_start = v_week
      order by votes desc, b.margin asc limit 10) x));
end;
$$;

-- 5. Writing --------------------------------------------------------------------------------------------------------------
create or replace function public.challenge_duel(p_username text, p_day date)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_them public.profiles%rowtype; v_first timestamptz; v_duel private.duels%rowtype; v_today date := private.et_day(now());
begin
  perform pg_advisory_xact_lock(20261229, hashtext(v_uid::text));
  select * into v_them from public.profiles p where p.username_lower = lower(trim(coalesce(p_username, ''))) and not p.is_banned;
  if not found then raise exception 'USER_NOT_FOUND: That person is not in the community.'; end if;
  if v_them.user_id = v_uid then raise exception 'DUEL_SELF: You cannot challenge yourself.'; end if;
  if p_day is null or p_day < v_today or p_day > v_today + 6 then raise exception 'DUEL_DAY: Pick a slate from today through the next six days.'; end if;
  select min(g.start_utc) into v_first from public.games g where private.et_day(g.start_utc) = p_day;
  if v_first is null then raise exception 'DUEL_DAY: There are no games on that day.'; end if;
  if v_first <= now() + interval '10 minutes' then raise exception 'DUEL_STARTED: That day''s first game has started or is about to. Pick another day.'; end if;
  if (select count(*) from public.games g where private.et_day(g.start_utc) = p_day and g.status = 'scheduled' and g.start_utc > now()) < 3 then
    raise exception 'DUEL_DAY: That day needs at least three games that have not started.';
  end if;
  perform private.duel_housekeeping();
  if exists (select 1 from private.duels d where d.slate_day = p_day and d.status in ('pending', 'active')
             and ((d.challenger_id = v_uid and d.opponent_id = v_them.user_id) or (d.challenger_id = v_them.user_id and d.opponent_id = v_uid))) then
    raise exception 'DUEL_EXISTS: You already have an open duel with that person on that day.';
  end if;
  if private.duel_open_count(v_uid) >= 3 then raise exception 'DUEL_LIMIT: You already have three open duels. Finish one first.'; end if;
  if private.duel_open_count(v_them.user_id) >= 5 then raise exception 'DUEL_LIMIT: That person already has several open duels.'; end if;
  if (select count(*) from private.duels d where d.challenger_id = v_uid and private.et_day(d.created_at) = v_today) >= 5 then
    raise exception 'DUEL_DAILY: You can send five duel challenges a day.';
  end if;
  insert into private.duels (challenger_id, opponent_id, slate_day, expires_at) values (v_uid, v_them.user_id, p_day, v_first) returning * into v_duel;
  return private.duel_json(v_duel, v_uid);
end;
$$;

create or replace function public.respond_duel(p_duel uuid, p_accept boolean)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_duel private.duels%rowtype;
begin
  perform private.duel_housekeeping();
  select * into v_duel from private.duels d where d.id = p_duel for update;
  if not found or v_uid not in (v_duel.challenger_id, v_duel.opponent_id) then raise exception 'DUEL_NOT_FOUND: That duel is not available.'; end if;
  if v_duel.status <> 'pending' then raise exception 'DUEL_CLOSED: That challenge is no longer open.'; end if;
  if p_accept then
    if v_duel.opponent_id <> v_uid then raise exception 'DUEL_NOT_YOURS: Only the person challenged can accept.'; end if;
    if v_duel.expires_at <= now() then raise exception 'DUEL_EXPIRED: That challenge expired when the first game started.'; end if;
    update private.duels set status = 'active', responded_at = now() where id = p_duel returning * into v_duel;
  else
    -- The opponent declines, or the challenger takes the challenge back.
    update private.duels set status = case when v_duel.opponent_id = v_uid then 'declined' else 'canceled' end, responded_at = now(), finished_at = now()
    where id = p_duel returning * into v_duel;
  end if;
  return private.duel_json(v_duel, v_uid);
end;
$$;

create or replace function public.set_duel_pick(p_duel uuid, p_game_id text, p_market text, p_side text, p_displayed_price integer, p_displayed_line numeric default null)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_duel private.duels%rowtype; v_game public.games%rowtype; v_quote public.quotes%rowtype; v_count integer;
begin
  select * into v_duel from private.duels d where d.id = p_duel for update;
  if not found or v_uid not in (v_duel.challenger_id, v_duel.opponent_id) then raise exception 'DUEL_NOT_FOUND: That duel is not available.'; end if;
  if not ((v_duel.status = 'pending' and v_duel.challenger_id = v_uid and v_duel.expires_at > now()) or v_duel.status = 'active') then
    raise exception 'DUEL_CLOSED: Picks can be locked in while the duel is open.';
  end if;
  if p_market not in ('moneyline', 'spread', 'total') then raise exception 'INVALID_MARKET: Only moneyline, spread, and total picks are supported.'; end if;

  select * into v_game from public.games where game_id = p_game_id for share;
  if not found then raise exception 'GAME_NOT_FOUND: Game not found in synced slate.'; end if;
  if private.et_day(v_game.start_utc) <> v_duel.slate_day then raise exception 'DUEL_SLATE: That game is not on this duel''s day.'; end if;
  if v_game.status <> 'scheduled' then raise exception 'GAME_NOT_SCHEDULED: Picks are only allowed on scheduled games.'; end if;
  if v_game.start_utc <= now() then raise exception 'GAME_STARTED: Picks lock once a game starts.'; end if;

  select * into v_quote from public.quotes where game_id = p_game_id and market = p_market and side = p_side for share;
  if not found then raise exception 'QUOTE_NOT_FOUND: No active quote for that selection.'; end if;
  if not (
       (p_market in ('moneyline', 'spread') and p_side in (v_game.away_abbr, v_game.home_abbr))
       or (p_market = 'moneyline' and v_game.sport = 'soccer' and p_side = 'DRAW')
       or (p_market = 'total' and p_side in ('over', 'under'))
     ) then
    raise exception 'QUOTE_NOT_FOUND: No active quote for that selection.';
  end if;
  if v_quote.is_stale or v_quote.updated_at < now() - interval '90 minutes'
     or (v_game.start_utc < now() + interval '3 hours' and v_quote.updated_at < now() - interval '45 minutes') then
    raise exception 'QUOTE_STALE: Odds are stale; wait for the next refresh.';
  end if;
  if p_displayed_price is distinct from v_quote.price or (p_market <> 'moneyline' and p_displayed_line is distinct from v_quote.line) then
    raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_quote.line::text, ''), v_quote.price, v_quote.book;
  end if;

  -- Changing your pick on the same game replaces it, only while that game hasn't started.
  delete from private.duel_picks dp where dp.duel_id = p_duel and dp.user_id = v_uid and dp.game_id = p_game_id;
  select count(*) into v_count from private.duel_picks dp where dp.duel_id = p_duel and dp.user_id = v_uid;
  if v_count >= 3 then raise exception 'DUEL_FULL: You already locked in three picks for this duel.'; end if;

  insert into private.duel_picks (duel_id, user_id, game_id, sport, market, side, line, price, book)
  values (p_duel, v_uid, v_game.game_id, v_game.sport, v_quote.market, v_quote.side, case when p_market = 'moneyline' then null else v_quote.line end, v_quote.price, v_quote.book);
  return private.duel_json(v_duel, v_uid);
end;
$$;

create or replace function public.remove_duel_pick(p_pick uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_pick private.duel_picks%rowtype; v_duel private.duels%rowtype; v_game public.games%rowtype;
begin
  select * into v_pick from private.duel_picks dp where dp.id = p_pick and dp.user_id = v_uid;
  if not found then raise exception 'PICK_NOT_FOUND: That pick is already gone.'; end if;
  select * into v_duel from private.duels d where d.id = v_pick.duel_id for update;
  select * into v_game from public.games g where g.game_id = v_pick.game_id;
  if v_duel.status not in ('pending', 'active') then raise exception 'DUEL_CLOSED: This duel is over.'; end if;
  if v_game.start_utc <= now() or v_game.status <> 'scheduled' then raise exception 'GAME_STARTED: This game has started, so the pick stays.'; end if;
  delete from private.duel_picks where id = v_pick.id;
  return private.duel_json(v_duel, v_uid);
end;
$$;

create or replace function public.vote_bad_beat(p_pick uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_week date;
begin
  select b.week_start into v_week from private.bad_beats b where b.pick_id = p_pick;
  if v_week is null then raise exception 'BEAT_NOT_FOUND: That pick is not on the bad beat list.'; end if;
  if v_week <> private.cw_week(private.et_day(now())) then raise exception 'BEAT_CLOSED: Voting for that week has ended.'; end if;
  insert into private.bad_beat_votes (pick_id, user_id) values (p_pick, v_uid) on conflict do nothing;
  return jsonb_build_object('pick_id', p_pick, 'votes', (select count(*) from private.bad_beat_votes v where v.pick_id = p_pick));
end;
$$;

-- 6. Who can call what ----------------------------------------------------------------------------------------------------
do $$ declare f text; begin
  foreach f in array array[
    'private.cw_week(date)', 'private.cw_month(date)', 'private.cw_name(uuid)', 'private.cw_holder()', 'private.cw_division_name(smallint)',
    'private.duel_open_count(uuid)', 'private.duel_housekeeping()', 'private.grade_duel_picks()', 'private.settle_duels()', 'private.award_weekly_crown(date)',
    'private.season_standings(date)', 'private.close_season(date)', 'private.bad_beat_margin(text,text,text,numeric,text,text,integer,integer)',
    'private.collect_bad_beats()', 'private.award_bad_beat(date)', 'private.update_competition()', 'private.duel_json(private.duels,uuid)',
    'public.get_crowns()', 'public.get_season_ladder(integer)', 'public.get_duel_record(text)', 'public.get_duels()', 'public.get_duel_slate(date)',
    'public.get_bad_beats(integer)', 'public.challenge_duel(text,date)', 'public.respond_duel(uuid,boolean)',
    'public.set_duel_pick(uuid,text,text,text,integer,numeric)', 'public.remove_duel_pick(uuid)', 'public.vote_bad_beat(uuid)'] loop
    execute 'revoke all on function ' || f || ' from public, anon, authenticated';
  end loop;
end $$;
grant execute on function public.get_crowns() to anon, authenticated;
grant execute on function public.get_season_ladder(integer) to anon, authenticated;
grant execute on function public.get_duel_record(text) to anon, authenticated;
grant execute on function public.get_bad_beats(integer) to anon, authenticated;
grant execute on function public.get_duels() to authenticated;
grant execute on function public.get_duel_slate(date) to authenticated;
grant execute on function public.challenge_duel(text, date) to authenticated;
grant execute on function public.respond_duel(uuid, boolean) to authenticated;
grant execute on function public.set_duel_pick(uuid, text, text, text, integer, numeric) to authenticated;
grant execute on function public.remove_duel_pick(uuid) to authenticated;
grant execute on function public.vote_bad_beat(uuid) to authenticated;

do $$ begin
  perform cron.unschedule('russdex-competition');
exception when others then null;
end $$;
select cron.schedule('russdex-competition', '*/10 * * * *', 'select private.update_competition();');

select private.update_competition();
notify pgrst, 'reload schema';
commit;
