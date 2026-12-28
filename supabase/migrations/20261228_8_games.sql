-- Free games: daily pick'em, a one-pick-a-day streak, private groups with survivor pools, rivalries and weekly recaps.
-- Russdex plays all of them. The books' consensus odds (fee taken out) set the points. No money, no prizes.
-- Run once in the Supabase SQL editor, after 20261228_7_teams_badges.sql. Safe to run twice.

do $$ begin
  if to_regprocedure('public.get_badges(uuid)') is null then raise exception 'Run 20261228_7_teams_badges.sql first, then this file.'; end if;
end $$;

-- 1. Tables. Nothing here can be read or written directly; the functions below decide who sees what. -------------------------
create or replace function private.et_day(p timestamptz) returns date language sql stable set search_path = '' as $$ select (p at time zone 'America/New_York')::date $$;
create or replace function private.et_week(p date) returns date language sql immutable set search_path = '' as $$ select p - ((extract(isodow from p)::int + 5) % 7) $$;      -- weeks run Tuesday to Monday
-- A survivor pool started Saturday to Monday begins the next Tuesday, so nobody is out before they had a chance to pick.
create or replace function private.pool_start(p date) returns date language sql immutable set search_path = '' as $$ select private.et_week(p) + case when extract(isodow from p) in (6, 7, 1) then 7 else 0 end $$;
-- A right pick is worth 10 divided by the chance the books give it, so favorites pay less and every side is worth the same on average.
create or replace function private.contest_points(p numeric) returns integer language sql immutable set search_path = '' as $$ select least(50, round(10 / greatest(p, 0.01)))::int $$;

