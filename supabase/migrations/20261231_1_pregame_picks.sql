-- DRAFT: requires Russ's approval before applying.
-- Keep regular community picks and parlays open until a game actually starts.
-- After the scheduled time, the database itself checks ESPN; unknown status locks the game.
begin;

create or replace function private.pregame_closed_status(p_status text)
returns boolean
language sql
immutable
set search_path to ''
as $function$
  select coalesce(
    lower(p_status) in ('live','final','ft','canceled','cancelled','postponed','abandoned','suspended','halftime')
    or lower(p_status) ~ '(progress|halftime|final|full_time|end_period|end_of_|canceled|cancelled|postponed|abandoned|suspended|status_end_)',
    false);
$function$;

create or replace function private.pregame_stored_open(g public.games)
returns boolean
language plpgsql
volatile
security definer
set search_path to ''
as $function$
begin
  if g.game_id is null or g.start_utc is null then return false; end if;
  if private.pregame_closed_status(g.raw_status) then return false; end if;
  if lower(coalesce(g.status,'')) not in ('scheduled','status_scheduled','live') then return false; end if;
  if exists (select 1 from private.live_quotes l where l.game_id=g.game_id and l.state in ('in','post')) then return false; end if;
  if g.start_utc > clock_timestamp() then
    return lower(coalesce(g.status,'')) in ('scheduled','status_scheduled');
  end if;
  -- Sync labels a scheduled game "live" when its clock time passes; raw_status keeps the published value.
  return lower(coalesce(g.raw_status,'')) in ('status_scheduled','scheduled','status_delayed','delayed')
    and clock_timestamp() < g.start_utc + interval '9 hours';
end;
$function$;

create or replace function private.pregame_pick_open(g public.games)
returns boolean
language plpgsql
volatile
security definer
set search_path to ''
as $function$
declare
  v_path text;
  v_page jsonb;
  v_comp jsonb;
  v_type jsonb;
  v_day text;
  v_utc text;
  v_current public.games%rowtype;
begin
  if not coalesce(private.pregame_stored_open(g),false) then return false; end if;
  if g.start_utc > clock_timestamp() then return true; end if;
  if coalesce(g.event_id,'') !~ '^[0-9]+$' then return false; end if;

  v_path := case g.sport
    when 'nfl' then 'football/nfl'
    when 'ncaaf' then 'football/college-football'
    when 'nba' then 'basketball/nba'
    when 'ncaab' then 'basketball/mens-college-basketball'
    when 'nhl' then 'hockey/nhl'
    when 'mlb' then 'baseball/mlb'
    when 'soccer' then 'soccer/all'
    when 'ufc' then 'mma/ufc'
  end;
  if v_path is null then return false; end if;

  perform extensions.http_set_curlopt('CURLOPT_TIMEOUT_MS','5000');
  if g.sport = 'ufc' then
    v_day := to_char(g.start_utc at time zone 'America/New_York','YYYYMMDD');
    v_utc := to_char(g.start_utc at time zone 'UTC','YYYYMMDD');
    v_page := private.fetch_russdex_json('https://site.api.espn.com/apis/site/v2/sports/mma/ufc/scoreboard?dates=' || v_day);
    select c into v_comp
      from jsonb_array_elements(private.json_array(v_page->'events')) e,
           jsonb_array_elements(private.json_array(e->'competitions')) c
     where c->>'id'=g.event_id limit 1;
    if v_comp is null and v_utc <> v_day then
      v_page := private.fetch_russdex_json('https://site.api.espn.com/apis/site/v2/sports/mma/ufc/scoreboard?dates=' || v_utc);
      select c into v_comp
        from jsonb_array_elements(private.json_array(v_page->'events')) e,
             jsonb_array_elements(private.json_array(e->'competitions')) c
       where c->>'id'=g.event_id limit 1;
    end if;
  else
    v_page := private.fetch_russdex_json('https://site.api.espn.com/apis/site/v2/sports/' || v_path || '/summary?event=' || g.event_id);
    if coalesce(v_page->'header'->>'id','') <> g.event_id then return false; end if;
    v_comp := v_page->'header'->'competitions'->0;
    if coalesce(v_comp->>'id',g.event_id) <> g.event_id then return false; end if;
  end if;

  v_type := v_comp->'status'->'type';
  if coalesce(v_type->>'state','') <> 'pre'
     or coalesce(v_type->>'name','') not in ('STATUS_SCHEDULED','STATUS_DELAYED')
     or coalesce(v_type->>'completed','false') <> 'false' then
    return false;
  end if;
  if coalesce(v_comp->'status'->>'period','0') not in ('0','') then return false; end if;
  if exists (
    select 1 from jsonb_array_elements(private.json_array(v_comp->'competitors')) c
    where coalesce(c->>'score','') not in ('','0','0.0')
  ) then return false; end if;

  -- Do not ignore a status change saved while ESPN was being read.
  select * into v_current from public.games where game_id=g.game_id;
  if not found or v_current.start_utc is distinct from g.start_utc then return false; end if;
  return coalesce(private.pregame_stored_open(v_current),false);
