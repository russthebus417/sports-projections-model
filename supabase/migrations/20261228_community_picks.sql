-- Russdex Community Picks schema, RLS policies, RPCs, grading, and pg_cron sync
-- Project: russdex (us-east-1, free plan)
-- Applied on 2026-12-28

create extension if not exists http with schema extensions;
create extension if not exists pg_cron with schema pg_catalog;


-- 1. Private schema for internal tables and helpers (not exposed via Data API)
create schema if not exists private;
revoke all on schema private from public, anon, authenticated;

-- 2. Private tables (with RLS enabled as defense in depth)
create table if not exists private.moderators (
  user_id uuid primary key references auth.users(id) on delete cascade,
  granted_at timestamptz not null default now(),
  note text
);
alter table private.moderators enable row level security;

create table if not exists private.reserved_usernames (
  username_lower text primary key,
  reason text not null
);
alter table private.reserved_usernames enable row level security;

create table if not exists private.hidden_usernames (
  user_id uuid primary key references auth.users(id) on delete cascade,
  original_username text not null,
  hidden_by uuid references auth.users(id) on delete set null,
  hidden_at timestamptz not null default now()
);
alter table private.hidden_usernames enable row level security;

create table if not exists private.sync_runs (
  id bigint generated always as identity primary key,
  started_at timestamptz not null default now(),
  finished_at timestamptz,
  status text not null,
  games_upserted integer not null default 0,
  quotes_upserted integer not null default 0,
  results_upserted integer not null default 0,
  picks_graded integer not null default 0,
  error text
);
alter table private.sync_runs enable row level security;

insert into private.reserved_usernames (username_lower, reason) values
  ('russdex', 'reserved'), ('therussdex', 'reserved'), ('russ_dex', 'reserved'),
  ('admin', 'reserved'), ('administrator', 'reserved'), ('mod', 'reserved'),
  ('moderator', 'reserved'), ('official', 'reserved'), ('support', 'reserved'),
  ('help', 'reserved'), ('staff', 'reserved'), ('system', 'reserved'),
  ('root', 'reserved'), ('owner', 'reserved'), ('founder', 'reserved'),
  ('russ', 'reserved'), ('russbertino', 'reserved'), ('russthebus', 'reserved'),
  ('russthebus417', 'reserved'), ('api', 'reserved'), ('auth', 'reserved'),
  ('login', 'reserved'), ('signup', 'reserved'), ('community', 'reserved'),
  ('picks', 'reserved'), ('mypicks', 'reserved'), ('results', 'reserved'),
  ('stats', 'reserved'), ('props', 'reserved'), ('today', 'reserved'),
  ('null', 'reserved'), ('undefined', 'reserved'), ('anonymous', 'reserved'),
  ('anon', 'reserved'), ('deleted', 'reserved'), ('banned', 'reserved'),
  ('hidden', 'reserved'), ('hidden_user', 'reserved'), ('verified', 'reserved'),
  ('fuck', 'offensive'), ('fucker', 'offensive'), ('fucking', 'offensive'),
  ('shit', 'offensive'), ('bitch', 'offensive'), ('cunt', 'offensive'),
  ('dick', 'offensive'), ('cock', 'offensive'), ('pussy', 'offensive'),
  ('whore', 'offensive'), ('slut', 'offensive'), ('nigger', 'offensive'),
  ('nigga', 'offensive'), ('faggot', 'offensive'), ('fag', 'offensive'),
  ('retard', 'offensive'), ('kike', 'offensive'), ('spic', 'offensive'),
  ('chink', 'offensive'), ('wetback', 'offensive'), ('tranny', 'offensive'),
  ('nazi', 'offensive'), ('hitler', 'offensive'), ('rape', 'offensive'),
  ('rapist', 'offensive'), ('pedo', 'offensive'), ('pedophile', 'offensive'),
  ('asshole', 'offensive'), ('bastard', 'offensive'), ('motherfucker', 'offensive')
on conflict (username_lower) do nothing;