create table if not exists private.contest_games (
  game_id text primary key references public.games(game_id) on delete cascade,
  sport text not null, day date not null, week date not null, away text not null, home text not null,
  pa numeric not null, ph numeric not null,      -- the books' chance for each side, frozen at the start
  ma numeric, mh numeric,                        -- Russdex's chance
  rx_side text, status text not null default 'open' check (status in ('open', 'final', 'void')), winner text
);
create index if not exists idx_contest_games_day on private.contest_games (day);
create index if not exists idx_contest_games_week on private.contest_games (week);
create table if not exists private.contest_picks (
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  game_id text not null references private.contest_games(game_id) on delete cascade,
  side text not null, picked_at timestamptz not null default now(), primary key (user_id, game_id)
);
create index if not exists idx_contest_picks_game on private.contest_picks (game_id);
create table if not exists private.streak_picks (
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  day date not null, game_id text not null references private.contest_games(game_id) on delete cascade,
  side text not null, primary key (user_id, day)
);
create table if not exists private.rx_streak (day date primary key, game_id text not null references private.contest_games(game_id) on delete cascade, side text not null);
create table if not exists private.groups (
  id uuid primary key default gen_random_uuid(), name text not null, code text not null unique,
  owner_id uuid references public.profiles(user_id) on delete set null,
  sport text not null default 'all', survivor_start date, created_at timestamptz not null default now()
);
create table if not exists private.group_members (
  group_id uuid not null references private.groups(id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  joined_at timestamptz not null default now(), primary key (group_id, user_id)
);
create index if not exists idx_group_members_user on private.group_members (user_id);
create table if not exists private.survivor_picks (      -- user_id is empty for Russdex
  id bigint generated always as identity primary key,
  group_id uuid not null references private.groups(id) on delete cascade,
  user_id uuid references public.profiles(user_id) on delete cascade,
  week date not null, game_id text not null references public.games(game_id) on delete cascade,
  sport text not null, side text not null, result text check (result in ('won', 'lost', 'push')),
  unique nulls not distinct (group_id, user_id, week), unique nulls not distinct (group_id, user_id, sport, side)
);
do $$ declare t text; begin
  foreach t in array array['contest_games', 'contest_picks', 'streak_picks', 'rx_streak', 'groups', 'group_members', 'survivor_picks'] loop
    execute format('alter table private.%I enable row level security', t);
    execute format('revoke all on private.%I from public, anon, authenticated', t);
  end loop;
end $$;

-- 2. The sync keeps the games going -------------------------------------------------------------------------------------------
create or replace function private.survivor_in(p_group uuid, p_user uuid)
returns date language sql stable security definer set search_path = '' as $$
  -- The week someone went out, or null while they are still in.
  select min(w) from (
    select s.week as w from private.survivor_picks s where s.group_id = p_group and s.user_id is not distinct from p_user and s.result = 'lost'
    union all      -- a finished week the pool played without a pick from them
    select distinct s.week from private.survivor_picks s
    where s.group_id = p_group and s.week < private.et_week(private.et_day(now()))
      and not exists (select 1 from private.survivor_picks m where m.group_id = p_group and m.week = s.week and m.user_id is not distinct from p_user)
      and (p_user is null or s.week >= private.et_week(private.et_day((select g.joined_at from private.group_members g where g.group_id = p_group and g.user_id = p_user))))
  ) x;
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

  -- Russdex's one streak pick a day: its most confident side among the close games.
  if v_hour >= 8 then
    insert into private.rx_streak (day, game_id, side)
    select v_today, c.game_id, case when coalesce(c.ma, c.pa) >= coalesce(c.mh, c.ph) then c.away else c.home end
    from private.contest_games c join public.games g on g.game_id = c.game_id
    where c.day = v_today and c.status = 'open' and g.status = 'scheduled' and g.start_utc > now() and c.pa between 0.35 and 0.65
    order by greatest(coalesce(c.ma, c.pa), coalesce(c.mh, c.ph)) desc, c.game_id limit 1
    on conflict (day) do nothing;
  end if;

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

-- 3. Scores -------------------------------------------------------------------------------------------------------------------
create or replace view private.contest_scores with (security_invoker = true) as
  select p.user_id, c.game_id, c.sport, c.week, p.side, p.side = c.winner as won,
    case when p.side <> c.winner then 0 else private.contest_points(case when p.side = c.away then c.pa else c.ph end) end as points
  from private.contest_picks p join private.contest_games c on c.game_id = p.game_id where c.status = 'final'
  union all
  select null, c.game_id, c.sport, c.week, c.rx_side, c.rx_side = c.winner,
    case when c.rx_side <> c.winner then 0 else private.contest_points(case when c.rx_side = c.away then c.pa else c.ph end) end
  from private.contest_games c where c.status = 'final' and c.rx_side is not null;
revoke all on private.contest_scores from public, anon, authenticated;

create or replace function private.streak_rows()
returns table (user_id uuid, cur bigint, best bigint) language sql stable security definer set search_path = '' as $$
  -- One pick a day; a miss starts over, a day off or a canceled game changes nothing. Empty user_id is Russdex.
  with p as (
    select s.user_id, s.day, s.side = c.winner as won from private.streak_picks s join private.contest_games c on c.game_id = s.game_id where c.status = 'final'
    union all select null, r.day, r.side = c.winner from private.rx_streak r join private.contest_games c on c.game_id = r.game_id where c.status = 'final'
  ), r as (select p.user_id, p.won, count(*) filter (where not p.won) over (partition by p.user_id order by p.day) as run from p),
  t as (select r.user_id, r.run, count(*) filter (where r.won) as n from r group by 1, 2)
  select t.user_id, (array_agg(t.n order by t.run desc))[1], max(t.n) from t group by 1;
$$;

create or replace function private.board(p_week date, p_sport text, p_group uuid, p_from date default null)
returns jsonb language sql stable security definer set search_path = '' as $$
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
    'points', coalesce(s.pts, 0), 'w', coalesce(s.w, 0), 'l', coalesce(s.l, 0)) order by coalesce(s.pts, 0) desc, coalesce(s.w, 0) desc, p.username), '[]'::jsonb)
  from who w left join s on s.user_id is not distinct from w.user_id left join public.profiles p on p.user_id = w.user_id
  where w.user_id is null or not p.is_banned;
