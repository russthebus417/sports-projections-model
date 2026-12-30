-- Per-book quotes so a parlay leg can be priced at the sportsbook the user saw.
-- Additive: public.quotes and single-pick posting are unchanged.

create table if not exists private.book_quotes (
  game_id text not null references public.games(game_id) on delete cascade,
  market text not null check (market in ('moneyline', 'spread', 'total')),
  side text not null,
  book_key text not null,
  book text not null,
  line numeric,
  price integer not null check (price <= -100 or price >= 100),
  is_stale boolean not null default false,
  captured_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (game_id, market, side, book_key)
);
alter table private.book_quotes enable row level security;
revoke all on private.book_quotes from public, anon, authenticated;

-- Reads slate[*].markets[*].books from the same published dashboard the quote sync uses.
create or replace function private.store_book_quotes(v_dash jsonb)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_now timestamptz := now();
  v_published timestamptz;
  v_count integer := 0;
begin
  v_published := private.safe_timestamp(coalesce(v_dash->'meta'->>'generated_at_et', v_dash->'meta'->>'generated_at'));

  with src as (
    select
      (g->>'sport') || ':' || (g->>'event_id') as game_id,
      m->>'market' as market,
      case s.side_key
        when 'a' then m->'side_labels'->>'a'
        when 'b' then m->'side_labels'->>'b'
        else m->'side_labels'->>'d'
      end as side,
      k->>'book' as book,
      case when (k->s.side_key->>'line') ~ '^-?[0-9]{1,9}(\.[0-9]+)?$' then (k->s.side_key->>'line')::numeric else null end as line,
      private.whole_number(k->s.side_key->>'price') as price,
      (
        lower(coalesce(k->>'stale', '')) = 'true'
        or lower(coalesce(m->>'stale', '')) = 'true'
        or v_published is null
        or v_published > v_now + interval '5 minutes'
        or (v_published - make_interval(secs => (coalesce(private.quote_age(k->>'quote_age_min'), 0) * 60)::double precision)) < v_now - interval '90 minutes'
      ) as is_stale,
      coalesce(v_published - make_interval(secs => (coalesce(private.quote_age(k->>'quote_age_min'), 0) * 60)::double precision), 'epoch'::timestamptz) as quote_time,
      g->>'sport' as sport,
      g->'away'->>'abbr' as away_abbr,
      g->'home'->>'abbr' as home_abbr
    from jsonb_array_elements(private.json_array(v_dash->'slate')) g,
         jsonb_array_elements(private.json_array(g->'markets')) m,
         jsonb_array_elements(private.json_array(m->'books')) k,
         (values ('a'), ('b'), ('d')) as s(side_key)
    where g->>'sport' is not null and g->>'event_id' is not null
      and (m->>'market') in ('moneyline', 'spread', 'total')
      and k ? s.side_key
      and nullif(trim(k->>'book'), '') is not null
      and exists (select 1 from public.games pg where pg.game_id = (g->>'sport') || ':' || (g->>'event_id'))
  ),
  clean as (
    select distinct on (game_id, market, side, private.book_key(book))
      game_id, market,
      case when sport = 'soccer' and market = 'moneyline' and upper(side) = 'DRAW' then 'DRAW' else side end as side,
      private.book_key(book) as book_key, book, line, price, is_stale, quote_time
    from src
    where price is not null and (price <= -100 or price >= 100)
      and (market = 'moneyline' or line is not null)
      and (
        (market in ('moneyline', 'spread') and side in (away_abbr, home_abbr))
        or (market = 'moneyline' and sport = 'soccer' and upper(side) = 'DRAW')
        or (market = 'total' and side in ('over', 'under'))
      )
    order by game_id, market, side, private.book_key(book), is_stale asc, quote_time desc
  )
  insert into private.book_quotes (game_id, market, side, book_key, book, line, price, is_stale, captured_at, updated_at)
  select game_id, market, side, book_key, book, case when market = 'moneyline' then null else line end, price, is_stale, quote_time, quote_time
  from clean
  on conflict (game_id, market, side, book_key) do update
    set book = excluded.book,
        line = excluded.line,
        price = excluded.price,
        is_stale = excluded.is_stale,
        captured_at = excluded.captured_at,
        updated_at = excluded.updated_at;
  get diagnostics v_count = row_count;

  -- A book that dropped off the published slate is no longer offered.
  update private.book_quotes bq
  set is_stale = true
  where not bq.is_stale
    and not exists (
      select 1
      from jsonb_array_elements(private.json_array(v_dash->'slate')) g,
           jsonb_array_elements(private.json_array(g->'markets')) m,
           jsonb_array_elements(private.json_array(m->'books')) k
      where (g->>'sport') || ':' || (g->>'event_id') = bq.game_id
        and m->>'market' = bq.market
        and private.book_key(k->>'book') = bq.book_key
    );
  return v_count;
end;
$$;
revoke all on function private.store_book_quotes(jsonb) from public, anon, authenticated;

