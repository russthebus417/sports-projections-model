-- Live picks: a pick on a game that is being played, at the sportsbook's live line at that moment.
-- The database reads the score and the live line itself, from ESPN's public game page, so nobody can send a made-up or old price.

alter table public.picks add column if not exists live boolean not null default false;
alter table public.picks add column if not exists live_away_score integer;
alter table public.picks add column if not exists live_home_score integer;
alter table public.picks add column if not exists live_detail text;

-- One pregame pick and one live pick for each market of a game.
alter table public.picks drop constraint if exists picks_user_id_game_id_market_key;
alter table public.picks drop constraint if exists picks_one_per_market;
alter table public.picks add constraint picks_one_per_market unique (user_id, game_id, market, live);

create table if not exists private.live_quotes (
  game_id text primary key references public.games(game_id) on delete cascade,
  fetched_at timestamptz not null default now(),
  state text, detail text, away_score integer, home_score integer,
  quotes jsonb not null default '[]'::jsonb
);
alter table private.live_quotes enable row level security;
revoke all on private.live_quotes from public, anon, authenticated;

create or replace function private.american(p text) returns integer language sql immutable set search_path to '' as $$
  select case when upper(trim(p)) = 'EVEN' then 100 when p ~ '^[+-]?[0-9]{3,6}$' and abs(p::integer) >= 100 then p::integer end;
$$;
create or replace function private.live_number(p text) returns numeric language sql immutable set search_path to '' as $$
  select case when upper(trim(p)) in ('PK', 'EVEN') then 0 when regexp_replace(p, '^[ouOU]', '') ~ '^[+-]?[0-9]{1,3}(\.[0-9]+)?$' then regexp_replace(p, '^[ouOU]', '')::numeric end;
$$;

-- ESPN's game page as {state, detail, away_score, home_score, quotes}. Pure, so it can be tested without the network.
create or replace function private.read_live_page(p_page jsonb, p_away text, p_home text, p_sport text) returns jsonb
language plpgsql immutable set search_path to '' as $$
declare
  v_comp jsonb := p_page->'header'->'competitions'->0;
  v_book jsonb; v_away integer; v_home integer; v_quotes jsonb;
begin
  if v_comp is null then return null; end if;
  select private.whole_number(t->>'score') into v_away from jsonb_array_elements(private.json_array(v_comp->'competitors')) t where t->>'homeAway' = 'away' limit 1;
  select private.whole_number(t->>'score') into v_home from jsonb_array_elements(private.json_array(v_comp->'competitors')) t where t->>'homeAway' = 'home' limit 1;
  select b into v_book from jsonb_array_elements(private.json_array(p_page->'pickcenter')) b
  where b->'moneyline'->'home' ? 'live' or b->'pointSpread'->'home' ? 'live' or b->'total'->'over' ? 'live' limit 1;
  select coalesce(jsonb_agg(jsonb_build_object('market', x.market, 'side', x.side, 'line', x.line, 'price', x.price, 'book', coalesce(v_book->'provider'->>'name', 'DraftKings')) order by x.o), '[]'::jsonb) into v_quotes
  from (
    select 1 o, 'spread' market, p_away side, private.live_number(v_book->'pointSpread'->'away'->'live'->>'line') line, private.american(v_book->'pointSpread'->'away'->'live'->>'odds') price
    union all select 2, 'spread', p_home, private.live_number(v_book->'pointSpread'->'home'->'live'->>'line'), private.american(v_book->'pointSpread'->'home'->'live'->>'odds')
    union all select 3, 'total', 'over', private.live_number(v_book->'total'->'over'->'live'->>'line'), private.american(v_book->'total'->'over'->'live'->>'odds')
    union all select 4, 'total', 'under', private.live_number(v_book->'total'->'under'->'live'->>'line'), private.american(v_book->'total'->'under'->'live'->>'odds')
    union all select 5, 'moneyline', p_away, null, private.american(v_book->'moneyline'->'away'->'live'->>'odds')
    union all select 6, 'moneyline', 'DRAW', null, case when p_sport = 'soccer' then private.american(v_book->'moneyline'->'draw'->'live'->>'odds') end
    union all select 7, 'moneyline', p_home, null, private.american(v_book->'moneyline'->'home'->'live'->>'odds')
  ) x
  -- Near-certain sides are left out: -1000 or shorter is not a pick anyone learns from.
  where x.price > -1000 and x.price <= 10000 and (x.market = 'moneyline' or x.line is not null);
  return jsonb_build_object('state', v_comp->'status'->'type'->>'state', 'detail', left(v_comp->'status'->'type'->>'shortDetail', 40),
    'away_score', v_away, 'home_score', v_home, 'quotes', v_quotes);