$$;

create or replace function private.player()
returns uuid language plpgsql stable security definer set search_path = '' as $$
declare v_row public.profiles%rowtype;
begin
  if auth.uid() is null then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_row from public.profiles p where p.user_id = auth.uid();
  if not found then raise exception 'PROFILE_REQUIRED: Choose a username first.'; end if;
  if v_row.is_banned then raise exception 'ACCOUNT_BANNED: This account cannot play.'; end if;
  return v_row.user_id;
end;
$$;

create or replace function private.clean_text(p_text text, p_max integer)
returns text language plpgsql stable security definer set search_path = '' as $$
declare v text := trim(regexp_replace(coalesce(p_text, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
begin
  if char_length(v) > p_max then raise exception 'INVALID_TEXT: Keep it to % characters.', p_max; end if;
  if v ~* '(https?:|www\.|[a-z0-9-]\.(com|net|org|io|gg|bet|co|me|xyz|link|app)\M|[^[:space:]]+@[^[:space:]]+\.)' then raise exception 'INVALID_TEXT: Links and email addresses are not allowed.'; end if;
  if exists (select 1 from private.reserved_usernames r where r.reason = 'offensive' and lower(v) ~ ('\m' || r.username_lower || 's?\M')) then raise exception 'INVALID_TEXT: Please choose different words.'; end if;
  return v;
end;
$$;

-- 4. Pick'em and streak ---------------------------------------------------------------------------------------------------------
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
        'open', c.status = 'open' and g.status = 'scheduled' and g.start_utc > now(), 'streak', c.pa between 0.35 and 0.65, 'mine', m.side,
        'crowd', case when m.side is not null or g.start_utc <= now() then (select jsonb_build_object('a', count(*) filter (where p.side = c.away), 'h', count(*) filter (where p.side = c.home)) from private.contest_picks p where p.game_id = c.game_id) end)
      order by g.start_utc, c.game_id), '[]'::jsonb)
      from private.contest_games c join public.games g on g.game_id = c.game_id left join private.contest_picks m on m.game_id = c.game_id and m.user_id = v_uid
      where c.day = v_today or (c.day = v_today - 1 and c.status = 'open')),
    'streak', jsonb_build_object(
      'today', (select jsonb_build_object('game', s.game_id, 'side', s.side) from private.streak_picks s where s.user_id = v_uid and s.day = v_today),
      'me', (select jsonb_build_object('cur', r.cur, 'best', r.best) from private.streak_rows() r where r.user_id = v_uid),
      'rx', (select jsonb_build_object('cur', r.cur, 'best', r.best) from private.streak_rows() r where r.user_id is null),
      'rx_today', (select jsonb_build_object('game', r.game_id, 'side', r.side) from private.rx_streak r where r.day = v_today),
      'top', (select coalesce(jsonb_agg(z), '[]'::jsonb) from (select p.user_id, p.username, p.avatar_version, p.badge, r.cur, r.best from private.streak_rows() r join public.profiles p on p.user_id = r.user_id
        where r.cur > 0 and not p.is_banned order by r.cur desc, r.best desc, p.username limit 5) z)),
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