-- 3. Public tables
create table if not exists public.profiles (
  user_id uuid primary key references auth.users(id) on delete cascade,
  username text not null check (username ~ '^[A-Za-z0-9_]{3,20}$'),
  username_lower text generated always as (lower(username)) stored unique,
  username_hidden boolean not null default false,
  is_banned boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
alter table public.profiles enable row level security;

create table if not exists public.games (
  game_id text primary key,
  sport text not null,
  event_id text not null,
  away_abbr text not null,
  away_name text not null,
  home_abbr text not null,
  home_name text not null,
  start_utc timestamptz not null,
  status text not null check (status in ('scheduled', 'live', 'final', 'postponed', 'canceled')),
  raw_status text,
  updated_at timestamptz not null default now()
);
alter table public.games enable row level security;
create index if not exists idx_games_start_utc on public.games (start_utc desc);
create index if not exists idx_games_sport_start on public.games (sport, start_utc desc);
create index if not exists idx_games_status on public.games (status);

create table if not exists public.quotes (
  game_id text not null references public.games(game_id) on delete cascade,
  market text not null check (market in ('moneyline', 'spread', 'total')),
  side text not null,
  line numeric,
  price integer not null check (price <= -100 or price >= 100),
  book text not null,
  is_stale boolean not null default false,
  captured_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (game_id, market, side)
);
alter table public.quotes enable row level security;
create index if not exists idx_quotes_updated_at on public.quotes (updated_at desc);

create table if not exists public.game_results (
  game_id text primary key references public.games(game_id) on delete cascade,
  away_score integer,
  home_score integer,
  winner_side text,
  end_type text,
  is_void boolean not null default false,
  finalized_at timestamptz not null default now()
);
alter table public.game_results enable row level security;

create table if not exists public.picks (
  id uuid primary key default gen_random_uuid(),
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
  graded_at timestamptz,
  created_at timestamptz not null default now(),
  unique (user_id, game_id, market)
);
alter table public.picks enable row level security;
create index if not exists idx_picks_feed_latest on public.picks (created_at desc, id desc);
create index if not exists idx_picks_user_created on public.picks (user_id, created_at desc);
create index if not exists idx_picks_game_created on public.picks (game_id, created_at desc);
create index if not exists idx_picks_pending on public.picks (game_id) where status = 'pending';
create index if not exists idx_picks_graded_at on public.picks (graded_at desc, user_id) where status in ('won', 'lost', 'push');

create table if not exists public.follows (
  follower_id uuid not null references public.profiles(user_id) on delete cascade,
  followed_id uuid not null references public.profiles(user_id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (follower_id, followed_id),
  check (follower_id <> followed_id)
);
alter table public.follows enable row level security;
create index if not exists idx_follows_followed on public.follows (followed_id);

create table if not exists public.reports (
  id uuid primary key default gen_random_uuid(),
  reporter_id uuid not null references public.profiles(user_id) on delete cascade,
  target_type text not null check (target_type in ('pick', 'profile')),
  target_id uuid not null,
  reason text not null check (reason in ('offensive_username', 'spam', 'impersonation', 'harassment', 'other')),
  status text not null default 'open' check (status in ('open', 'reviewed', 'dismissed')),
  created_at timestamptz not null default now(),
  unique (reporter_id, target_type, target_id)
);
alter table public.reports enable row level security;
create index if not exists idx_reports_status on public.reports (status, created_at desc);

-- 4. Explicit table privileges (defense in depth on top of RLS)
revoke all on public.profiles, public.games, public.quotes, public.game_results, public.picks, public.follows, public.reports from public, anon, authenticated;

grant select on public.profiles, public.games, public.quotes, public.game_results, public.picks, public.follows to anon, authenticated;
grant insert, delete on public.follows to authenticated;
grant select, insert, update on public.reports to authenticated;

-- 5. Helper function for moderator check
create or replace function private.is_moderator(p_uid uuid)
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select exists (
    select 1 from private.moderators m where m.user_id = p_uid
  );
$$;
revoke all on function private.is_moderator(uuid) from public, anon, authenticated;
grant execute on function private.is_moderator(uuid) to authenticated;

-- 6. RLS Policies
drop policy if exists "profiles_public_read" on public.profiles;
create policy "profiles_public_read" on public.profiles
  for select to anon, authenticated using (true);

drop policy if exists "games_public_read" on public.games;
create policy "games_public_read" on public.games
  for select to anon, authenticated using (true);

drop policy if exists "quotes_public_read" on public.quotes;
create policy "quotes_public_read" on public.quotes
  for select to anon, authenticated using (true);

drop policy if exists "game_results_public_read" on public.game_results;
create policy "game_results_public_read" on public.game_results
  for select to anon, authenticated using (true);

drop policy if exists "picks_public_read" on public.picks;
create policy "picks_public_read" on public.picks
  for select to anon, authenticated using (true);

drop policy if exists "follows_public_read" on public.follows;
create policy "follows_public_read" on public.follows
  for select to anon, authenticated using (true);

drop policy if exists "follows_self_insert" on public.follows;
create policy "follows_self_insert" on public.follows
  for insert to authenticated
  with check (
    (select auth.uid()) = follower_id
    and exists (
      select 1 from public.profiles p
      where p.user_id = (select auth.uid()) and not p.is_banned
    )
  );

drop policy if exists "follows_self_delete" on public.follows;
create policy "follows_self_delete" on public.follows
  for delete to authenticated
  using ((select auth.uid()) = follower_id);

drop policy if exists "reports_select_own_or_mod" on public.reports;
create policy "reports_select_own_or_mod" on public.reports
  for select to authenticated
  using (
    (select auth.uid()) = reporter_id
    or private.is_moderator((select auth.uid()))
  );

drop policy if exists "reports_insert_self" on public.reports;
create policy "reports_insert_self" on public.reports
  for insert to authenticated
  with check (
    (select auth.uid()) = reporter_id
    and exists (
      select 1 from public.profiles p
      where p.user_id = (select auth.uid()) and not p.is_banned
    )
  );

drop policy if exists "reports_mod_update" on public.reports;
create policy "reports_mod_update" on public.reports
  for update to authenticated
  using (private.is_moderator((select auth.uid())))
  with check (private.is_moderator((select auth.uid())));


create index if not exists idx_hidden_usernames_hidden_by on private.hidden_usernames (hidden_by);


-- 1. set_username RPC
create or replace function public.set_username(p_username text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_clean text := trim(coalesce(p_username, ''));
  v_lower text := lower(v_clean);
  v_existing public.profiles%rowtype;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  if v_clean !~ '^[A-Za-z0-9_]{3,20}$' then
    raise exception 'INVALID_USERNAME: Use 3-20 letters, numbers, or underscores.';
  end if;

  if exists (
    select 1 from private.reserved_usernames r
    where r.username_lower = v_lower
       or (r.reason = 'offensive' and position(r.username_lower in v_lower) > 0)
  ) then
    raise exception 'USERNAME_RESERVED: That username is not allowed.';
  end if;

  select * into v_existing from public.profiles where user_id = v_uid;
  if found then
    if v_existing.is_banned then
      raise exception 'ACCOUNT_BANNED: This account cannot update its profile.';
    end if;
    if v_existing.username_hidden then
      raise exception 'USERNAME_LOCKED: Your username was hidden by a moderator.';
    end if;
  end if;

  insert into public.profiles (user_id, username, updated_at)
  values (v_uid, v_clean, now())
  on conflict (user_id) do update
    set username = excluded.username,
        updated_at = now()
  returning * into v_existing;

  return jsonb_build_object(
    'user_id', v_existing.user_id,
    'username', v_existing.username,
    'created_at', v_existing.created_at
  );
exception
  when unique_violation then
    raise exception 'USERNAME_TAKEN: That username is already taken.';
end;
$$;
revoke all on function public.set_username(text) from public, anon, authenticated;
grant execute on function public.set_username(text) to authenticated;

-- 2. post_pick RPC
create or replace function public.post_pick(
  p_game_id text,
  p_market text,
  p_side text,
  p_displayed_price integer,
  p_displayed_line numeric default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
  v_pick public.picks%rowtype;
  v_day_start timestamptz;
  v_today_count integer;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select * into v_profile from public.profiles where user_id = v_uid;
  if not found then
    raise exception 'PROFILE_REQUIRED: Choose a username before posting a pick.';
  end if;
  if v_profile.is_banned then
    raise exception 'ACCOUNT_BANNED: This account cannot post picks.';
  end if;

  if p_market not in ('moneyline', 'spread', 'total') then
    raise exception 'INVALID_MARKET: Only moneyline, spread, and total picks are supported.';
  end if;

  v_day_start := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York';
  select count(*) into v_today_count
  from public.picks
  where user_id = v_uid and created_at >= v_day_start;

  if v_today_count >= 20 then
    raise exception 'DAILY_CAP_REACHED: Daily limit of 20 community picks reached.';
  end if;

  select * into v_game from public.games where game_id = p_game_id;
  if not found then
    raise exception 'GAME_NOT_FOUND: Game not found in synced slate.';
  end if;
  if v_game.status <> 'scheduled' then
    raise exception 'GAME_NOT_SCHEDULED: Picks are only allowed on scheduled games.';
  end if;
  if v_game.start_utc <= now() then
    raise exception 'GAME_STARTED: Picks lock once a game starts.';
  end if;

  select * into v_quote
  from public.quotes
  where game_id = p_game_id and market = p_market and side = p_side;
  if not found then
    raise exception 'QUOTE_NOT_FOUND: No active quote for that selection.';
  end if;
  if not (
       (p_market in ('moneyline', 'spread') and p_side in (v_game.away_abbr, v_game.home_abbr))
       or (p_market = 'moneyline' and v_game.sport = 'soccer' and p_side = 'DRAW')
       or (p_market = 'total' and p_side in ('over', 'under'))
     ) then
    raise exception 'QUOTE_NOT_FOUND: No active quote for that selection.';
  end if;
  if v_quote.is_stale or v_quote.updated_at < now() - interval '90 minutes' then
    raise exception 'QUOTE_STALE: Odds are stale; wait for the next refresh.';
  end if;

  if p_displayed_price is distinct from v_quote.price
     or (p_market <> 'moneyline' and p_displayed_line is distinct from v_quote.line) then
    raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_quote.line::text, ''), v_quote.price, v_quote.book;
  end if;

  insert into public.picks (
    user_id, game_id, sport, market, side, line, price, book, created_at
  )
  values (
    v_uid, v_game.game_id, v_game.sport, v_quote.market, v_quote.side,
    v_quote.line, v_quote.price, v_quote.book, now()
  )
  returning * into v_pick;

  return jsonb_build_object(
    'id', v_pick.id,
    'user_id', v_pick.user_id,
    'game_id', v_pick.game_id,
    'sport', v_pick.sport,
    'market', v_pick.market,
    'side', v_pick.side,
    'line', v_pick.line,
    'price', v_pick.price,
    'book', v_pick.book,
    'status', v_pick.status,
    'created_at', v_pick.created_at
  );
exception
  when unique_violation then
    raise exception 'ALREADY_PICKED: You already posted a % pick on this game.', p_market;
end;
$$;
revoke all on function public.post_pick(text, text, text, integer, numeric) from public, anon, authenticated;
grant execute on function public.post_pick(text, text, text, integer, numeric) to authenticated;

-- 3. get_community_feed RPC (SECURITY INVOKER)
create or replace function public.get_community_feed(
  p_mode text default 'latest',
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null,
  p_game_id text default null,
  p_username text default null
)
returns table (
  id uuid,
  user_id uuid,
  username text,
  game_id text,
  sport text,
  away_abbr text,
  home_abbr text,
  start_utc timestamptz,
  game_status text,
  market text,
  side text,
  line numeric,
  price integer,
  book text,
  status text,
  net_units numeric,
  away_score integer,
  home_score integer,
  created_at timestamptz,
  graded_at timestamptz
)
language sql
stable
security invoker
set search_path = ''
as $$
  select
    p.id,
    p.user_id,
    pr.username,
    p.game_id,
    p.sport,
    g.away_abbr,
    g.home_abbr,
    g.start_utc,
    g.status as game_status,
    p.market,
    p.side,
    p.line,
    p.price,
    p.book,
    p.status,
    p.net_units,
    gr.away_score,
    gr.home_score,
    p.created_at,
    p.graded_at
  from public.picks p
  join public.profiles pr on pr.user_id = p.user_id
  join public.games g on g.game_id = p.game_id
  left join public.game_results gr on gr.game_id = p.game_id
  where not pr.is_banned
    and (
      p_mode = 'latest'
      or (p_mode = 'following' and exists (
        select 1 from public.follows f
        where f.follower_id = (select auth.uid()) and f.followed_id = p.user_id
      ))
      or (p_mode = 'game' and p.game_id = p_game_id)
      or (p_mode = 'user' and pr.username_lower = lower(coalesce(p_username, '')))
    )
    and (
      p_before_created_at is null
      or (p.created_at, p.id) < (p_before_created_at, coalesce(p_before_id, 'ffffffff-ffff-ffff-ffff-ffffffffffff'::uuid))
    )
  order by p.created_at desc, p.id desc
  limit greatest(1, least(coalesce(p_limit, 20), 20));
$$;
revoke all on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) from public;
grant execute on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) to anon, authenticated;

-- 4. get_leaderboard RPC (SECURITY INVOKER)
create or replace function public.get_leaderboard(
  p_period text default 'week',
  p_limit integer default 50
)
returns table (
  user_id uuid,
  username text,
  wins bigint,
  losses bigint,
  pushes bigint,
  graded_count bigint,
  net_units numeric,
  follower_count bigint
)
language sql
stable
security invoker
set search_path = ''
as $$
  select
    p.user_id,
    pr.username,
    count(*) filter (where p.status = 'won') as wins,
    count(*) filter (where p.status = 'lost') as losses,
    count(*) filter (where p.status = 'push') as pushes,
    count(*) as graded_count,
    round(coalesce(sum(p.net_units), 0), 2) as net_units,
    (select count(*) from public.follows f where f.followed_id = p.user_id) as follower_count
  from public.picks p
  join public.profiles pr on pr.user_id = p.user_id
  where not pr.is_banned
    and p.status in ('won', 'lost', 'push')
    and (
      p_period = 'all'
      or (p_period = 'week' and p.graded_at >= now() - interval '7 days')
    )
  group by p.user_id, pr.username
  having count(*) >= 10
  order by net_units desc, wins desc, graded_count desc
  limit greatest(1, least(coalesce(p_limit, 50), 100));
$$;
revoke all on function public.get_leaderboard(text, integer) from public;
grant execute on function public.get_leaderboard(text, integer) to anon, authenticated;

-- 5. delete_my_account RPC
create or replace function public.delete_my_account()
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  delete from auth.sessions where user_id = v_uid;
  delete from public.profiles where user_id = v_uid;
  delete from auth.users where id = v_uid;
  return true;
end;
$$;
revoke all on function public.delete_my_account() from public, anon, authenticated;
grant execute on function public.delete_my_account() to authenticated;

-- 6. moderate_user RPC
create or replace function public.moderate_user(
  p_target_user_id uuid,
  p_action text
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
  v_target public.profiles%rowtype;
  v_masked text;
begin
  if v_mod is null or not private.is_moderator(v_mod) then
    raise exception 'FORBIDDEN: Moderator access required.';
  end if;

  select * into v_target from public.profiles where user_id = p_target_user_id;
  if not found then
    raise exception 'PROFILE_NOT_FOUND';
  end if;

  if p_action = 'hide_username' then
    v_masked := 'user_' || substr(replace(p_target_user_id::text, '-', ''), 1, 8);
    insert into private.hidden_usernames (user_id, original_username, hidden_by)
    values (p_target_user_id, v_target.username, v_mod)
    on conflict (user_id) do update
      set hidden_by = excluded.hidden_by, hidden_at = now();
    update public.profiles
      set username = v_masked, username_hidden = true, updated_at = now()
    where user_id = p_target_user_id;
  elsif p_action = 'ban' then
    update public.profiles
      set is_banned = true, updated_at = now()
    where user_id = p_target_user_id;
  elsif p_action = 'unban' then
    update public.profiles
      set is_banned = false, updated_at = now()
    where user_id = p_target_user_id;
  else
    raise exception 'INVALID_ACTION';
  end if;

  return jsonb_build_object('ok', true, 'target_user_id', p_target_user_id, 'action', p_action);
end;
$$;
revoke all on function public.moderate_user(uuid, text) from public, anon, authenticated;
grant execute on function public.moderate_user(uuid, text) to authenticated;

-- 7. Grading function (private, matches app.js gradeUserPick)
create or replace function private.grade_pending_picks()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_graded integer := 0;
begin
  with calc as (
    select
      p.id,
      case
        when gr.is_void or g.status in ('canceled', 'postponed') then 'void'
        when gr.away_score is null or gr.home_score is null then null
        when p.market = 'moneyline' then
          case
            when p.side = 'DRAW' then
              case when gr.away_score = gr.home_score then 'won' else 'lost' end
            when p.side = g.away_abbr then
              case
                when gr.away_score > gr.home_score then 'won'
                when gr.away_score = gr.home_score then
                  case when p.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            when p.side = g.home_abbr then
              case
                when gr.home_score > gr.away_score then 'won'
                when gr.away_score = gr.home_score then
                  case when p.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            else null
          end
        when p.market = 'total' and p.line is not null then
          case
            when (gr.away_score + gr.home_score)::numeric = p.line then 'push'
            when p.side = 'over' then
              case when (gr.away_score + gr.home_score)::numeric > p.line then 'won' else 'lost' end
            when p.side = 'under' then
              case when (gr.away_score + gr.home_score)::numeric < p.line then 'won' else 'lost' end
            else null
          end
        when p.market = 'spread' and p.line is not null then
          case
            when p.side = g.away_abbr then
              case
                when (gr.away_score::numeric + p.line - gr.home_score::numeric) > 0 then 'won'
                when (gr.away_score::numeric + p.line - gr.home_score::numeric) < 0 then 'lost'
                else 'push'
              end
            when p.side = g.home_abbr then
              case
                when (gr.home_score::numeric + p.line - gr.away_score::numeric) > 0 then 'won'
                when (gr.home_score::numeric + p.line - gr.away_score::numeric) < 0 then 'lost'
                else 'push'
              end
            else null
          end
        else null
      end as new_status,
      p.price
    from public.picks p
    join public.games g on g.game_id = p.game_id
    left join public.game_results gr on gr.game_id = p.game_id
    where p.status = 'pending'
      and (gr.game_id is not null or g.status in ('canceled', 'postponed'))
  )
  update public.picks p
  set
    status = c.new_status,
    net_units = case
      when c.new_status = 'won' then
        case
          when c.price > 0 then round(c.price::numeric / 100.0, 4)
          else round(100.0 / abs(c.price)::numeric, 4)
        end
      when c.new_status = 'lost' then -1.0000
      when c.new_status in ('push', 'void') then 0.0000
      else null
    end,
    graded_at = now()
  from calc c
  where p.id = c.id and c.new_status is not null;

  get diagnostics v_graded = row_count;
  return v_graded;
end;
$$;
revoke all on function private.grade_pending_picks() from public, anon, authenticated;

-- Safe parsing helpers for published data
create or replace function private.json_array(p jsonb)
returns jsonb language sql immutable set search_path = '' as $$
  select case when jsonb_typeof(p) = 'array' then p else '[]'::jsonb end;
$$;

create or replace function private.safe_timestamp(p text)
returns timestamptz language plpgsql stable set search_path = '' as $$
begin
  if p is null or p = '' then return null; end if;
  return p::timestamptz;
exception when others then
  return null;
end;
$$;

create or replace function private.whole_number(p text)
returns integer language sql immutable set search_path = '' as $$
  select case when p ~ '^-?[0-9]{1,9}(\.0+)?$' then p::numeric::integer else null end;
$$;

create or replace function private.quote_age(p text)
returns numeric language sql immutable set search_path = '' as $$
  select case when p ~ '^[0-9]{1,9}(\.[0-9]+)?$' then p::numeric else null end;
$$;

alter table public.games add column if not exists league text;

create or replace function private.store_russdex_results(p_games jsonb, p_existing_only boolean default false)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_count integer := 0;
begin
  with raw_results as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      g->>'sport' as sport,
      g->>'event_id' as event_id,
      coalesce(g->'away'->>'abbr', '') as away_abbr,
      coalesce(g->'away'->>'name', g->'away'->>'abbr', '') as away_name,
      coalesce(g->'home'->>'abbr', '') as home_abbr,
      coalesce(g->'home'->>'name', g->'home'->>'abbr', '') as home_name,
      private.safe_timestamp(g->>'start_utc') as start_utc,
      private.whole_number(g->'result'->>'away_score') as away_score,
      private.whole_number(g->'result'->>'home_score') as home_score,
      g->'result'->>'winner_side' as winner_side,
      coalesce(g->'result'->>'end_type', g->'result'->>'status') as end_type,
      ord
    from jsonb_array_elements(private.json_array(p_games)) with ordinality as x(g, ord)
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and jsonb_typeof(g->'result') = 'object'
  ),
  dedup as (
    select distinct on (r.game_id) r.*
    from raw_results r
    where r.away_score >= 0 and r.home_score >= 0
      and (not p_existing_only or exists (
        select 1 from public.games e
        where e.game_id = r.game_id
          and not exists (select 1 from public.game_results gr where gr.game_id = e.game_id)
      ))
    order by r.game_id, r.ord
  ),
  ins_games as (
    insert into public.games (game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc, status, raw_status, updated_at)
    select game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, coalesce(start_utc, now()), 'final', 'FINAL', now()
    from dedup
    on conflict (game_id) do update
      set status = 'final',
          raw_status = 'FINAL',
          updated_at = now()
    returning game_id
  )
  insert into public.game_results (game_id, away_score, home_score, winner_side, end_type, is_void, finalized_at)
  select r.game_id, r.away_score, r.home_score, r.winner_side, r.end_type, false, now()
  from dedup r
  on conflict (game_id) do update
    set away_score = excluded.away_score,
        home_score = excluded.home_score,
        winner_side = excluded.winner_side,
        end_type = excluded.end_type,
        finalized_at = now();
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;

create or replace function private.fetch_russdex_json(p_url text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_status integer;
  v_content text;
begin
  select status, content into v_status, v_content from extensions.http_get(p_url);
  if v_status = 200 and v_content is not null then
    return v_content::jsonb;
  end if;
  return null;
exception when others then
  return null;
end;
$$;

-- Recover results for pending picks whose games are no longer in dashboard.json.
create or replace function private.sync_missing_russdex_results()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_base text := 'https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/';
  v_cache jsonb := '{}'::jsonb;
  v_game public.games%rowtype;
  v_doc jsonb;
  v_url text;
  v_list jsonb;
  v_rows jsonb;
  v_team jsonb;
  v_side text;
  v_opp text;
  v_day text;
  v_utcday text;
  v_candidates jsonb;
  v_away integer;
  v_home integer;
  v_count integer := 0;
  v_n integer;
  v_distinct integer;
  v_i integer;
  v_path text;
  v_comp jsonb;
  v_event jsonb;
  v_a jsonb;
  v_h jsonb;
  v_status jsonb;
  v_espn integer := 0;
begin
  for v_game in
    select g.*
    from public.games g
    where g.start_utc <= now()
      and g.status not in ('canceled', 'postponed')
      and exists (select 1 from public.picks p where p.game_id = g.game_id and p.status = 'pending')
      and not exists (select 1 from public.game_results r where r.game_id = g.game_id)
    order by g.start_utc
  loop
    begin
      v_day := to_char(v_game.start_utc at time zone 'America/New_York', 'YYYY-MM-DD');
      v_utcday := to_char(v_game.start_utc at time zone 'UTC', 'YYYY-MM-DD');

      -- Sport-specific published files
      if v_game.sport in ('soccer', 'ufc', 'ncaaf', 'ncaab') then
        v_url := v_base || case when v_game.sport in ('ncaaf', 'ncaab') then 'college.json' else v_game.sport || '.json' end;
        if not (v_cache ? v_url) then
          v_cache := v_cache || jsonb_build_object(v_url, coalesce(private.fetch_russdex_json(v_url), '{}'::jsonb));
        end if;
        v_doc := v_cache->v_url;
        if v_game.sport in ('ncaaf', 'ncaab') then v_doc := v_doc->v_game.sport; end if;
        select coalesce(jsonb_agg(x.g), '[]'::jsonb) into v_list
        from jsonb_array_elements(private.json_array(v_doc->'cards') || private.json_array(v_doc->'recent')) as x(g)
        where x.g->>'sport' = v_game.sport and x.g->>'event_id' = v_game.event_id;
        v_n := private.store_russdex_results(v_list, true);
        v_count := v_count + v_n;
        if v_n > 0 then continue; end if;

        -- A canceled or postponed game in the sport-specific file voids its picks.
        update public.games
        set status = case when lower(s.st) in ('status_postponed', 'postponed') then 'postponed' else 'canceled' end,
            raw_status = s.st, updated_at = now()
        from (
          select x.g->>'status' as st
          from jsonb_array_elements(v_list) as x(g)
          where lower(coalesce(x.g->>'status', '')) in ('status_postponed','postponed','status_canceled','status_cancelled','canceled','cancelled')
          limit 1
        ) s
        where game_id = v_game.game_id;
        if found then continue; end if;
      end if;

      -- Team history published for the site
      v_candidates := '[]'::jsonb;
      if v_game.sport in ('nba','nfl','nhl','mlb','ncaaf','ncaab','soccer','ufc') then
        v_url := v_base || 'teams/' || v_game.sport || '.json';
        if not (v_cache ? v_url) then
          v_cache := v_cache || jsonb_build_object(v_url, coalesce(private.fetch_russdex_json(v_url), '{}'::jsonb));
        end if;
        v_doc := v_cache->v_url;
        foreach v_side in array array['away','home'] loop
          v_team := v_doc->'teams'->(case when v_side = 'away' then v_game.away_abbr else v_game.home_abbr end);
          v_rows := private.json_array(v_team->'games');
          if v_game.sport = 'soccer' and jsonb_typeof(v_team->'competitions') = 'object' then
            select v_rows || coalesce(jsonb_agg(c.r), '[]'::jsonb) into v_rows
            from jsonb_each(v_team->'competitions') as e(k, val),
                 jsonb_array_elements(private.json_array(e.val->'games')) as c(r);
          end if;
          select v_candidates || coalesce(jsonb_agg(jsonb_build_array(
              case when v_side = 'away' then private.whole_number(r.row->>3) else private.whole_number(r.row->>4) end,
              case when v_side = 'away' then private.whole_number(r.row->>4) else private.whole_number(r.row->>3) end
            )), '[]'::jsonb)
          into v_candidates
          from jsonb_array_elements(v_rows) as r(row)
          where jsonb_typeof(r.row) = 'array'
            and r.row->>0 = v_day
            and (r.row->>1) in (
              case when v_side = 'away' then v_game.home_abbr else v_game.away_abbr end,
              case when v_side = 'away' then v_game.home_name else v_game.away_name end
            )
            and private.whole_number(r.row->>3) >= 0
            and private.whole_number(r.row->>4) >= 0;
        end loop;
      end if;

      -- UFC fighter histories identify fights by the same event id.
      if jsonb_array_length(v_candidates) = 0 and v_game.sport = 'ufc' then
        for v_i in 0..7 loop
          v_url := v_base || 'teams/profiles/ufc-' || v_i || '.json';
          if not (v_cache ? v_url) then
            v_cache := v_cache || jsonb_build_object(v_url, coalesce(private.fetch_russdex_json(v_url), '{}'::jsonb));
          end if;
          v_doc := v_cache->v_url;
          foreach v_side in array array['away','home'] loop
            v_team := v_doc->'teams'->(case when v_side = 'away' then v_game.away_abbr else v_game.home_abbr end);
            select v_candidates || coalesce(jsonb_agg(jsonb_build_array(
                case
                  when f.fight->>'result' in ('D','DRAW') then 0
                  when (v_side = 'away') = (f.fight->>'result' = 'W') then 1
                  else 0 end,
                case
                  when f.fight->>'result' in ('D','DRAW') then 0
                  when (v_side = 'home') = (f.fight->>'result' = 'W') then 1
                  else 0 end
              )), '[]'::jsonb)
            into v_candidates
            from jsonb_array_elements(private.json_array(v_team->'fights')) as f(fight)
            where f.fight->>'id' = v_game.event_id
              and f.fight->>'result' in ('W','L','D','DRAW');
          end loop;
          if jsonb_array_length(v_candidates) > 0 then exit; end if;
        end loop;
      end if;

      -- Last resort: the same free ESPN scoreboard the site uses for live scores.
      if jsonb_array_length(v_candidates) = 0 and v_espn < 12 then
        v_path := case v_game.sport
          when 'nba' then 'basketball/nba'
          when 'nfl' then 'football/nfl'
          when 'nhl' then 'hockey/nhl'
          when 'mlb' then 'baseball/mlb'
          when 'ncaaf' then 'football/college-football'
          when 'ncaab' then 'basketball/mens-college-basketball'
          when 'ufc' then 'mma/ufc'
          when 'soccer' then case when v_game.league ~ '^[a-z]{3,5}\.[a-z0-9.]{1,20}$' then 'soccer/' || v_game.league else null end
          else null end;
        if v_path is not null then
          foreach v_opp in array (case when v_day = v_utcday then array[v_day] else array[v_day, v_utcday] end) loop
            v_url := 'https://site.web.api.espn.com/apis/site/v2/sports/' || v_path || '/scoreboard?dates=' || replace(v_opp, '-', '') ||
              case when v_game.sport = 'ncaaf' then '&groups=80&limit=400'
                   when v_game.sport = 'ncaab' then '&groups=50&limit=400'
                   else '&limit=100' end;
            if not (v_cache ? v_url) then
              v_espn := v_espn + 1;
              v_cache := v_cache || jsonb_build_object(v_url, coalesce(private.fetch_russdex_json(v_url), '{}'::jsonb));
            end if;
            for v_event in select e from jsonb_array_elements(private.json_array(v_cache->v_url->'events')) e loop
              for v_comp in select c from jsonb_array_elements(private.json_array(v_event->'competitions')) c loop
                if (v_game.sport = 'ufc' and v_comp->>'id' = v_game.event_id)
                   or (v_game.sport <> 'ufc' and v_event->>'id' = v_game.event_id) then
                  v_status := coalesce(v_comp->'status'->'type', v_event->'status'->'type');
                  select c into v_a from jsonb_array_elements(private.json_array(v_comp->'competitors')) c where c->>'homeAway' = 'away' limit 1;
                  select c into v_h from jsonb_array_elements(private.json_array(v_comp->'competitors')) c where c->>'homeAway' = 'home' limit 1;
                  if v_a is not null and v_h is not null and v_status->>'completed' = 'true' then
                    if v_game.sport = 'ufc' then
                      if v_status->>'name' = 'STATUS_FINAL' then
                        v_candidates := v_candidates || jsonb_build_array(jsonb_build_array(
                          case when v_a->>'winner' = 'true' then 1 else 0 end,
                          case when v_h->>'winner' = 'true' then 1 else 0 end));
                      end if;
                    elsif (v_game.sport = 'soccer' and v_status->>'name' = 'STATUS_FULL_TIME')
                       or (v_game.sport <> 'soccer' and v_status->>'name' like '%FINAL%') then
                      if private.whole_number(v_a->>'score') >= 0 and private.whole_number(v_h->>'score') >= 0 then
                        v_candidates := v_candidates || jsonb_build_array(jsonb_build_array(
                          private.whole_number(v_a->>'score'), private.whole_number(v_h->>'score')));
                      end if;
                    end if;
                  end if;
                end if;
              end loop;
            end loop;
            if jsonb_array_length(v_candidates) > 0 then exit; end if;
          end loop;
        end if;
      end if;

      -- Only grade when every matching source row agrees (avoids doubleheaders).
      select count(distinct c), min((c->>0)::integer), min((c->>1)::integer)
      into v_distinct, v_away, v_home
      from jsonb_array_elements(v_candidates) c;

      -- If two known games involve the same teams on the same day, don't guess from team history.
      if v_distinct = 1 then
        if exists (
          select 1 from public.games o
          where o.game_id <> v_game.game_id and o.sport = v_game.sport
            and o.away_abbr = v_game.away_abbr and o.home_abbr = v_game.home_abbr
            and (o.start_utc at time zone 'America/New_York')::date = (v_game.start_utc at time zone 'America/New_York')::date
        ) and v_game.sport <> 'ufc' then
          continue;
        end if;
        insert into public.game_results (game_id, away_score, home_score, winner_side, end_type, is_void, finalized_at)
        values (v_game.game_id, v_away, v_home,
          case when v_home > v_away then 'home' when v_away > v_home then 'away' else 'draw' end,
          null, false, now())
        on conflict (game_id) do nothing;
        update public.games set status = 'final', raw_status = 'FINAL', updated_at = now()
        where game_id = v_game.game_id;
        v_count := v_count + 1;
      end if;
    exception when others then
      -- A malformed fallback must not stop the main sync or other games.
      raise warning 'Russdex fallback result lookup failed for %: %', v_game.game_id, sqlerrm;
    end;
  end loop;
  return v_count;
end;
$$;

-- 8. Sync function pulling public model-data/dashboard.json directly (no secret needed)
create or replace function private.apply_russdex_dashboard(v_dash jsonb)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_games integer := 0;
  v_quotes integer := 0;
  v_results integer := 0;
  v_now timestamptz := now();
  v_published timestamptz;
begin
  v_published := private.safe_timestamp(coalesce(v_dash->'meta'->>'generated_at_et', v_dash->'meta'->>'generated_at'));

  -- Upsert games from slate
  with raw_slate as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      g->>'sport' as sport,
      g->>'event_id' as event_id,
      coalesce(g->'away'->>'abbr', '') as away_abbr,
      coalesce(g->'away'->>'name', g->'away'->>'abbr', '') as away_name,
      coalesce(g->'home'->>'abbr', '') as home_abbr,
      coalesce(g->'home'->>'name', g->'home'->>'abbr', '') as home_name,
      (g->>'start_utc')::timestamptz as start_utc,
      coalesce(g->>'status', '') as raw_status,
      g->'soccer'->>'league' as league
    from jsonb_array_elements(private.json_array(v_dash->'slate')) g
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and g->>'start_utc' is not null
  ),
  dedup_slate as (
    select distinct on (game_id) *
    from raw_slate
    order by game_id, start_utc desc
  )
  insert into public.games (game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc, status, raw_status, updated_at, league)
  select
    game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc,
    case
      when lower(raw_status) in ('status_final', 'final', 'ft', 'status_full_time', 'status_final_aet', 'status_final_pen') then 'final'
      when lower(raw_status) in ('status_postponed', 'postponed') then 'postponed'
      when lower(raw_status) in ('status_canceled', 'status_cancelled', 'canceled', 'cancelled') then 'canceled'
      when lower(raw_status) like '%progress%' or lower(raw_status) in ('live', 'status_halftime', 'halftime') then 'live'
      when lower(raw_status) in ('status_scheduled', 'scheduled') then
        case when start_utc <= v_now then 'live' else 'scheduled' end
      else
        case when start_utc <= v_now then 'live' else 'scheduled' end
    end,
    raw_status,
    v_now,
    league
  from dedup_slate
  on conflict (game_id) do update
    set away_abbr = excluded.away_abbr,
        away_name = excluded.away_name,
        home_abbr = excluded.home_abbr,
        home_name = excluded.home_name,
        start_utc = excluded.start_utc,
        status = case when public.games.status = 'final' then 'final' else excluded.status end,
        raw_status = excluded.raw_status,
        league = coalesce(excluded.league, public.games.league),
        updated_at = v_now;
  get diagnostics v_games = row_count;

  -- Upsert quotes from slate[*].markets[*].best.
  -- Freshness comes from the published dashboard and the quote's own age, never from sync time.
  with source_quotes as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      g->>'sport' as sport,
      g->'away'->>'abbr' as away_abbr,
      g->'home'->>'abbr' as home_abbr,
      m->>'market' as market,
      case
        when g->>'sport' = 'soccer' and m->>'market' = 'moneyline' and upper(b->>'side') = 'DRAW' then 'DRAW'
        else b->>'side'
      end as side,
      case when (b->>'line') ~ '^-?[0-9]{1,9}(\.[0-9]+)?$' then (b->>'line')::numeric else null end as line,
      private.whole_number(b->>'price') as price,
      coalesce(nullif(b->>'book_display', ''), nullif(b->>'book', ''), 'Market') as book,
      (
        lower(coalesce(b->>'stale', '')) = 'true'
        or lower(coalesce(m->>'stale', '')) = 'true'
        or coalesce(bk.stale, false)
      ) as source_stale,
      v_published - make_interval(secs => (
        coalesce(greatest(private.quote_age(b->>'quote_age_min'), bk.age), 0) * 60
      )::double precision) as quote_time
    from jsonb_array_elements(private.json_array(v_dash->'slate')) g,
         jsonb_array_elements(private.json_array(g->'markets')) m,
         jsonb_array_elements(private.json_array(m->'best')) b
    left join lateral (
      select
        bool_or(lower(coalesce(k->>'stale', '')) = 'true') as stale,
        max(private.quote_age(k->>'quote_age_min')) as age
      from jsonb_array_elements(private.json_array(m->'books')) k
      where lower(k->>'book') in (
        lower(nullif(b->>'book_display', '')),
        lower(nullif(b->>'book', ''))
      )
    ) bk on true
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and g->>'start_utc' is not null
      and (m->>'market') in ('moneyline', 'spread', 'total')
      and (b->>'side') is not null
  ),
  raw_quotes as (
    select
      game_id, market, side, line, price, book,
      (
        source_stale
        or quote_time is null
        or quote_time < v_now - interval '90 minutes'
        or v_published > v_now + interval '5 minutes'
      ) as is_stale,
      coalesce(quote_time, 'epoch'::timestamptz) as quote_time
    from source_quotes
    where price is not null
      and (price <= -100 or price >= 100)
      and (market = 'moneyline' or line is not null)
      and (
        (market in ('moneyline', 'spread') and side in (away_abbr, home_abbr))
        or (market = 'moneyline' and sport = 'soccer' and side = 'DRAW')
        or (market = 'total' and side in ('over', 'under'))
      )
  ),
  dedup_quotes as (
    select distinct on (game_id, market, side) *
    from raw_quotes
    order by game_id, market, side, is_stale asc, quote_time desc
  )
  insert into public.quotes (game_id, market, side, line, price, book, is_stale, captured_at, updated_at)
  select game_id, market, side, line, price, book, is_stale, quote_time, quote_time
  from dedup_quotes
  on conflict (game_id, market, side) do update
    set line = excluded.line,
        price = excluded.price,
        book = excluded.book,
        is_stale = excluded.is_stale,
        captured_at = excluded.captured_at,
        updated_at = excluded.updated_at;
  get diagnostics v_quotes = row_count;

  -- Quotes removed from the published slate are no longer available.
  update public.quotes q
  set is_stale = true
  where not q.is_stale
    and not exists (
      select 1
      from jsonb_array_elements(private.json_array(v_dash->'slate')) g,
           jsonb_array_elements(private.json_array(g->'markets')) m,
           jsonb_array_elements(private.json_array(m->'best')) b
      where (g->>'sport') || ':' || (g->>'event_id') = q.game_id
        and m->>'market' = q.market
        and (
          b->>'side' = q.side
          or (g->>'sport' = 'soccer' and q.market = 'moneyline' and q.side = 'DRAW' and upper(b->>'side') = 'DRAW')
        )
        and (private.whole_number(b->>'price') <= -100 or private.whole_number(b->>'price') >= 100)
        and (q.market = 'moneyline' or (b->>'line') ~ '^-?[0-9]{1,9}(\.[0-9]+)?$')
    );

  -- Same-day finals are on the slate; earlier finals are in recent.
  -- Prefer the slate, as the site does, and use recent for everything else.
  v_results := private.store_russdex_results(
    (
      select coalesce(jsonb_agg(x.g order by x.priority, x.ord), '[]'::jsonb)
      from (
        select g, 1 as priority, ord
        from jsonb_array_elements(private.json_array(v_dash->'slate')) with ordinality a(g, ord)
        union all
        select g, 2 as priority, ord
        from jsonb_array_elements(private.json_array(v_dash->'recent')) with ordinality b(g, ord)
      ) x
      where jsonb_typeof(x.g->'result') = 'object'
    ),
    false
  );

  return jsonb_build_object('games_upserted', v_games, 'quotes_upserted', v_quotes, 'results_upserted', v_results);