end;
$$;

-- The latest live line, at most p_age old. One read is shared by everyone looking at the same game.
create or replace function private.live_line(p_game_id text, p_age interval) returns private.live_quotes
language plpgsql security definer set search_path to '' as $$
declare
  v_game public.games%rowtype; v_row private.live_quotes%rowtype; v_path text; v_page jsonb; v_read jsonb;
begin
  select * into v_game from public.games where game_id = p_game_id;
  if not found then raise exception 'GAME_NOT_FOUND: Game not found in synced slate.'; end if;
  if v_game.status in ('final', 'canceled', 'postponed') then raise exception 'GAME_OVER: This game is over.'; end if;
  if v_game.start_utc > now() + interval '15 minutes' or v_game.start_utc < now() - interval '9 hours' then raise exception 'NOT_LIVE: This game is not being played right now.'; end if;
  v_path := case v_game.sport when 'nfl' then 'football/nfl' when 'ncaaf' then 'football/college-football' when 'nba' then 'basketball/nba' when 'ncaab' then 'basketball/mens-college-basketball'
    when 'nhl' then 'hockey/nhl' when 'mlb' then 'baseball/mlb' when 'soccer' then 'soccer/all' end;
  if v_path is null or v_game.event_id !~ '^[0-9]{5,15}$' then raise exception 'NOT_LIVE: Live picks are not available for this sport.'; end if;
  perform pg_advisory_xact_lock(hashtextextended('live:' || p_game_id, 0));
  select * into v_row from private.live_quotes where game_id = p_game_id;
  if found and v_row.fetched_at > clock_timestamp() - p_age then return v_row; end if;
  perform extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS', '5000');
  v_page := private.fetch_russdex_json('https://site.api.espn.com/apis/site/v2/sports/' || v_path || '/summary?event=' || v_game.event_id);
  v_read := private.read_live_page(v_page, v_game.away_abbr, v_game.home_abbr, v_game.sport);
  if v_read is null then raise exception 'QUOTE_STALE: The live line could not be read. Try again in a moment.'; end if;
  insert into private.live_quotes (game_id, fetched_at, state, detail, away_score, home_score, quotes)
  values (p_game_id, clock_timestamp(), v_read->>'state', v_read->>'detail', (v_read->>'away_score')::integer, (v_read->>'home_score')::integer, v_read->'quotes')
  on conflict (game_id) do update set fetched_at = excluded.fetched_at, state = excluded.state, detail = excluded.detail, away_score = excluded.away_score, home_score = excluded.home_score, quotes = excluded.quotes
  returning * into v_row;
  return v_row;
end;
$$;

create or replace function public.get_live_line(p_game_id text) returns jsonb
language plpgsql security definer set search_path to '' as $$
declare v private.live_quotes%rowtype;
begin
  if auth.uid() is null then raise exception 'AUTH_REQUIRED'; end if;
  v := private.live_line(p_game_id, interval '12 seconds');
  return jsonb_build_object('game_id', v.game_id, 'live', v.state = 'in', 'state', v.state, 'detail', v.detail, 'away_score', v.away_score, 'home_score', v.home_score,
    'quotes', case when v.state = 'in' then v.quotes else '[]'::jsonb end, 'fetched_at', v.fetched_at);
end;
$$;

create or replace function public.post_live_pick(p_game_id text, p_market text, p_side text, p_displayed_price integer, p_displayed_line numeric default null, p_units numeric default 1, p_note text default '',
  p_away_score integer default null, p_home_score integer default null) returns jsonb