-- p_side empty takes the pick back. The same pick counts in every group you're in.
create or replace function public.pick_game(p_game_id text, p_side text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v private.contest_games%rowtype;
begin
  select * into v from private.contest_games where game_id = p_game_id;
  if not found then raise exception 'GAME_NOT_FOUND: That game is not in today''s pick''em.'; end if;
  if v.status <> 'open' or not exists (select 1 from public.games g where g.game_id = p_game_id and g.status = 'scheduled' and g.start_utc > now()) then raise exception 'GAME_STARTED: Picks lock when a game starts.'; end if;
  if coalesce(p_side, '') = '' then delete from private.contest_picks where user_id = v_uid and game_id = p_game_id; return true; end if;
  if p_side not in (v.away, v.home) then raise exception 'INVALID_PICK: Pick one of the two teams.'; end if;
  insert into private.contest_picks (user_id, game_id, side) values (v_uid, p_game_id, p_side) on conflict (user_id, game_id) do update set side = excluded.side, picked_at = now();
  return true;
end;
$$;

create or replace function public.pick_streak(p_game_id text, p_side text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v private.contest_games%rowtype; v_today date := private.et_day(now());
begin
  if exists (select 1 from private.streak_picks s join public.games g on g.game_id = s.game_id where s.user_id = v_uid and s.day = v_today and (g.status <> 'scheduled' or g.start_utc <= now())) then
    raise exception 'GAME_STARTED: Today''s streak pick is locked in.';
  end if;
  if coalesce(p_side, '') = '' then delete from private.streak_picks where user_id = v_uid and day = v_today; return true; end if;
  select * into v from private.contest_games where game_id = p_game_id and day = v_today;
  if not found or v.status <> 'open' or not exists (select 1 from public.games g where g.game_id = p_game_id and g.status = 'scheduled' and g.start_utc > now()) then raise exception 'GAME_STARTED: Pick a game that hasn''t started.'; end if;
  if v.pa not between 0.35 and 0.65 then raise exception 'INVALID_PICK: Streak picks come from the close games.'; end if;
  if p_side not in (v.away, v.home) then raise exception 'INVALID_PICK: Pick one of the two teams.'; end if;
  insert into private.streak_picks (user_id, day, game_id, side) values (v_uid, v_today, p_game_id, p_side) on conflict (user_id, day) do update set game_id = excluded.game_id, side = excluded.side;
  return true;
end;
$$;

-- 5. Groups ---------------------------------------------------------------------------------------------------------------------
create or replace function private.group_owner(p_group uuid)      -- the longest-standing member takes over if the owner is gone
returns uuid language sql stable security definer set search_path = '' as $$
  select coalesce((select g.owner_id from private.groups g join private.group_members m on m.group_id = g.id and m.user_id = g.owner_id where g.id = p_group),
    (select m.user_id from private.group_members m where m.group_id = p_group order by m.joined_at, m.user_id limit 1));
$$;

create or replace function public.create_group(p_name text, p_sport text default 'all', p_survivor boolean default true)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_name text := private.clean_text(p_name, 30); v_code text := ''; v_id uuid; i integer; c text := 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
begin
  if char_length(v_name) < 3 then raise exception 'INVALID_GROUP: Give your group a name of at least 3 characters.'; end if;
  if p_sport not in ('all', 'nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb') then raise exception 'INVALID_GROUP: Pick a sport from the list.'; end if;
  perform 1 from public.profiles where user_id = v_uid for update;
  if (select count(*) from private.group_members m where m.user_id = v_uid) >= 10 then raise exception 'INVALID_GROUP: You can be in up to 10 groups.'; end if;
  for i in 0..7 loop v_code := v_code || substr(c, 1 + (get_byte(decode(replace(gen_random_uuid()::text, '-', ''), 'hex'), 0) % length(c)), 1); end loop;
  insert into private.groups (name, code, owner_id, sport, survivor_start) values (v_name, v_code, v_uid, p_sport, case when p_survivor then private.pool_start(private.et_day(now())) end) returning id into v_id;
  insert into private.group_members (group_id, user_id) values (v_id, v_uid);
  return jsonb_build_object('id', v_id, 'code', v_code);
end;
$$;

create or replace function public.peek_group(p_code text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('id', case when m.user_id is not null then g.id end, 'name', g.name, 'sport', g.sport, 'survivor', g.survivor_start is not null, 'members', (select count(*) from private.group_members x where x.group_id = g.id))
  from private.groups g left join private.group_members m on m.group_id = g.id and m.user_id = auth.uid() where g.code = upper(trim(coalesce(p_code, '')));
$$;

create or replace function public.join_group(p_code text)
returns uuid language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_id uuid;
begin
  select g.id into v_id from private.groups g where g.code = upper(trim(coalesce(p_code, ''))) for update;
  if v_id is null then raise exception 'GROUP_NOT_FOUND: No group has that code. Check it with whoever invited you.'; end if;
  if exists (select 1 from private.group_members m where m.group_id = v_id and m.user_id = v_uid) then return v_id; end if;
  if (select count(*) from private.group_members m where m.group_id = v_id) >= 50 then raise exception 'INVALID_GROUP: That group is full (50 people).'; end if;
  if (select count(*) from private.group_members m where m.user_id = v_uid) >= 10 then raise exception 'INVALID_GROUP: You can be in up to 10 groups.'; end if;
  insert into private.group_members (group_id, user_id) values (v_id, v_uid) on conflict do nothing;
  return v_id;
end;
$$;

create or replace function public.leave_group(p_group uuid, p_user uuid default null)      -- yourself, or as owner someone else
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_who uuid := coalesce(p_user, private.player()); v_code text := ''; i integer; c text := 'ABCDEFGHJKMNPQRSTUVWXYZ23456789';
begin
  if v_who <> v_uid and private.group_owner(p_group) is distinct from v_uid then raise exception 'FORBIDDEN: Only the group''s owner can remove people.'; end if;
  delete from private.group_members where group_id = p_group and user_id = v_who;
  delete from private.survivor_picks where group_id = p_group and user_id = v_who;
  delete from private.groups g where g.id = p_group and not exists (select 1 from private.group_members m where m.group_id = g.id);
  if v_who <> v_uid then      -- a removed person can't walk back in with the old code
    for i in 0..7 loop v_code := v_code || substr(c, 1 + (get_byte(decode(replace(gen_random_uuid()::text, '-', ''), 'hex'), 0) % length(c)), 1); end loop;
    update private.groups set code = v_code where id = p_group;
  end if;
  return true;
end;
$$;

create or replace function public.restart_survivor(p_group uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player();
begin
  if private.group_owner(p_group) is distinct from v_uid then raise exception 'FORBIDDEN: Only the group''s owner can start a new pool.'; end if;
  delete from private.survivor_picks where group_id = p_group;
  update private.groups set survivor_start = private.pool_start(private.et_day(now())) where id = p_group;
  return true;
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

create or replace function public.pick_survivor(p_group uuid, p_game_id text, p_side text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v private.groups%rowtype; g public.games%rowtype; v_week date := private.et_week(private.et_day(now())); v_join timestamptz;
begin
  select m.joined_at into v_join from private.group_members m where m.group_id = p_group and m.user_id = v_uid;
  if not found then raise exception 'GROUP_NOT_FOUND: You are not in that group.'; end if;
  select * into v from private.groups where id = p_group;
  if v.survivor_start is null then raise exception 'INVALID_PICK: This group has no survivor pool.'; end if;
  if v.survivor_start > v_week then raise exception 'INVALID_PICK: This pool starts Tuesday. Pick then.'; end if;
  if private.et_week(private.et_day(v_join)) > v.survivor_start then raise exception 'INVALID_PICK: This pool started before you joined. You can play in the next one.'; end if;
  if private.survivor_in(p_group, v_uid) is not null then raise exception 'INVALID_PICK: You are out of this pool.'; end if;
  if exists (select 1 from private.survivor_picks s join public.games x on x.game_id = s.game_id where s.group_id = p_group and s.user_id = v_uid and s.week = v_week and (x.status <> 'scheduled' or x.start_utc <= now())) then
    raise exception 'GAME_STARTED: This week''s survivor pick is locked in.';
  end if;
  select * into g from public.games where game_id = p_game_id;
  if not found or g.status <> 'scheduled' or g.start_utc <= now() or private.et_week(private.et_day(g.start_utc)) <> v_week or (v.sport <> 'all' and g.sport <> v.sport)
     or g.sport not in ('nfl', 'ncaaf', 'nba', 'ncaab', 'nhl', 'mlb') or p_side is null or p_side not in (g.away_abbr, g.home_abbr) then
    raise exception 'INVALID_PICK: Pick a team that hasn''t started yet this week.';
  end if;
  if exists (select 1 from private.survivor_picks s where s.group_id = p_group and s.user_id = v_uid and s.sport = g.sport and s.side = p_side and s.week <> v_week) then
    raise exception 'INVALID_PICK: You already used that team in this pool.';
  end if;
  delete from private.survivor_picks where group_id = p_group and user_id = v_uid and week = v_week;
  insert into private.survivor_picks (group_id, user_id, week, game_id, sport, side) values (p_group, v_uid, v_week, p_game_id, g.sport, p_side);
  return true;
end;
$$;

-- 6. You against one person, or against Russdex (p_username 'russdex') -------------------------------------------------------------
create or replace function public.get_rivalry(p_username text)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_rx boolean := lower(coalesce(p_username, '')) = 'russdex'; v_them public.profiles%rowtype;
begin
  if not v_rx then
    select * into v_them from public.profiles p where p.username_lower = lower(coalesce(p_username, '')) and not p.is_banned;
    if not found or v_them.user_id = v_uid then return null; end if;
  end if;
  return jsonb_build_object('rx', v_rx, 'username', v_them.username, 'user_id', v_them.user_id, 'avatar_version', v_them.avatar_version,
    'same', (select jsonb_build_object('n', count(*), 'me', coalesce(sum(a.points), 0), 'them', coalesce(sum(b.points), 0), 'differ', count(*) filter (where a.side <> b.side),
        'differ_me', count(*) filter (where a.side <> b.side and a.won), 'differ_them', count(*) filter (where a.side <> b.side and b.won))
      from private.contest_scores a join private.contest_scores b on b.game_id = a.game_id and b.user_id is not distinct from v_them.user_id where a.user_id = v_uid),
    'weeks', (select coalesce(jsonb_agg(jsonb_build_object('week', w.week, 'me', w.me, 'them', w.them) order by w.week desc), '[]'::jsonb) from (
      select s.week, coalesce(sum(s.points) filter (where s.user_id = v_uid), 0) as me, coalesce(sum(s.points) filter (where s.user_id is not distinct from v_them.user_id), 0) as them
      from private.contest_scores s where s.user_id = v_uid or s.user_id is not distinct from v_them.user_id group by 1
      having count(*) filter (where s.user_id = v_uid) > 0 order by 1 desc limit 8) w),
    'posted', case when v_rx then null else (select jsonb_build_object('n', count(*), 'me', count(*) filter (where a.status = 'won' and b.status = 'lost'), 'them', count(*) filter (where b.status = 'won' and a.status = 'lost'))
      from public.picks a join public.picks b on b.game_id = a.game_id and b.market = a.market and b.side <> a.side where a.user_id = v_uid and b.user_id = v_them.user_id and a.status in ('won', 'lost') and b.status in ('won', 'lost')) end);
end;
$$;

-- 7. A week in review. Everything in it is already public on the profile. -----------------------------------------------------------
create or replace function public.get_recap(p_username text, p_back integer default 0)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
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
      'pickem', (select b || jsonb_build_object('rank', n) from (select b, row_number() over (order by (b->>'points')::int desc) as n from jsonb_array_elements(v_board) b where not (b->>'rx')::boolean) z where b->>'user_id' = v.user_id::text),
      'players', jsonb_array_length(v_board) - 1, 'rx', (select b from jsonb_array_elements(v_board) b where (b->>'rx')::boolean),
      'streak', (select jsonb_build_object('cur', r.cur, 'best', r.best) from private.streak_rows() r where r.user_id = v.user_id)));
end;
$$;

-- 8. Who can call what --------------------------------------------------------------------------------------------------------------
do $$ declare f text; begin
  foreach f in array array['private.et_day(timestamptz)', 'private.pool_start(date)', 'private.et_week(date)', 'private.contest_points(numeric)', 'private.survivor_in(uuid,uuid)', 'private.update_contests()', 'private.streak_rows()', 'private.board(date,text,uuid,date)',
    'private.player()', 'private.clean_text(text,integer)', 'private.group_owner(uuid)', 'public.get_games()', 'public.pick_game(text,text)', 'public.pick_streak(text,text)', 'public.create_group(text,text,boolean)', 'public.peek_group(text)',
    'public.join_group(text)', 'public.leave_group(uuid,uuid)', 'public.restart_survivor(uuid)', 'public.get_group(uuid)', 'public.pick_survivor(uuid,text,text)', 'public.get_rivalry(text)', 'public.get_recap(text,integer)'] loop
    execute 'revoke all on function ' || f || ' from public, anon, authenticated';
    if f like 'public.%' then execute 'grant execute on function ' || f || ' to authenticated'; end if;
  end loop;
end $$;
grant execute on function public.get_games() to anon;
grant execute on function public.peek_group(text) to anon;
grant execute on function public.get_recap(text, integer) to anon;

-- 9. The 10-minute sync, now also running the games ---------------------------------------------------------------------------------
create or replace function private.sync_russdex_from_github()
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_url text := 'https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json';
  v_status integer;
  v_content text;
  v_dash jsonb;
  v_applied jsonb;
  v_games integer := 0;
  v_quotes integer := 0;
  v_results integer := 0;
  v_graded integer := 0;
  v_run_id bigint;
  v_now timestamptz := now();
begin
  if not pg_try_advisory_xact_lock(20261228, 26) then
    return jsonb_build_object('ok', false, 'status', 'already_running');
  end if;

  insert into private.sync_runs (started_at, status) values (v_now, 'running') returning id into v_run_id;

  select status, content into v_status, v_content
  from extensions.http_get(v_url);

  if v_status is distinct from 200 or v_content is null then
    update public.quotes set is_stale = true
    where not is_stale and updated_at < v_now - interval '90 minutes';
    update private.sync_runs set finished_at = now(), status = 'error', error = 'HTTP ' || coalesce(v_status::text, 'null') where id = v_run_id;
    return jsonb_build_object('ok', false, 'status', v_status);
  end if;

  v_dash := v_content::jsonb;
  v_applied := private.apply_russdex_dashboard(v_dash);
  begin      -- extras for profiles: trouble here must never stop odds and grading
    perform private.store_market_refs(v_dash);
  exception when others then
    raise warning 'Russdex market snapshot failed: %', sqlerrm;
  end;
  v_games := (v_applied->>'games_upserted')::integer;
  v_quotes := (v_applied->>'quotes_upserted')::integer;
  v_results := (v_applied->>'results_upserted')::integer;

  -- Grade stored results first, then look for results of any remaining pending picks.
  v_graded := private.grade_pending_picks();
  v_results := v_results + private.sync_missing_russdex_results();
  v_graded := v_graded + private.grade_pending_picks();

  begin      -- the free games: trouble here must never stop odds and grading
    perform private.update_contests();
  exception when others then
    raise warning 'Russdex games update failed: %', sqlerrm;
  end;

  -- Prune old sync logs
  delete from private.sync_runs
  where id not in (select id from private.sync_runs order by id desc limit 200);

  update private.sync_runs
    set finished_at = now(),
        status = 'ok',
        games_upserted = v_games,
        quotes_upserted = v_quotes,
        results_upserted = v_results,
        picks_graded = v_graded
  where id = v_run_id;

  return jsonb_build_object(
    'ok', true,
    'games_upserted', v_games,
    'quotes_upserted', v_quotes,
    'results_upserted', v_results,
    'picks_graded', v_graded
  );
exception when others then
  update private.sync_runs set finished_at = now(), status = 'error', error = sqlerrm where id = v_run_id;
  raise;
end;
$$;
revoke all on function private.sync_russdex_from_github() from public, anon, authenticated;

select private.update_contests();
notify pgrst, 'reload schema';