-- Same sync as before, plus one additive call. A failure storing book quotes never blocks the existing sync.
CREATE OR REPLACE FUNCTION private.sync_russdex_from_github()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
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
  begin
    perform private.store_book_quotes(v_dash);
  exception when others then
    raise warning 'store_book_quotes failed: %', sqlerrm;
  end;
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
$function$;
revoke all on function private.sync_russdex_from_github() from public, anon, authenticated;

-- Lock a parlay only when the quote for that leg's own book moves.
create or replace function private.lock_changed_picks()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.picks p set line_locked_at = clock_timestamp()
  where p.game_id = new.game_id and p.market = new.market and p.side = new.side
    and p.status = 'pending' and p.line_locked_at is null;

  update public.parlays pa set line_locked_at = clock_timestamp()
  where pa.status = 'pending' and pa.line_locked_at is null
    and exists (
      select 1 from public.parlay_legs l
      where l.parlay_id = pa.id
        and l.game_id = new.game_id
        and l.market = new.market
        and l.side = new.side
        and (
          private.book_key(l.book) = private.book_key(new.book)
          or not exists (
            select 1 from private.book_quotes bq
            where bq.game_id = l.game_id and bq.market = l.market and bq.side = l.side
              and bq.book_key = private.book_key(l.book)
          )
        )
    );
  return new;
end;
$$;
revoke all on function private.lock_changed_picks() from public, anon, authenticated;

create or replace function private.lock_changed_book_quotes()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.parlays pa set line_locked_at = clock_timestamp()
  where pa.status = 'pending' and pa.line_locked_at is null
    and exists (
      select 1 from public.parlay_legs l
      where l.parlay_id = pa.id
        and l.game_id = new.game_id
        and l.market = new.market
        and l.side = new.side
        and private.book_key(l.book) = new.book_key
    );
  return new;
end;
$$;
revoke all on function private.lock_changed_book_quotes() from public, anon, authenticated;
drop trigger if exists lock_changed_book_quotes on private.book_quotes;
create trigger lock_changed_book_quotes after update of line, price on private.book_quotes
for each row
when (old.price is distinct from new.price or (new.market <> 'moneyline' and old.line is distinct from new.line))
execute function private.lock_changed_book_quotes();

