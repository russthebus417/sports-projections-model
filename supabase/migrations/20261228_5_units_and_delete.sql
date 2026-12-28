-- Units on picks (0.5 to 5), deleting a pick before the game starts, and units won and lost on profiles.
-- Run once in the Supabase SQL editor, after 20261228_4_profiles.sql. Safe to run twice.

do $$ begin
  if to_regclass('private.market_refs') is null then raise exception 'Run 20261228_4_profiles.sql first, then this file.'; end if;
end $$;

-- 1. Units: what the pick risks. Picks posted before this count as 1 unit. ------------------------------------------------
alter table public.picks add column if not exists units numeric(3, 1) not null default 1;
alter table public.picks drop constraint if exists picks_units_range;
alter table public.picks add constraint picks_units_range check (units between 0.5 and 5 and units * 2 = trunc(units * 2));

create table if not exists private.deleted_picks (
  pick_id uuid primary key,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  posted_at timestamptz not null
);
alter table private.deleted_picks enable row level security;
revoke all on private.deleted_picks from public, anon, authenticated;
create index if not exists idx_deleted_picks_user on private.deleted_picks (user_id, posted_at desc);

-- The older five-part version has to go, or calls that leave units out would match both.
drop function if exists public.post_pick(text, text, text, integer, numeric);
create or replace function public.post_pick(
  p_game_id text,
  p_market text,
  p_side text,
  p_displayed_price integer,
  p_displayed_line numeric default null,
  p_units numeric default 1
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

  if p_units is null or p_units < 0.5 or p_units > 5 or p_units * 2 <> trunc(p_units * 2) then
    raise exception 'INVALID_UNITS: Choose between 0.5 and 5 units.';
  end if;

  v_day_start := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York';
  select count(*) into v_today_count
  from public.picks
  where user_id = v_uid and created_at >= v_day_start;
  -- Deleted picks still count, so deleting is not a way around the daily limit.
  select v_today_count + count(*) into v_today_count
  from private.deleted_picks d where d.user_id = v_uid and d.posted_at >= v_day_start;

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
    user_id, game_id, sport, market, side, line, price, book, units, created_at
  )
  values (
    v_uid, v_game.game_id, v_game.sport, v_quote.market, v_quote.side,
    v_quote.line, v_quote.price, v_quote.book, p_units, now()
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
    'units', v_pick.units,
    'status', v_pick.status,
    'created_at', v_pick.created_at
  );
exception
  when unique_violation then
    raise exception 'ALREADY_PICKED: You already posted a % pick on this game.', p_market;
end;
$$;
revoke all on function public.post_pick(text, text, text, integer, numeric, numeric) from public, anon, authenticated;
grant execute on function public.post_pick(text, text, text, integer, numeric, numeric) to authenticated;

create or replace function private.finish_pick()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  v_game public.games%rowtype;
  v_result public.game_results%rowtype;
begin
  if old.status <> 'pending' or new.status = 'pending' then return new; end if;
  new.net_units := round(new.net_units * new.units, 4);      -- grading works out one unit; this pick's own stake counts
  if new.status = 'void' then
    if new.rx_side is not null then new.rx_status := 'void'; new.rx_units := 0; end if;
    return new;
  end if;
  select * into v_game from public.games where game_id = new.game_id;
  select * into v_result from public.game_results where game_id = new.game_id;
  if new.rx_side is not null then
    new.rx_status := private.grade_side(new.sport, new.market, new.rx_side, new.rx_line, v_game.away_abbr, v_game.home_abbr, v_result.away_score, v_result.home_score);
    new.rx_units := round(private.price_units(new.rx_status, new.rx_price) * new.units, 4);      -- Russdex is compared at the same stake
  end if;
  if new.close_prob is not null then
    if new.market = 'moneyline' or new.close_line is not distinct from new.market_line then
      new.line_move := case when new.open_prob is null then null when new.close_prob - new.open_prob > 0.005 then 1 when new.close_prob - new.open_prob < -0.005 then -1 else 0 end;
    else
      new.line_move := case when (new.close_line > new.market_line) = (new.market = 'total' and new.side = 'over') then 1 else -1 end;
    end if;
  end if;
  return new;
end;
$$;
revoke all on function private.finish_pick() from public, anon, authenticated;

