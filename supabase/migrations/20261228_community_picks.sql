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
    join public.game_results gr on gr.game_id = p.game_id
    where p.status = 'pending'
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

-- 8. Sync function pulling public model-data/dashboard.json directly (no secret needed)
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
  v_games integer := 0;
  v_quotes integer := 0;
  v_results integer := 0;
  v_graded integer := 0;
  v_run_id bigint;
  v_now timestamptz := now();
begin
  insert into private.sync_runs (started_at, status) values (v_now, 'running') returning id into v_run_id;

  select status, content into v_status, v_content
  from extensions.http_get(v_url);

  if v_status <> 200 or v_content is null then
    update private.sync_runs set finished_at = now(), status = 'error', error = 'HTTP ' || coalesce(v_status::text, 'null') where id = v_run_id;
    return jsonb_build_object('ok', false, 'status', v_status);
  end if;

  v_dash := v_content::jsonb;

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
      coalesce(g->>'status', '') as raw_status
    from jsonb_array_elements(coalesce(v_dash->'slate', '[]'::jsonb)) g
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and g->>'start_utc' is not null
  ),
  dedup_slate as (
    select distinct on (game_id) *
    from raw_slate
    order by game_id, start_utc desc
  )
  insert into public.games (game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc, status, raw_status, updated_at)
  select
    game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc,
    case
      when lower(raw_status) in ('status_final', 'final', 'ft', 'status_full_time') then 'final'
      when lower(raw_status) in ('status_postponed', 'postponed') then 'postponed'
      when lower(raw_status) in ('status_canceled', 'canceled', 'cancelled') then 'canceled'
      when lower(raw_status) like '%progress%' or lower(raw_status) in ('live', 'status_halftime', 'halftime') then 'live'
      when lower(raw_status) in ('status_scheduled', 'scheduled') then
        case when start_utc <= v_now then 'live' else 'scheduled' end
      else
        case when start_utc <= v_now then 'live' else 'scheduled' end
    end,
    raw_status,
    v_now
  from dedup_slate
  on conflict (game_id) do update
    set away_abbr = excluded.away_abbr,
        away_name = excluded.away_name,
        home_abbr = excluded.home_abbr,
        home_name = excluded.home_name,
        start_utc = excluded.start_utc,
        status = case when public.games.status = 'final' then 'final' else excluded.status end,
        raw_status = excluded.raw_status,
        updated_at = v_now;
  get diagnostics v_games = row_count;

  -- Upsert quotes from slate[*].markets[*].best
  with raw_quotes as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      m->>'market' as market,
      b->>'side' as side,
      case when (b->>'line') is null or (b->>'line') = '' then null else (b->>'line')::numeric end as line,
      (b->>'price')::integer as price,
      coalesce(nullif(b->>'book_display', ''), nullif(b->>'book', ''), 'Market') as book,
      coalesce((b->>'stale')::boolean, false) as is_stale
    from jsonb_array_elements(coalesce(v_dash->'slate', '[]'::jsonb)) g,
         jsonb_array_elements(coalesce(g->'markets', '[]'::jsonb)) m,
         jsonb_array_elements(coalesce(m->'best', '[]'::jsonb)) b
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and g->>'start_utc' is not null
      and (m->>'market') in ('moneyline', 'spread', 'total')
      and (b->>'side') is not null
      and (b->>'price') ~ '^-?[0-9]+$'
      and ((b->>'price')::integer <= -100 or (b->>'price')::integer >= 100)
      and ((m->>'market') = 'moneyline' or ((b->>'line') is not null and (b->>'line') <> ''))
  ),
  dedup_quotes as (
    select distinct on (game_id, market, side) *
    from raw_quotes
    order by game_id, market, side, is_stale asc
  )
  insert into public.quotes (game_id, market, side, line, price, book, is_stale, captured_at, updated_at)
  select game_id, market, side, line, price, book, is_stale, v_now, v_now
  from dedup_quotes
  on conflict (game_id, market, side) do update
    set line = excluded.line,
        price = excluded.price,
        book = excluded.book,
        is_stale = excluded.is_stale,
        updated_at = v_now;
  get diagnostics v_quotes = row_count;

  -- Upsert final games from recent
  with raw_recent as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      g->>'sport' as sport,
      g->>'event_id' as event_id,
      coalesce(g->'away'->>'abbr', '') as away_abbr,
      coalesce(g->'away'->>'name', g->'away'->>'abbr', '') as away_name,
      coalesce(g->'home'->>'abbr', '') as home_abbr,
      coalesce(g->'home'->>'name', g->'home'->>'abbr', '') as home_name,
      coalesce((g->>'start_utc')::timestamptz, v_now) as start_utc,
      (g->'result'->>'away_score')::integer as away_score,
      (g->'result'->>'home_score')::integer as home_score,
      g->'result'->>'winner_side' as winner_side,
      g->'result'->>'end_type' as end_type
    from jsonb_array_elements(coalesce(v_dash->'recent', '[]'::jsonb)) g
    where g->>'sport' is not null
      and g->>'event_id' is not null
      and g->'result' is not null
      and (g->'result'->>'away_score') ~ '^[0-9]+$'
      and (g->'result'->>'home_score') ~ '^[0-9]+$'
  ),
  dedup_recent as (
    select distinct on (game_id) *
    from raw_recent
    order by game_id, start_utc desc
  ),
  ins_games as (
    insert into public.games (game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc, status, raw_status, updated_at)
    select game_id, sport, event_id, away_abbr, away_name, home_abbr, home_name, start_utc, 'final', 'FINAL', v_now
    from dedup_recent
    on conflict (game_id) do update
      set status = 'final',
          raw_status = 'FINAL',
          updated_at = v_now
    returning game_id
  )
  insert into public.game_results (game_id, away_score, home_score, winner_side, end_type, is_void, finalized_at)
  select r.game_id, r.away_score, r.home_score, r.winner_side, r.end_type, false, v_now
  from dedup_recent r
  on conflict (game_id) do update
    set away_score = excluded.away_score,
        home_score = excluded.home_score,
        winner_side = excluded.winner_side,
        end_type = excluded.end_type,
        finalized_at = v_now;
  get diagnostics v_results = row_count;

  -- Grade any pending picks
  v_graded := private.grade_pending_picks();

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