exception when others then
  return false;
end;
$function$;

create or replace function private.guard_pregame_insert()
returns trigger
language plpgsql
security definer
set search_path to ''
as $function$
declare
  v_game public.games%rowtype;
begin
  if tg_table_name = 'picks' then
    if coalesce((to_jsonb(new)->>'live')::boolean,false) then return new; end if;
  end if;
  select * into v_game from public.games where game_id=new.game_id;
  if not found or not coalesce(private.pregame_pick_open(v_game),false) then
    raise exception 'GAME_STARTED: Picks lock once a game starts.';
  end if;
  return new;
end;
$function$;

revoke all on function private.pregame_closed_status(text) from public, anon, authenticated;
revoke all on function private.pregame_stored_open(public.games) from public, anon, authenticated;
revoke all on function private.pregame_pick_open(public.games) from public, anon, authenticated;
revoke all on function private.guard_pregame_insert() from public, anon, authenticated;

CREATE OR REPLACE FUNCTION public.post_pick(p_game_id text, p_market text, p_side text, p_displayed_price integer, p_displayed_line numeric DEFAULT NULL::numeric, p_units numeric DEFAULT 1, p_note text DEFAULT ''::text, p_custom boolean DEFAULT false, p_book text DEFAULT NULL::text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
  v_pick public.picks%rowtype;
  v_day_start timestamptz;
  v_today_count integer;
  v_note text := trim(regexp_replace(coalesce(p_note, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
  v_custom boolean := false;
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

  if p_units is null or p_units < 0.01 or p_units > 5 or p_units <> trunc(p_units, 2) then
    raise exception 'INVALID_UNITS: Enter 0.01 to 5 units, with up to two decimal places.';
  end if;

  if char_length(v_note) > 280 then raise exception 'INVALID_NOTE: Keep your reason to 280 characters.'; end if;
  if v_note ~* '(https?:|www\.|[a-z0-9-]\.(com|net|org|io|gg|bet|co|me|xyz|link|app)\M|[^[:space:]]+@[^[:space:]]+\.)' then
    raise exception 'INVALID_NOTE: Links and email addresses are not allowed in your reason.';
  end if;
  if exists (select 1 from private.reserved_usernames r where r.reason = 'offensive' and lower(v_note) ~ ('\m' || r.username_lower || 's?\M')) then
    raise exception 'INVALID_NOTE: Please choose different words for your reason.';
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
  if not coalesce(private.pregame_pick_open(v_game), false) then
    if v_game.start_utc is not null and v_game.start_utc > clock_timestamp() then
      raise exception 'GAME_NOT_SCHEDULED: Picks are only allowed on scheduled games.';
    end if;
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

  if p_custom then
    -- The poster's own line. It must be a real one, near the current line, so typos and made-up numbers are refused.
    if p_displayed_price is null or abs(p_displayed_price) < 100 or abs(p_displayed_price) > 10000
       or (p_market = 'moneyline' and abs(private.price_chance(p_displayed_price) - private.price_chance(v_quote.price)) > 0.15)
       or (p_market <> 'moneyline' and abs(p_displayed_price) > 400) then
      raise exception 'INVALID_LINE: Those odds are too far from the current % at %.', case when v_quote.price > 0 then '+' else '' end || v_quote.price, v_quote.book;
    end if;
    if p_market <> 'moneyline' and (p_displayed_line is null
       or (p_displayed_line is distinct from v_quote.line and p_displayed_line * 2 <> trunc(p_displayed_line * 2))
       or (p_market = 'total' and (p_displayed_line <= 0 or abs(p_displayed_line - v_quote.line) > greatest(1.5, v_quote.line * 0.1)))
       or (p_market = 'spread' and abs(p_displayed_line - v_quote.line) > case when v_game.sport in ('nhl', 'mlb', 'soccer') then 3 else 7 end)) then
      raise exception 'INVALID_LINE: That line is too far from the current %, or not a half or whole number.', trim_scale(v_quote.line);
    end if;
    if p_book is not null and p_book not in ('DraftKings', 'FanDuel', 'BetMGM', 'Caesars', 'BetRivers', 'bet365', 'Fanatics', 'Hard Rock', 'theScore Bet', 'Other') then
      raise exception 'INVALID_LINE: Pick a sportsbook from the list.';
    end if;
    v_custom := p_displayed_price <> v_quote.price or (p_market <> 'moneyline' and p_displayed_line <> v_quote.line);
    v_quote.price := p_displayed_price;
    if p_market <> 'moneyline' then v_quote.line := p_displayed_line; end if;
    v_quote.book := coalesce(p_book, v_quote.book);
  elsif p_displayed_price is distinct from v_quote.price
     or (p_market <> 'moneyline' and p_displayed_line is distinct from v_quote.line) then
    raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_quote.line::text, ''), v_quote.price, v_quote.book;
  end if;

  insert into public.picks (
    user_id, game_id, sport, market, side, line, price, book, units, note, custom, created_at
  )
  values (
    v_uid, v_game.game_id, v_game.sport, v_quote.market, v_quote.side,
    v_quote.line, v_quote.price, v_quote.book, p_units, v_note, v_custom, now()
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
    'custom', v_pick.custom,
    'status', v_pick.status,
    'created_at', v_pick.created_at
  );
exception
  when unique_violation then
    raise exception 'ALREADY_PICKED: You already posted a % pick on this game.', p_market;
end;
$function$
;

CREATE OR REPLACE FUNCTION public.post_parlay(p_legs jsonb, p_units numeric DEFAULT 1, p_note text DEFAULT ''::text, p_name text DEFAULT NULL::text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_note text := trim(coalesce(p_note, ''));
  v_name text := nullif(trim(coalesce(p_name, '')), '');
  v_units numeric := coalesce(p_units, 1);
  v_today_start timestamptz := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York';
  v_today_count integer := 0;
  v_leg_count integer := 0;
  v_leg jsonb;
  v_idx smallint := 0;
  v_game_id text;
  v_market text;
  v_side text;
  v_player text;
  v_stat text;
  v_player_team text;
  v_disp_price integer;
  v_disp_line numeric;
  v_disp_book text;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
  v_bq private.book_quotes%rowtype;
  v_pq private.prop_quotes%rowtype;
  v_price integer;
  v_line numeric;
  v_book text;
  v_stale boolean;
  v_updated timestamptz;
  v_dec numeric;
  v_combined_dec numeric := 1.0;
  v_combined_price integer;
  v_seen_legs jsonb := '[]'::jsonb;
  v_prev jsonb;
  v_books text[] := '{}';
  v_book_label text;
  v_parlay_id uuid;
  v_legs_out jsonb := '[]'::jsonb;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select * into v_profile from public.profiles where user_id = v_uid;
  if not found then
    raise exception 'PROFILE_REQUIRED: Choose a username before posting.';
  end if;
  if v_profile.is_banned then
    raise exception 'BANNED: This account cannot post.';
  end if;

  if v_units is null or v_units < 0.01 or v_units > 5 or v_units <> trunc(v_units, 2) then
    raise exception 'INVALID_UNITS: Units must be between 0.01 and 5 (up to 2 decimals).';
  end if;
  v_units := round(v_units, 2);

  if char_length(v_note) > 280 then
    raise exception 'NOTE_TOO_LONG: Notes must be 280 characters or fewer.';
  end if;
  if v_note ~* '(https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})' then
    raise exception 'NOTE_NO_LINKS: Links and email addresses are not allowed in notes.';
  end if;
  if v_note <> '' and exists (
    select 1 from private.reserved_usernames r
    where r.reason = 'offensive'
      and lower(v_note) ~ ('\m' || r.username_lower || 's?\M')
  ) then
    raise exception 'NOTE_BLOCKED: Please keep notes clean.';
  end if;

  if v_name is not null then
    if char_length(v_name) > 80 then
      v_name := left(v_name, 80);
    end if;
    if v_name ~* '(https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})' then
      raise exception 'NAME_NO_LINKS: Links are not allowed in parlay names.';
    end if;
    if exists (
      select 1 from private.reserved_usernames r
      where r.reason = 'offensive'
        and lower(v_name) ~ ('\m' || r.username_lower || 's?\M')
    ) then
      raise exception 'NAME_BLOCKED: Please keep parlay names clean.';
    end if;
  end if;

  if p_legs is null or jsonb_typeof(p_legs) <> 'array' then
    raise exception 'INVALID_LEGS: Provide 2 to 8 parlay legs.';
  end if;
  v_leg_count := jsonb_array_length(p_legs);
  if v_leg_count < 2 or v_leg_count > 8 then
    raise exception 'INVALID_LEG_COUNT: A parlay must have between 2 and 8 legs.';
  end if;

  -- Same 20/day anti-abuse cap across single picks and parlays (including deleted)
  select
    (select count(*) from public.picks where user_id = v_uid and created_at >= v_today_start)
    + (select count(*) from private.deleted_picks where user_id = v_uid and posted_at >= v_today_start)
    + (select count(*) from public.parlays where user_id = v_uid and created_at >= v_today_start)
    + (select count(*) from private.deleted_parlays where user_id = v_uid and posted_at >= v_today_start)
  into v_today_count;
  if v_today_count >= 20 then
    raise exception 'DAILY_CAP: You have reached the 20-pick daily limit.';
  end if;

  -- First pass: validate every leg server-side against public.games and server-side quotes
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := trim(coalesce(v_leg->>'side', ''));
    v_player := nullif(trim(coalesce(v_leg->>'player_name', v_leg->>'player', '')), '');
    v_stat := nullif(lower(trim(coalesce(v_leg->>'stat_key', v_leg->>'stat', ''))), '');
    v_disp_price := case when nullif(trim(coalesce(v_leg->>'displayed_price', '')), '') is not null
      then (v_leg->>'displayed_price')::integer else null end;
    v_disp_line := case when nullif(trim(coalesce(v_leg->>'displayed_line', '')), '') is not null
      then (v_leg->>'displayed_line')::numeric else null end;
    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');

    if v_game_id = '' or v_market not in ('moneyline', 'spread', 'total', 'prop') then
      raise exception 'INVALID_LEG: Leg % has an unsupported market or missing game.', v_idx;
    end if;

    for v_prev in select value from jsonb_array_elements(v_seen_legs) loop
      if v_prev->>'game_id' = v_game_id then
        if v_market = 'prop' or v_prev->>'market' = 'prop' then
          if v_market = v_prev->>'market'
             and lower(coalesce(v_prev->>'player', '')) = lower(coalesce(v_player, ''))
           and (v_prev->>'stat' = v_stat
                or (v_prev->>'stat' = 'pra' and v_stat in ('pts','reb','ast'))
                or (v_stat = 'pra' and v_prev->>'stat' in ('pts','reb','ast'))) then
            raise exception 'CONFLICTING_LEGS: Duplicate or opposing picks for the same player stat are not allowed.';
          end if;
        elsif v_market = v_prev->>'market' then
          raise exception 'CONFLICTING_LEGS: Duplicate or opposing picks in the same market are not allowed.';
        elsif v_market in ('moneyline', 'spread') and v_prev->>'market' in ('moneyline', 'spread') then
          raise exception 'CONFLICTING_LEGS: Opposing moneyline and spread picks are not allowed.';
        end if;
      end if;
    end loop;
    v_seen_legs := v_seen_legs || jsonb_build_array(jsonb_build_object(
      'game_id', v_game_id, 'market', v_market,
      'side', case when v_market in ('total', 'prop') then lower(v_side) else v_side end,
      'player', v_player, 'stat', v_stat
    ));

    select * into v_game from public.games where game_id = v_game_id;
    if not found then
      raise exception 'GAME_NOT_FOUND: One of the selected games is no longer on the board.';
    end if;
    if not coalesce(private.pregame_pick_open(v_game), false) then
      raise exception 'GAME_STARTED: All parlay legs must be on games that have not started.';
    end if;

    v_price := null; v_line := null; v_book := null; v_stale := null; v_updated := null;

    if v_market = 'prop' then
      v_side := lower(v_side);
      if v_player is null or v_stat is null or v_side not in ('over', 'under') then
        raise exception 'INVALID_LEG: Prop leg % is missing player, stat, or side.', v_idx;
      end if;
      if v_disp_book is not null then
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
          and book_key = private.book_key(v_disp_book);
        if not found then
          raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
        end if;
      else
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
        order by is_stale asc, updated_at desc limit 1;
        if not found then
          raise exception 'NO_QUOTE: No active prop price is available for % %.', v_player, v_stat;
        end if;
      end if;
      v_price := v_pq.price; v_line := v_pq.line; v_book := v_pq.book; v_stale := v_pq.is_stale; v_updated := v_pq.updated_at;
    else
      if v_market = 'total' then
        v_side := lower(v_side);
        if v_side not in ('over', 'under') then
          raise exception 'INVALID_SIDE: Total side must be over or under.';
        end if;
      elsif v_market = 'moneyline' then
        if v_side not in (v_game.away_abbr, v_game.home_abbr)
           and not (v_game.sport = 'soccer' and v_side = 'DRAW') then
          raise exception 'INVALID_SIDE: Side must be a team in this game.';
        end if;
      else
        if v_side not in (v_game.away_abbr, v_game.home_abbr) then
          raise exception 'INVALID_SIDE: Spread side must be a team in this game.';
        end if;
      end if;

      if v_disp_book is not null then
        select * into v_bq from private.book_quotes
        where game_id = v_game_id and market = v_market and side = v_side
          and book_key = private.book_key(v_disp_book);
        if found then
          v_price := v_bq.price; v_line := v_bq.line; v_book := v_bq.book; v_stale := v_bq.is_stale; v_updated := v_bq.updated_at;
        else
          select * into v_quote from public.quotes
          where game_id = v_game_id and market = v_market and side = v_side;
          if found and private.book_key(v_quote.book) = private.book_key(v_disp_book) then
            v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book; v_stale := v_quote.is_stale; v_updated := v_quote.updated_at;
          else
            raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
          end if;
        end if;
      else
        select * into v_quote from public.quotes
        where game_id = v_game_id and market = v_market and side = v_side;
        if not found then
          raise exception 'NO_QUOTE: No active price is available for % %.', v_game.away_abbr || '@' || v_game.home_abbr, v_side;
        end if;
        v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book; v_stale := v_quote.is_stale; v_updated := v_quote.updated_at;
      end if;
    end if;

    if v_stale or v_updated < now() - interval '90 minutes' then
      raise exception 'STALE_QUOTE: Prices are temporarily out of date for a leg. Try again after the next refresh.';
    end if;

    if v_disp_price is null
       or v_disp_price is distinct from v_price
       or (v_market in ('spread', 'total', 'prop') and (v_disp_line is null or v_disp_line is distinct from v_line)) then
      raise exception 'PRICE_CHANGED|%|%|%|%|%',
        v_game_id, coalesce(v_line::text, ''), v_price::text, v_book, v_idx;
    end if;

    v_dec := private.american_to_decimal(v_price);
    if v_dec is null or v_dec <= 1.0 then
      raise exception 'INVALID_QUOTE: Server price is invalid for %.', v_game_id;
    end if;
    v_combined_dec := v_combined_dec * v_dec;
    if not (v_book = any(v_books)) then
      v_books := array_append(v_books, v_book);
    end if;
  end loop;

  v_combined_dec := round(v_combined_dec, 6);
  v_combined_price := private.decimal_to_american(v_combined_dec);
  if v_combined_price is null then
    raise exception 'INVALID_ODDS: Could not compute combined odds.';
  end if;
  v_book_label := case when array_length(v_books, 1) = 1 then v_books[1] else 'Mixed' end;

  insert into public.parlays (
    user_id, units, combined_decimal, combined_price, book, note, name, leg_count
  ) values (
    v_uid, v_units, v_combined_dec, v_combined_price, v_book_label, v_note, v_name, v_leg_count
  ) returning id into v_parlay_id;

  -- Second pass: insert validated legs using server quotes only
  v_idx := 0;
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := case when v_market in ('total', 'prop') then lower(trim(coalesce(v_leg->>'side', ''))) else trim(coalesce(v_leg->>'side', '')) end;
    v_player := nullif(trim(coalesce(v_leg->>'player_name', v_leg->>'player', '')), '');
    v_stat := nullif(lower(trim(coalesce(v_leg->>'stat_key', v_leg->>'stat', ''))), '');
    v_player_team := null;
    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');

    select * into v_game from public.games where game_id = v_game_id;
    v_price := null; v_line := null; v_book := null;

    if v_market = 'prop' then
      if v_disp_book is not null then
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
          and book_key = private.book_key(v_disp_book);
      else
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
        order by is_stale asc, updated_at desc limit 1;
      end if;
      v_price := v_pq.price; v_line := v_pq.line; v_book := v_pq.book; v_player_team := v_pq.player_team;
    else
      if v_disp_book is not null then
        select * into v_bq from private.book_quotes
        where game_id = v_game_id and market = v_market and side = v_side
          and book_key = private.book_key(v_disp_book);
        if found then
          v_price := v_bq.price; v_line := v_bq.line; v_book := v_bq.book;
        end if;
      end if;
      if v_price is null then
        select * into v_quote from public.quotes where game_id = v_game_id and market = v_market and side = v_side;
        if v_disp_book is not null and (not found or private.book_key(v_quote.book) <> private.book_key(v_disp_book)) then
          raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
        end if;
        v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book;
      end if;
    end if;

    v_dec := private.american_to_decimal(v_price);

    insert into public.parlay_legs (
      parlay_id, leg_order, game_id, sport, market, side, line, price, decimal_odds, book,
      rx_side, rx_line, player_name, player_team, stat_key
    ) values (
      v_parlay_id, v_idx, v_game_id, v_game.sport, v_market, v_side,
      case when v_market = 'moneyline' then null else v_line end,
      v_price, v_dec, v_book,
      null, null,
      case when v_market = 'prop' then v_player else null end,
      case when v_market = 'prop' then v_player_team else null end,
      case when v_market = 'prop' then v_stat else null end
    );

    v_legs_out := v_legs_out || jsonb_build_object(
      'leg_order', v_idx,
      'game_id', v_game_id,
      'sport', v_game.sport,
      'away_abbr', v_game.away_abbr,
      'home_abbr', v_game.home_abbr,
      'start_utc', v_game.start_utc,
      'market', v_market,
      'side', v_side,
      'line', case when v_market = 'moneyline' then null else v_line end,
      'price', v_price,
      'decimal_odds', v_dec,
      'book', v_book,
      'player_name', case when v_market = 'prop' then v_player else null end,
      'player_team', case when v_market = 'prop' then v_player_team else null end,
      'stat_key', case when v_market = 'prop' then v_stat else null end,
      'status', 'pending'
    );
  end loop;

  if exists (
    select 1 from public.parlay_legs l where l.parlay_id = v_parlay_id
    group by l.game_id having count(*) > 1
  ) then
    select private.sgp_price(v_legs_out, private.sgp_defaults()) into v_combined_dec;
    v_combined_price := private.decimal_to_american(v_combined_dec);
    update public.parlays
       set combined_decimal = v_combined_dec,
           combined_price = v_combined_price,
           sgp_pricing = private.sgp_defaults()
     where id = v_parlay_id;
  end if;

  return jsonb_build_object(
    'id', v_parlay_id,
    'name', v_name,
    'units', v_units,
    'combined_decimal', v_combined_dec,
    'combined_price', v_combined_price,
    'book', v_book_label,
    'note', v_note,
    'status', 'pending',
    'leg_count', v_leg_count,
    'legs', v_legs_out
  );
end;
$function$
;

-- Enforce the same lock at insertion, including when a game starts while a pick is being prepared.
drop trigger if exists guard_pregame_insert on public.picks;
create trigger guard_pregame_insert before insert on public.picks
for each row execute function private.guard_pregame_insert();

drop trigger if exists guard_pregame_insert on public.parlay_legs;
create trigger guard_pregame_insert before insert on public.parlay_legs
for each row execute function private.guard_pregame_insert();

notify pgrst, 'reload schema';
commit;