language plpgsql security definer set search_path to '' as $$
declare
  v_uid uuid := auth.uid(); v_profile public.profiles%rowtype; v_game public.games%rowtype; v_live private.live_quotes%rowtype; v_quote jsonb; v_pick public.picks%rowtype;
  v_day_start timestamptz := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York'; v_count integer;
  v_note text := trim(regexp_replace(coalesce(p_note, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_profile from public.profiles where user_id = v_uid;
  if not found then raise exception 'PROFILE_REQUIRED: Choose a username before posting a pick.'; end if;
  if v_profile.is_banned then raise exception 'ACCOUNT_BANNED: This account cannot post picks.'; end if;
  if p_market is null or p_market not in ('moneyline', 'spread', 'total') then raise exception 'INVALID_MARKET: Only moneyline, spread, and total picks are supported.'; end if;
  if p_units is null or p_units < 0.01 or p_units > 5 or p_units <> trunc(p_units, 2) then raise exception 'INVALID_UNITS: Enter 0.01 to 5 units, with up to two decimal places.'; end if;
  if char_length(v_note) > 280 then raise exception 'INVALID_NOTE: Keep your reason to 280 characters.'; end if;
  if v_note ~* '(https?:|www\.|[a-z0-9-]\.(com|net|org|io|gg|bet|co|me|xyz|link|app)\M|[^[:space:]]+@[^[:space:]]+\.)' then raise exception 'INVALID_NOTE: Links and email addresses are not allowed in your reason.'; end if;
  if exists (select 1 from private.reserved_usernames r where r.reason = 'offensive' and lower(v_note) ~ ('\m' || r.username_lower || 's?\M')) then raise exception 'INVALID_NOTE: Please choose different words for your reason.'; end if;
  select (select count(*) from public.picks where user_id = v_uid and created_at >= v_day_start) + (select count(*) from private.deleted_picks where user_id = v_uid and posted_at >= v_day_start) into v_count;
  if v_count >= 20 then raise exception 'DAILY_CAP_REACHED: Daily limit of 20 community picks reached.'; end if;

  v_live := private.live_line(p_game_id, interval '3 seconds');      -- read again now, not when the window opened
  if v_live.state is distinct from 'in' then raise exception 'NOT_LIVE: This game is not being played right now.'; end if;
  select q into v_quote from jsonb_array_elements(v_live.quotes) q where q->>'market' = p_market and q->>'side' = p_side;
  if v_quote is null then raise exception 'QUOTE_NOT_FOUND: The sportsbook has paused that live line. Try again in a moment.'; end if;
  if p_away_score is distinct from v_live.away_score or p_home_score is distinct from v_live.home_score then
    raise exception 'SCORE_CHANGED: The score changed. Check the new line and post again.';
  end if;
  if p_displayed_price is distinct from (v_quote->>'price')::integer or (p_market <> 'moneyline' and p_displayed_line is distinct from (v_quote->>'line')::numeric) then
    raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_quote->>'line', ''), v_quote->>'price', v_quote->>'book';
  end if;
  select * into v_game from public.games where game_id = p_game_id;
  insert into public.picks (user_id, game_id, sport, market, side, line, price, book, units, note, custom, live, live_away_score, live_home_score, live_detail)
  values (v_uid, v_game.game_id, v_game.sport, p_market, p_side, (v_quote->>'line')::numeric, (v_quote->>'price')::integer, v_quote->>'book', p_units, v_note, false, true, v_live.away_score, v_live.home_score, v_live.detail)
  returning * into v_pick;
  return jsonb_build_object('id', v_pick.id, 'game_id', v_pick.game_id, 'market', v_pick.market, 'side', v_pick.side, 'line', v_pick.line, 'price', v_pick.price, 'book', v_pick.book, 'units', v_pick.units, 'live', true, 'live_detail', v_pick.live_detail);
exception when unique_violation then
  raise exception 'ALREADY_PICKED: You already posted a live % pick on this game.', p_market;
end;
$$;

-- The pregame checks compare a pick with the pregame quote, so live picks skip them. Only post_live_pick can set live: nobody has insert rights on picks.
create or replace function private.require_fresh_price() returns trigger language plpgsql security definer set search_path to '' as $$
begin
  if new.live then return new; end if;
  if exists (
    select 1 from public.games g join public.quotes q on q.game_id = g.game_id
    where g.game_id = new.game_id and q.market = new.market and q.side = new.side
      and g.start_utc < now() + interval '3 hours' and q.updated_at < now() - interval '45 minutes'
  ) then
    raise exception 'QUOTE_STALE: These odds are too old this close to the start. Try again after the next refresh.';
  end if;
  return new;
end;
$$;

create or replace function private.lock_pick_quote_on_insert() returns trigger language plpgsql security definer set search_path to '' as $$
declare v_quote public.quotes%rowtype;
begin
  if new.live then new.line_locked_at := clock_timestamp(); return new; end if;      -- a live pick is final once posted
  select * into v_quote from public.quotes where game_id=new.game_id and market=new.market and side=new.side for share;
  if not found or v_quote.is_stale then
    raise exception 'QUOTE_STALE: Current odds are unavailable. Try again after the next refresh.';
  end if;
  if not new.custom and (new.price is distinct from v_quote.price or (new.market<>'moneyline' and new.line is distinct from v_quote.line)) then
    raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_quote.line::text,''), v_quote.price, v_quote.book;
  end if;
  new.line_locked_at := null;
  return new;
end;
$$;

create or replace function private.stamp_pick() returns trigger language plpgsql security definer set search_path to '' as $$
declare
  v_ref private.market_refs%rowtype;
begin
  new.line_move := null; new.rx_status := null; new.rx_units := null; new.rx_side := null; new.rx_line := null; new.rx_price := null;
  if new.live then      -- no closing line and no Russdex side to compare a live pick with
    new.market_line := new.line; new.market_prob := private.price_chance(new.price); new.open_prob := null; new.close_line := null; new.close_prob := null; return new;
  end if;
  select * into v_ref from private.market_refs r where r.game_id = new.game_id and r.market = new.market and r.side = new.side;
  new.market_line := v_ref.line;
  -- A shopped line can differ from the usual one; then its own price says best what the books think of it.
  new.market_prob := case when v_ref.fair is not null and v_ref.line is not distinct from new.line then v_ref.fair else private.price_chance(new.price) end;
  new.open_prob := v_ref.fair; new.close_line := v_ref.line; new.close_prob := v_ref.fair;
  select r.side, q.line, q.price into new.rx_side, new.rx_line, new.rx_price
  from private.market_refs r join public.quotes q on q.game_id = r.game_id and q.market = r.market and q.side = r.side
  where r.game_id = new.game_id and r.market = new.market and r.model is not null and r.fair is not null and r.model - r.fair > 0.002
  order by r.model - r.fair desc limit 1;
  return new;
end;
$$;

-- The community split stays pregame, like the Russdex and book numbers beside it.
create or replace function public.get_community_split(p_game_ids text[]) returns jsonb language sql stable set search_path to '' as $$
  with ids as (
    select distinct x as game_id from unnest(coalesce(p_game_ids, '{}'::text[])) as x where x is not null and length(x) between 3 and 80 limit 40
  ), counted as (
    select p.game_id, p.market, p.side, count(*)::integer as n
    from public.picks p join public.profiles pr on pr.user_id = p.user_id join ids on ids.game_id = p.game_id
    where not pr.is_banned and p.status <> 'void' and not p.live
    group by p.game_id, p.market, p.side
  ), per_market as (
    select game_id, market, jsonb_build_object('total', sum(n)::integer, 'sides', jsonb_object_agg(side, n)) as m from counted group by game_id, market
  ), per_game as (
    select game_id, jsonb_object_agg(market, m) as markets from per_market group by game_id
  )
  select coalesce(jsonb_object_agg(game_id, markets), '{}'::jsonb) from per_game;
$$;

drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(p_mode text default 'latest', p_limit integer default 20, p_before_created_at timestamptz default null, p_before_id uuid default null, p_game_id text default null, p_username text default null)
returns table(id uuid, user_id uuid, username text, avatar_version bigint, game_id text, sport text, away_abbr text, home_abbr text, start_utc timestamptz, game_status text, market text, side text, line numeric, price integer, book text, status text, net_units numeric, away_score integer, home_score integer, created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric, note text, custom boolean, tails integer, fades integer, my_reaction text, badge text, source_pick_id uuid, source_kind text, source_username text, line_locked_at timestamptz,
  live boolean, live_away_score integer, live_home_score integer, live_detail text)
language sql stable set search_path to '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom,
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='tail'),
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='fade'),
    (select a.kind from public.pick_attributions a join public.picks child on child.id=a.pick_id where a.source_pick_id=p.id and child.user_id=(select auth.uid()) limit 1),
    pr.badge, a.source_pick_id, a.kind, source_pr.username, p.line_locked_at,
    p.live, p.live_away_score, p.live_home_score, p.live_detail
  from public.picks p
  join public.profiles pr on pr.user_id = p.user_id
  join public.games g on g.game_id = p.game_id
  left join public.game_results gr on gr.game_id = p.game_id
  left join public.pick_attributions a on a.pick_id=p.id
  left join public.picks src_pick on src_pick.id=a.source_pick_id
  left join public.profiles source_pr on source_pr.user_id=src_pick.user_id and not source_pr.is_banned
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

revoke all on function private.american(text), private.live_number(text), private.read_live_page(jsonb, text, text, text), private.live_line(text, interval) from public, anon, authenticated;
revoke all on function public.get_live_line(text), public.post_live_pick(text, text, text, integer, numeric, numeric, text, integer, integer) from public, anon;
grant execute on function public.get_live_line(text), public.post_live_pick(text, text, text, integer, numeric, numeric, text, integer, integer) to authenticated;
revoke all on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) from public;
grant execute on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) to anon, authenticated;