-- post_parlay prices a named book from private.book_quotes
create or replace function public.post_parlay(
  p_legs jsonb,
  p_units numeric default 1,
  p_note text default ''
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_note text := trim(coalesce(p_note, ''));
  v_units numeric := coalesce(p_units, 1);
  v_today_start timestamptz := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York';
  v_today_count integer := 0;
  v_leg_count integer := 0;
  v_leg jsonb;
  v_idx smallint := 0;
  v_game_id text;
  v_market text;
  v_side text;
  v_disp_price integer;
  v_disp_line numeric;
  v_disp_book text;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
  v_bq private.book_quotes%rowtype;
  v_price integer;
  v_line numeric;
  v_book text;
  v_stale boolean;
  v_updated timestamptz;
  v_dec numeric;
  v_combined_dec numeric := 1.0;
  v_combined_price integer;
  v_seen_games text[] := '{}';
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
  if v_note ~* '(https?://|www.|[a-z0-9._%+-]+@[a-z0-9.-]+.[a-z]{2,})' then
    raise exception 'NOTE_NO_LINKS: Links and email addresses are not allowed in notes.';
  end if;
  if v_note <> '' and exists (
    select 1 from private.reserved_usernames r
    where r.reason = 'offensive'
      and lower(v_note) ~ ('\m' || r.username_lower || 's?\M')
  ) then
    raise exception 'NOTE_BLOCKED: Please keep notes clean.';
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

  -- First pass: validate every leg server-side against public.games and public.quotes
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := trim(coalesce(v_leg->>'side', ''));
    v_disp_price := case when nullif(trim(coalesce(v_leg->>'displayed_price', '')), '') is not null
      then (v_leg->>'displayed_price')::integer else null end;
    v_disp_line := case when nullif(trim(coalesce(v_leg->>'displayed_line', '')), '') is not null
      then (v_leg->>'displayed_line')::numeric else null end;
    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');

    if v_game_id = '' or v_market not in ('moneyline', 'spread', 'total') then
      raise exception 'INVALID_LEG: Leg % has an unsupported market or missing game.', v_idx;
    end if;

    if v_game_id = any(v_seen_games) then
      raise exception 'DUPLICATE_GAME: Only one leg per game is allowed in a parlay.';
    end if;
    v_seen_games := array_append(v_seen_games, v_game_id);

    select * into v_game from public.games where game_id = v_game_id;
    if not found then
      raise exception 'GAME_NOT_FOUND: One of the selected games is no longer on the board.';
    end if;
    if v_game.status <> 'scheduled' or v_game.start_utc <= now() then
      raise exception 'GAME_STARTED: All parlay legs must be on games that have not started.';
    end if;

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

    -- Price from the requested book's own server-side quote when the client names a book.
    -- Never substitute another book's quote for a named book.
    v_price := null; v_line := null; v_book := null; v_stale := null; v_updated := null;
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
    if v_stale or v_updated < now() - interval '90 minutes' then
      raise exception 'STALE_QUOTE: Prices are temporarily out of date for a leg. Try again after the next refresh.';
    end if;

    if v_disp_price is null
       or v_disp_price is distinct from v_price
       or (v_market in ('spread', 'total') and (v_disp_line is null or v_disp_line is distinct from v_line)) then
      raise exception 'PRICE_CHANGED|%|%|%|%',
        v_game_id, coalesce(v_line::text, ''), v_price::text, v_book;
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
    user_id, units, combined_decimal, combined_price, book, note, leg_count
  ) values (
    v_uid, v_units, v_combined_dec, v_combined_price, v_book_label, v_note, v_leg_count
  ) returning id into v_parlay_id;

  -- Second pass: insert validated legs using server quotes only
  v_idx := 0;
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := case when v_market = 'total' then lower(trim(coalesce(v_leg->>'side', ''))) else trim(coalesce(v_leg->>'side', '')) end;

    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');
    select * into v_game from public.games where game_id = v_game_id;
    v_price := null;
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
    v_dec := private.american_to_decimal(v_price);

    insert into public.parlay_legs (
      parlay_id, leg_order, game_id, sport, market, side, line, price, decimal_odds, book,
      rx_side, rx_line
    ) values (
      v_parlay_id, v_idx, v_game_id, v_game.sport, v_market, v_side,
      case when v_market = 'moneyline' then null else v_line end,
      v_price, v_dec, v_book,
      null, null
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
      'status', 'pending'
    );
  end loop;

  return jsonb_build_object(
    'id', v_parlay_id,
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
$$;


-- delete_parlay checks freshness of the leg book
create or replace function public.delete_parlay(p_parlay_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_parlay public.parlays%rowtype;
  v_leg record;
  v_quote public.quotes%rowtype;
  v_bq private.book_quotes%rowtype;
  v_fresh boolean;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select * into v_parlay from public.parlays where id = p_parlay_id and user_id = v_uid;
  if not found then
    raise exception 'PARLAY_NOT_FOUND: That parlay is already gone.';
  end if;
  -- Lock leg games and quotes in a stable order, matching the market sync.
  perform 1 from public.games g where g.game_id in (select l.game_id from public.parlay_legs l where l.parlay_id = p_parlay_id) order by g.game_id for share;
  perform 1 from public.quotes q where exists (select 1 from public.parlay_legs l where l.parlay_id = p_parlay_id and l.game_id = q.game_id and l.market = q.market and l.side = q.side) order by q.game_id, q.market, q.side for share;
  select * into v_parlay from public.parlays where id = p_parlay_id and user_id = v_uid for update;
  if not found then
    raise exception 'PARLAY_NOT_FOUND: That parlay is already gone.';
  end if;
  if v_parlay.status <> 'pending' then
    raise exception 'GAME_STARTED: This parlay is already graded, so it stays on your record.';
  end if;
  if exists (
    select 1 from public.parlay_legs l join public.games g on g.game_id = l.game_id
    where l.parlay_id = v_parlay.id and (g.status is distinct from 'scheduled' or g.start_utc <= clock_timestamp())
  ) then
    raise exception 'GAME_STARTED: A leg has started, so the parlay stays on your record.';
  end if;
  if v_parlay.line_locked_at is not null then
    raise exception 'PICK_LOCKED: The line or odds changed after you posted. This parlay is locked and stays on your record.';
  end if;

  for v_leg in
    select l.game_id, l.market, l.side, l.book, g.start_utc
    from public.parlay_legs l join public.games g on g.game_id = l.game_id
    where l.parlay_id = v_parlay.id
  loop
    v_fresh := false;
    select * into v_bq from private.book_quotes
    where game_id = v_leg.game_id and market = v_leg.market and side = v_leg.side
      and book_key = private.book_key(v_leg.book);
    if found then
      v_fresh := not v_bq.is_stale and v_bq.updated_at >= clock_timestamp() -
        (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end);
    else
      select * into v_quote from public.quotes
      where game_id = v_leg.game_id and market = v_leg.market and side = v_leg.side;
      v_fresh := found and private.book_key(v_quote.book) = private.book_key(v_leg.book) and not v_quote.is_stale and v_quote.updated_at >= clock_timestamp() -
       (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end);
    end if;
    if not v_fresh then
      raise exception 'QUOTE_STALE: Current odds are unavailable. Try again after the next refresh.';
    end if;
  end loop;

  -- A report about this person still needs a look, so point it at their profile.
  update public.reports r set target_type = 'profile', target_id = v_uid
  where r.status = 'open' and r.target_type = 'parlay' and r.target_id = v_parlay.id
    and not exists (select 1 from public.reports o where o.reporter_id = r.reporter_id and o.target_type = 'profile' and o.target_id = v_uid);
  delete from public.reports r
  where r.status = 'open' and r.target_type = 'parlay' and r.target_id = v_parlay.id;

  insert into private.deleted_parlays (parlay_id, user_id, posted_at)
  values (v_parlay.id, v_parlay.user_id, v_parlay.created_at)
  on conflict do nothing;
  delete from private.deleted_parlays d where d.user_id = v_uid and d.posted_at < now() - interval '3 days';

  delete from public.parlays where id = v_parlay.id;
  return true;
end;
$$;