end;
$$;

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
  v_games := (v_applied->>'games_upserted')::integer;
  v_quotes := (v_applied->>'quotes_upserted')::integer;
  v_results := (v_applied->>'results_upserted')::integer;

  -- Grade stored results first, then look for results of any remaining pending picks.
  v_graded := private.grade_pending_picks();
  v_results := v_results + private.sync_missing_russdex_results();
  v_graded := v_graded + private.grade_pending_picks();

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

revoke all on function private.json_array(jsonb) from public, anon, authenticated;
revoke all on function private.safe_timestamp(text) from public, anon, authenticated;
revoke all on function private.whole_number(text) from public, anon, authenticated;
revoke all on function private.quote_age(text) from public, anon, authenticated;
revoke all on function private.store_russdex_results(jsonb, boolean) from public, anon, authenticated;
revoke all on function private.fetch_russdex_json(text) from public, anon, authenticated;
revoke all on function private.sync_missing_russdex_results() from public, anon, authenticated;
revoke all on function private.apply_russdex_dashboard(jsonb) from public, anon, authenticated;
revoke all on function private.sync_russdex_from_github() from public, anon, authenticated;

-- 9. Schedule pg_cron every 10 minutes
do $$
begin
  perform cron.unschedule('russdex-sync-github');
exception when others then
  null;
end $$;

select cron.schedule(
  'russdex-sync-github',
  '*/10 * * * *',
  'select private.sync_russdex_from_github();'
);