-- 2. Deleting your own pick, only before the game starts -------------------------------------------------------------------
create or replace function public.delete_pick(p_pick_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_pick public.picks%rowtype;
  v_game public.games%rowtype;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_pick from public.picks where id = p_pick_id and user_id = v_uid for update;
  if not found then raise exception 'PICK_NOT_FOUND: That pick is already gone.'; end if;
  select * into v_game from public.games where game_id = v_pick.game_id;
  if v_pick.status <> 'pending' or v_game.status in ('live', 'final') or v_game.start_utc <= now() then
    raise exception 'GAME_STARTED: This game has started, so the pick stays on your record.';
  end if;
  -- A report about this person still needs a look, so point it at their profile.
  update public.reports r set target_type = 'profile', target_id = v_uid
  where r.status = 'open' and r.target_type = 'pick' and r.target_id = v_pick.id
    and not exists (select 1 from public.reports o where o.reporter_id = r.reporter_id and o.target_type = 'profile' and o.target_id = v_uid);
  insert into private.deleted_picks (pick_id, user_id, posted_at) values (v_pick.id, v_uid, v_pick.created_at) on conflict do nothing;
  delete from private.deleted_picks d where d.user_id = v_uid and d.posted_at < now() - interval '3 days';
  delete from public.picks where id = v_pick.id;
  return true;
end;
$$;
revoke all on function public.delete_pick(uuid) from public, anon, authenticated;
grant execute on function public.delete_pick(uuid) to authenticated;

-- 3. Profile and feed, now with units -------------------------------------------------------------------------------------
create or replace function public.get_profile(p_username text)
returns jsonb language sql stable security invoker set search_path = '' as $$
  with who as (
    select * from public.profiles p where p.username_lower = lower(coalesce(p_username, '')) and not p.is_banned
  ),
  done as (
    select p.*, p.status in ('won', 'lost') as decided from public.picks p join who on who.user_id = p.user_id where p.status in ('won', 'lost', 'push')
  ),
  tally as (
    select k, name, count(*) filter (where status = 'won') as w, count(*) filter (where status = 'lost') as l, count(*) filter (where status = 'push') as p, round(sum(net_units), 2) as units
    from (select 'sport' as k, sport as name, status, net_units from done union all select 'market', market, status, net_units from done) t group by k, name
  )
  select case when not exists (select 1 from who) then null else jsonb_build_object(
    'user', (select jsonb_build_object('user_id', user_id, 'username', username, 'bio', bio, 'favorite_team', favorite_team, 'avatar_version', avatar_version, 'avatar_locked', avatar_locked, 'created_at', created_at,
              'followers', (select count(*) from public.follows f where f.followed_id = who.user_id), 'following', (select count(*) from public.follows f where f.follower_id = who.user_id)) from who),
    'pending', (select count(*) from public.picks p join who on who.user_id = p.user_id where p.status = 'pending'),
    'total', (select jsonb_build_object('w', count(*) filter (where status = 'won'), 'l', count(*) filter (where status = 'lost'), 'p', count(*) filter (where status = 'push'), 'units', round(coalesce(sum(net_units), 0), 2),
                'units_won', round(coalesce(sum(net_units) filter (where status = 'won'), 0), 2), 'units_lost', round(coalesce(-sum(net_units) filter (where status = 'lost'), 0), 2), 'risked', round(coalesce(sum(units) filter (where status in ('won', 'lost')), 0), 1)) from done),
    'books', (select jsonb_build_object('n', count(*), 'w', count(*) filter (where status = 'won'), 'expected', round(coalesce(sum(market_prob), 0), 2),
                'moved_n', (select count(*) from done where line_move is not null), 'moved_for', (select count(*) from done where line_move = 1), 'moved_against', (select count(*) from done where line_move = -1))
              from done where decided and market_prob is not null),
    'russdex', (select jsonb_build_object('n', count(*),
                'you', jsonb_build_object('w', count(*) filter (where status = 'won'), 'l', count(*) filter (where status = 'lost'), 'p', count(*) filter (where status = 'push'), 'units', round(coalesce(sum(net_units), 0), 2)),
                'rx', jsonb_build_object('w', count(*) filter (where rx_status = 'won'), 'l', count(*) filter (where rx_status = 'lost'), 'p', count(*) filter (where rx_status = 'push'), 'units', round(coalesce(sum(rx_units), 0), 2)),
                'agree', count(*) filter (where side = rx_side), 'agree_w', count(*) filter (where side = rx_side and status = 'won'), 'agree_l', count(*) filter (where side = rx_side and status = 'lost'),
                'differ', count(*) filter (where side <> rx_side), 'differ_you', count(*) filter (where side <> rx_side and status = 'won'), 'differ_rx', count(*) filter (where side <> rx_side and rx_status = 'won'))
                from done where rx_status in ('won', 'lost', 'push')),
    'sports', (select coalesce(jsonb_agg(jsonb_build_object('name', name, 'w', w, 'l', l, 'p', p, 'units', units) order by w + l + p desc, name), '[]'::jsonb) from tally where k = 'sport'),
    'markets', (select coalesce(jsonb_agg(jsonb_build_object('name', name, 'w', w, 'l', l, 'p', p, 'units', units) order by w + l + p desc, name), '[]'::jsonb) from tally where k = 'market'),
    'curve', (select coalesce(jsonb_agg(jsonb_build_array(status, net_units, rx_units) order by graded_at, created_at, id), '[]'::jsonb)
              from (select * from done order by graded_at desc, created_at desc, id desc limit 300) z)
  ) end;
$$;
revoke all on function public.get_profile(text) from public;
grant execute on function public.get_profile(text) to anon, authenticated;

drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(
  p_mode text default 'latest', p_limit integer default 20, p_before_created_at timestamptz default null,
  p_before_id uuid default null, p_game_id text default null, p_username text default null
)
returns table (
  id uuid, user_id uuid, username text, avatar_version bigint, game_id text, sport text, away_abbr text, home_abbr text, start_utc timestamptz, game_status text,
  market text, side text, line numeric, price integer, book text, status text, net_units numeric, away_score integer, home_score integer,
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units
  from public.picks p
  join public.profiles pr on pr.user_id = p.user_id
  join public.games g on g.game_id = p.game_id
  left join public.game_results gr on gr.game_id = p.game_id
  where not pr.is_banned
    and (
      p_mode = 'latest'
      or (p_mode = 'following' and exists (select 1 from public.follows f where f.follower_id = (select auth.uid()) and f.followed_id = p.user_id))
      or (p_mode = 'game' and p.game_id = p_game_id)
      or (p_mode = 'user' and pr.username_lower = lower(coalesce(p_username, '')))
    )
    and (p_before_created_at is null or (p.created_at, p.id) < (p_before_created_at, coalesce(p_before_id, 'ffffffff-ffff-ffff-ffff-ffffffffffff'::uuid)))
  order by p.created_at desc, p.id desc
  limit greatest(1, least(coalesce(p_limit, 20), 20));
$$;
revoke all on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) from public;
grant execute on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) to anon, authenticated;

notify pgrst, 'reload schema';
