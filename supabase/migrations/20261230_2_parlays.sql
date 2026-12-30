-- Parlays: multi-leg community picks (2-8 independent legs, 1 per game)
-- Server-side quote validation, automatic per-leg grading, likes, and moderation.
-- Backwards-compatible with the existing main frontend (additive tables & RPCs).

create table if not exists public.parlays (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  units numeric(6,2) not null default 1.00
    check (units >= 0.01 and units <= 5.00 and units = trunc(units, 2)),
  combined_decimal numeric(12,6) not null check (combined_decimal > 1.0),
  combined_price integer not null check (combined_price <= -100 or combined_price >= 100),
  effective_decimal numeric(12,6),
  effective_price integer check (effective_price is null or effective_price <= -100 or effective_price >= 100),
  book text not null default 'Mixed',
  note text not null default '' check (char_length(note) <= 280),
  status text not null default 'pending' check (status in ('pending', 'won', 'lost', 'push', 'void')),
  net_units numeric(10,4),
  leg_count smallint not null check (leg_count between 2 and 8),
  line_locked_at timestamptz,
  graded_at timestamptz,
  created_at timestamptz not null default now()
);

create index if not exists idx_parlays_created on public.parlays (created_at desc, id desc);
create index if not exists idx_parlays_user_created on public.parlays (user_id, created_at desc, id desc);
create index if not exists idx_parlays_pending on public.parlays (status) where status = 'pending';

create table if not exists public.parlay_legs (
  id uuid primary key default gen_random_uuid(),
  parlay_id uuid not null references public.parlays(id) on delete cascade,
  leg_order smallint not null check (leg_order >= 1 and leg_order <= 8),
  game_id text not null references public.games(game_id) on delete restrict,
  sport text not null,
  market text not null check (market in ('moneyline', 'spread', 'total')),
  side text not null,
  line numeric,
  price integer not null check (price <= -100 or price >= 100),
  decimal_odds numeric(10,6) not null check (decimal_odds > 1.0),
  book text not null,
  status text not null default 'pending' check (status in ('pending', 'won', 'lost', 'push', 'void')),
  graded_at timestamptz,
  rx_side text,
  rx_line numeric,
  unique (parlay_id, game_id),
  unique (parlay_id, leg_order)
);

create index if not exists idx_parlay_legs_parlay on public.parlay_legs (parlay_id, leg_order);
create index if not exists idx_parlay_legs_game_pending on public.parlay_legs (game_id) where status = 'pending';

create table if not exists public.parlay_likes (
  parlay_id uuid not null references public.parlays(id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (parlay_id, user_id)
);

create table if not exists private.deleted_parlays (
  parlay_id uuid primary key,
  user_id uuid not null,
  posted_at timestamptz not null,
  deleted_at timestamptz not null default now()
);

create index if not exists idx_deleted_parlays_user_posted on private.deleted_parlays (user_id, posted_at desc);

-- Row Level Security
alter table public.parlays enable row level security;
alter table public.parlay_legs enable row level security;
alter table public.parlay_likes enable row level security;
alter table private.deleted_parlays enable row level security;

drop policy if exists parlays_read on public.parlays;
create policy parlays_read on public.parlays
  for select to anon, authenticated
  using (exists (
    select 1 from public.profiles pr
    where pr.user_id = parlays.user_id and not pr.is_banned
  ));

drop policy if exists parlay_legs_read on public.parlay_legs;
create policy parlay_legs_read on public.parlay_legs
  for select to anon, authenticated
  using (exists (
    select 1 from public.parlays pa
    join public.profiles pr on pr.user_id = pa.user_id
    where pa.id = parlay_legs.parlay_id and not pr.is_banned
  ));

drop policy if exists parlay_likes_read on public.parlay_likes;
create policy parlay_likes_read on public.parlay_likes
  for select to anon, authenticated
  using (true);

revoke all on table private.deleted_parlays from public, anon, authenticated;

-- Allow reporting parlays
alter table public.reports drop constraint if exists reports_target_type_check;
alter table public.reports add constraint reports_target_type_check
  check (target_type in ('pick', 'profile', 'message', 'parlay'));

-- Odds conversion helpers
create or replace function private.american_to_decimal(p_price integer)
returns numeric
language sql
immutable
set search_path = ''
as $$
  select case
    when p_price is null or (p_price > -100 and p_price < 100) then null
    when p_price > 0 then round(1.0 + (p_price::numeric / 100.0), 6)
    else round(1.0 + (100.0 / abs(p_price)::numeric), 6)
  end;
$$;

create or replace function private.decimal_to_american(p_dec numeric)
returns integer
language sql
immutable
set search_path = ''
as $$
  select case
    when p_dec is null or p_dec <= 1.0 then null
    when p_dec >= 2.0 then greatest(100, round((p_dec - 1.0) * 100.0)::integer)
    else least(-100, round(-100.0 / (p_dec - 1.0))::integer)
  end;
$$;

revoke all on function private.american_to_decimal(integer) from public, anon, authenticated;
revoke all on function private.decimal_to_american(numeric) from public, anon, authenticated;

-- Normalizes sportsbook names so "DraftKings", "draftkings" and "williamhill_us"/"Caesars" compare equal.
create or replace function private.book_key(p_book text)
returns text
language sql
immutable
set search_path = ''
as $$
  select case regexp_replace(lower(coalesce(p_book, '')), '[^a-z0-9]', '', 'g')
    when 'williamhillus' then 'caesars'
    when 'caesars' then 'caesars'
    when 'draftkingsespn' then 'draftkings'
    when 'espndraftkings' then 'draftkings'
    when 'betonlineag' then 'betonline'
    else regexp_replace(lower(coalesce(p_book, '')), '[^a-z0-9]', '', 'g')
  end;
$$;
revoke all on function private.book_key(text) from public, anon, authenticated;

-- Server-side validated parlay posting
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

    select * into v_quote
    from public.quotes
    where game_id = v_game_id and market = v_market and side = v_side;

    if not found then
      raise exception 'NO_QUOTE: No active price is available for % %.', v_game.away_abbr || '@' || v_game.home_abbr, v_side;
    end if;
    if v_quote.is_stale or v_quote.updated_at < now() - interval '90 minutes' then
      raise exception 'STALE_QUOTE: Prices are temporarily out of date for a leg. Try again after the next refresh.';
    end if;

    if v_disp_price is null
       or v_disp_price is distinct from v_quote.price
       or (v_market in ('spread', 'total') and (v_disp_line is null or v_disp_line is distinct from v_quote.line))
       or (v_disp_book is not null and private.book_key(v_disp_book) <> private.book_key(v_quote.book)) then
      raise exception 'PRICE_CHANGED|%|%|%|%',
        v_game_id, coalesce(v_quote.line::text, ''), v_quote.price::text, v_quote.book;
    end if;

    v_dec := private.american_to_decimal(v_quote.price);
    if v_dec is null or v_dec <= 1.0 then
      raise exception 'INVALID_QUOTE: Server price is invalid for %.', v_game_id;
    end if;
    v_combined_dec := v_combined_dec * v_dec;
    if not (v_quote.book = any(v_books)) then
      v_books := array_append(v_books, v_quote.book);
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

    select * into v_game from public.games where game_id = v_game_id;
    select * into v_quote from public.quotes where game_id = v_game_id and market = v_market and side = v_side;
    v_dec := private.american_to_decimal(v_quote.price);

    insert into public.parlay_legs (
      parlay_id, leg_order, game_id, sport, market, side, line, price, decimal_odds, book,
      rx_side, rx_line
    ) values (
      v_parlay_id, v_idx, v_game_id, v_game.sport, v_market, v_side,
      case when v_market = 'moneyline' then null else v_quote.line end,
      v_quote.price, v_dec, v_quote.book,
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
      'line', case when v_market = 'moneyline' then null else v_quote.line end,
      'price', v_quote.price,
      'decimal_odds', v_dec,
      'book', v_quote.book,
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

-- Community parlays feed (latest / following / user)
create or replace function public.get_community_parlays(
  p_mode text default 'latest',
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null,
  p_username text default null
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_limit integer := least(greatest(coalesce(p_limit, 20), 1), 50);
  v_mode text := lower(coalesce(p_mode, 'latest'));
  v_result jsonb;
begin
  with rows as (
    select
      pa.id,
      pa.user_id,
      pr.username,
      pr.avatar_version,
      pr.badge,
      pa.units,
      pa.combined_decimal,
      pa.combined_price,
      pa.effective_decimal,
      pa.effective_price,
      pa.book,
      pa.note,
      pa.status,
      pa.net_units,
      pa.leg_count,
      pa.line_locked_at,
      pa.graded_at,
      pa.created_at,
      (select count(*)::bigint from public.parlay_likes pl where pl.parlay_id = pa.id) as likes,
      case when v_uid is null then false else exists (
        select 1 from public.parlay_likes pl where pl.parlay_id = pa.id and pl.user_id = v_uid
      ) end as liked_by_me,
      coalesce((
        select jsonb_agg(jsonb_build_object(
          'id', l.id,
          'leg_order', l.leg_order,
          'game_id', l.game_id,
          'sport', l.sport,
          'away_abbr', g.away_abbr,
          'home_abbr', g.home_abbr,
          'start_utc', g.start_utc,
          'game_status', g.status,
          'away_score', gr.away_score,
          'home_score', gr.home_score,
          'market', l.market,
          'side', l.side,
          'line', l.line,
          'price', l.price,
          'decimal_odds', l.decimal_odds,
          'book', l.book,
          'status', l.status,
          'rx_side', l.rx_side,
          'rx_line', l.rx_line
        ) order by l.leg_order)
        from public.parlay_legs l
        join public.games g on g.game_id = l.game_id
        left join public.game_results gr on gr.game_id = l.game_id
        where l.parlay_id = pa.id
      ), '[]'::jsonb) as legs
    from public.parlays pa
    join public.profiles pr on pr.user_id = pa.user_id
    where not pr.is_banned
      and (p_before_created_at is null or (pa.created_at, pa.id) < (p_before_created_at, p_before_id))
      and (
        v_mode = 'latest'
        or (v_mode = 'following' and v_uid is not null and exists (
          select 1 from public.follows f where f.follower_id = v_uid and f.followed_id = pa.user_id
        ))
        or (v_mode = 'user' and p_username is not null and pr.username_lower = lower(p_username))
      )
    order by pa.created_at desc, pa.id desc
    limit v_limit
  )
  select coalesce(jsonb_agg(jsonb_build_object(
    'id', r.id,
    'kind', 'parlay',
    'user_id', r.user_id,
    'username', r.username,
    'avatar_version', r.avatar_version,
    'badge', r.badge,
    'units', r.units,
    'combined_decimal', r.combined_decimal,
    'combined_price', r.combined_price,
    'effective_decimal', r.effective_decimal,
    'effective_price', r.effective_price,
    'book', r.book,
    'note', r.note,
    'status', r.status,
    'net_units', r.net_units,
    'leg_count', r.leg_count,
    'line_locked_at', r.line_locked_at,
    'graded_at', r.graded_at,
    'created_at', r.created_at,
    'likes', r.likes,
    'liked_by_me', r.liked_by_me,
    'legs', r.legs
  ) order by r.created_at desc, r.id desc), '[]'::jsonb)
  into v_result
  from rows r;

  return v_result;
end;
$$;

-- Separate parlay record summary for profiles (keeps single-pick win % and streaks clean)
create or replace function public.get_user_parlay_summary(p_username text)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid;
  v_out jsonb;
begin
  select pr.user_id into v_uid
  from public.profiles pr
  where pr.username_lower = lower(coalesce(p_username, '')) and not pr.is_banned;

  if v_uid is null then
    return jsonb_build_object('total', 0, 'won', 0, 'lost', 0, 'push', 0, 'pending', 0, 'net_units', 0);
  end if;

  select jsonb_build_object(
    'total', count(*)::integer,
    'won', count(*) filter (where status = 'won')::integer,
    'lost', count(*) filter (where status = 'lost')::integer,
    'push', count(*) filter (where status in ('push', 'void'))::integer,
    'pending', count(*) filter (where status = 'pending')::integer,
    'net_units', coalesce(round(sum(coalesce(net_units, 0)), 2), 0)
  )
  into v_out
  from public.parlays
  where user_id = v_uid;

  return v_out;
end;
$$;

-- Toggle like on a parlay
create or replace function public.toggle_parlay_like(p_parlay_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_liked boolean;
  v_count bigint;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;
  if not exists (select 1 from public.profiles where user_id = v_uid and not is_banned) then
    raise exception 'PROFILE_REQUIRED';
  end if;
  if not exists (
    select 1 from public.parlays pa
    join public.profiles pr on pr.user_id = pa.user_id
    where pa.id = p_parlay_id and not pr.is_banned
  ) then
    raise exception 'PARLAY_NOT_FOUND';
  end if;

  if exists (select 1 from public.parlay_likes where parlay_id = p_parlay_id and user_id = v_uid) then
    delete from public.parlay_likes where parlay_id = p_parlay_id and user_id = v_uid;
    v_liked := false;
  else
    insert into public.parlay_likes (parlay_id, user_id) values (p_parlay_id, v_uid)
      on conflict do nothing;
    v_liked := true;
  end if;

  select count(*) into v_count from public.parlay_likes where parlay_id = p_parlay_id;
  return jsonb_build_object('parlay_id', p_parlay_id, 'liked', v_liked, 'likes', v_count);
end;
$$;

-- Delete a pending, unlocked pregame parlay. Same rules as public.delete_pick:
-- owner only, pending, no leg started, not locked by a line/odds move, and every
-- leg quote fresh (45 minutes when a leg starts within 3 hours, otherwise 90).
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
    select l.game_id, l.market, l.side, g.start_utc
    from public.parlay_legs l join public.games g on g.game_id = l.game_id
    where l.parlay_id = v_parlay.id
  loop
    select * into v_quote from public.quotes
    where game_id = v_leg.game_id and market = v_leg.market and side = v_leg.side;
    if not found or v_quote.is_stale or v_quote.updated_at < clock_timestamp() -
       (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end) then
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

-- Lock pending parlays too when a leg's quote moves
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
    );
  return new;
end;
$$;

-- Automatic parlay grading (per-leg grading -> parlay settlement)
create or replace function private.grade_pending_parlays()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_graded integer := 0;
begin
  -- 1) Grade individual pending legs using the same logic as single picks
  with calc as (
    select
      l.id,
      case
        when gr.is_void or g.status in ('canceled', 'postponed') then 'void'
        when gr.away_score is null or gr.home_score is null then null
        when l.market = 'moneyline' then
          case
            when l.side = 'DRAW' then
              case when gr.away_score = gr.home_score then 'won' else 'lost' end
            when l.side = g.away_abbr then
              case
                when gr.away_score > gr.home_score then 'won'
                when gr.away_score = gr.home_score then
                  case when l.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            when l.side = g.home_abbr then
              case
                when gr.home_score > gr.away_score then 'won'
                when gr.away_score = gr.home_score then
                  case when l.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            else null
          end
        when l.market = 'total' and l.line is not null then
          case
            when (gr.away_score + gr.home_score)::numeric = l.line then 'push'
            when l.side = 'over' then
              case when (gr.away_score + gr.home_score)::numeric > l.line then 'won' else 'lost' end
            when l.side = 'under' then
              case when (gr.away_score + gr.home_score)::numeric < l.line then 'won' else 'lost' end
            else null
          end
        when l.market = 'spread' and l.line is not null then
          case
            when l.side = g.away_abbr then
              case
                when (gr.away_score::numeric + l.line - gr.home_score::numeric) > 0 then 'won'
                when (gr.away_score::numeric + l.line - gr.home_score::numeric) < 0 then 'lost'
                else 'push'
              end
            when l.side = g.home_abbr then
              case
                when (gr.home_score::numeric + l.line - gr.away_score::numeric) > 0 then 'won'
                when (gr.home_score::numeric + l.line - gr.away_score::numeric) < 0 then 'lost'
                else 'push'
              end
            else null
          end
        else null
      end as new_status
    from public.parlay_legs l
    join public.games g on g.game_id = l.game_id
    left join public.game_results gr on gr.game_id = l.game_id
    where l.status = 'pending'
      and (gr.game_id is not null or g.status in ('canceled', 'postponed'))
  )
  update public.parlay_legs l
  set status = c.new_status, graded_at = now()
  from calc c
  where l.id = c.id and c.new_status is not null;

  -- 2) Settle pending parlays from their leg statuses:
  --    - Any lost leg loses the parlay immediately (-units).
  --    - When no pending legs remain: push/void legs drop out and won legs recompute odds.
  --    - If all legs pushed/voided -> push (or void if all void), net_units = 0.
  with agg as (
    select
      pa.id,
      pa.units,
      count(*) filter (where l.status = 'lost') as n_lost,
      count(*) filter (where l.status = 'pending') as n_pending,
      count(*) filter (where l.status = 'won') as n_won,
      count(*) filter (where l.status = 'push') as n_push,
      count(*) filter (where l.status = 'void') as n_void,
      round(exp(sum(ln(l.decimal_odds)) filter (where l.status = 'won')), 6) as won_dec
    from public.parlays pa
    join public.parlay_legs l on l.parlay_id = pa.id
    where pa.status = 'pending'
    group by pa.id, pa.units
  )
  update public.parlays pa
  set
    status = case
      when a.n_lost > 0 then 'lost'
      when a.n_pending > 0 then 'pending'
      when a.n_won = 0 then case when a.n_push > 0 then 'push' else 'void' end
      else 'won'
    end,
    effective_decimal = case
      when a.n_lost > 0 then pa.combined_decimal
      when a.n_pending > 0 then null
      when a.n_won = 0 then 1.000000
      else a.won_dec
    end,
    effective_price = case
      when a.n_lost > 0 then pa.combined_price
      when a.n_pending > 0 then null
      when a.n_won = 0 then null
      else private.decimal_to_american(a.won_dec)
    end,
    net_units = case
      when a.n_lost > 0 then -round(a.units, 4)
      when a.n_pending > 0 then null
      when a.n_won = 0 then 0.0000
      else round(a.units * (a.won_dec - 1.0), 4)
    end,
    graded_at = case
      when a.n_lost > 0 or a.n_pending = 0 then now()
      else null
    end
  from agg a
  where pa.id = a.id
    and (a.n_lost > 0 or a.n_pending = 0);

  get diagnostics v_graded = row_count;
  return v_graded;
end;
$$;

revoke all on function private.grade_pending_parlays() from public, anon, authenticated;

-- Hook parlay grading directly into private.grade_pending_picks() so sync_russdex_from_github()
-- automatically grades parlays on every sync cycle without any workflow/model changes.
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
  perform private.grade_pending_parlays();
  return v_graded;
end;
$$;

-- Moderation support for parlays
create or replace function public.moderator_clear_parlay_note(p_parlay_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
begin
  if v_mod is null or not private.is_moderator(v_mod) or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  update public.parlays set note = '' where id = p_parlay_id;
  update public.reports set status = 'reviewed' where status = 'open' and target_type = 'parlay' and target_id = p_parlay_id and reason = 'offensive_note';
  return true;
end;
$$;

create or replace function public.moderator_list_reports(
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
  v_limit integer := least(greatest(coalesce(p_limit, 20), 1), 50);
  v_result jsonb;
begin
  if v_mod is null
     or not exists (select 1 from private.moderators m where m.user_id = v_mod)
     or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  if (p_before_created_at is null) <> (p_before_id is null) then
    raise exception 'INVALID_CURSOR';
  end if;

  with page as (
    select r.*
    from public.reports r
    where r.status = 'open'
      and (p_before_created_at is null or (r.created_at, r.id) < (p_before_created_at, p_before_id))
    order by r.created_at desc, r.id desc
    limit v_limit + 1
  ),
  numbered as (
    select page.*, row_number() over (order by page.created_at desc, page.id desc) as rn from page
  ),
  items as (
    select n.rn, jsonb_build_object(
      'id', n.id,
      'target_type', n.target_type,
      'target_id', n.target_id,
      'reason', n.reason,
      'created_at', n.created_at,
      'target_user_id', pr.user_id,
      'username', pr.username,
      'username_hidden', coalesce(pr.username_hidden, false),
      'is_banned', coalesce(pr.is_banned, false),
      'is_protected', coalesce(pr.user_id = v_mod, false)
        or exists (select 1 from private.moderators m where m.user_id = pr.user_id),
      'open_count', (
        select count(*) from public.reports other
        where other.status = 'open' and other.target_type = n.target_type and other.target_id = n.target_id
      ),
      'pick', case when pk.id is null then null else jsonb_build_object(
        'sport', pk.sport,
        'market', pk.market,
        'side', pk.side,
        'line', pk.line,
        'price', pk.price,
        'note', pk.note,
        'away_abbr', g.away_abbr,
        'home_abbr', g.home_abbr,
        'status', pk.status
      ) end,
      'parlay', case when pa.id is null then null else jsonb_build_object(
        'leg_count', pa.leg_count,
        'combined_price', pa.combined_price,
        'units', pa.units,
        'note', pa.note,
        'status', pa.status
      ) end,
      'message', case when gm.id is null then null else jsonb_build_object('body', gm.body, 'removed', gm.removed, 'away_abbr', mg.away_abbr, 'home_abbr', mg.home_abbr, 'game_id', gm.game_id) end
    ) as item
    from numbered n
    left join public.picks pk on n.target_type = 'pick' and pk.id = n.target_id
    left join public.games g on g.game_id = pk.game_id
    left join public.parlays pa on n.target_type = 'parlay' and pa.id = n.target_id
    left join private.game_messages gm on n.target_type = 'message' and gm.id = n.target_id
    left join public.games mg on mg.game_id = gm.game_id
    left join public.profiles pr on pr.user_id = case
      when n.target_type = 'pick' then pk.user_id
      when n.target_type = 'parlay' then pa.user_id
      when n.target_type = 'profile' then n.target_id
      when n.target_type = 'message' then gm.user_id
    end
    where n.rn <= v_limit
  )
  select jsonb_build_object(
    'reports', coalesce((select jsonb_agg(items.item order by items.rn) from items), '[]'::jsonb),
    'has_more', (select count(*) > v_limit from page),
    'total', (select count(*) from public.reports where status = 'open')
  ) into v_result;
  return v_result;
end;
$$;

create or replace function public.moderator_resolve_report(p_report_id uuid, p_action text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
  v_report public.reports%rowtype;
  v_target uuid;
  v_hidden boolean;
  v_closed integer := 0;
begin
  if v_mod is null
     or not exists (select 1 from private.moderators m where m.user_id = v_mod)
     or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  if p_action is null or p_action not in ('dismiss', 'reviewed', 'hide_username', 'ban') then
    raise exception 'INVALID_ACTION';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('russdex_moderator_resolve_report'));

  select * into v_report from public.reports r where r.id = p_report_id for update;
  if not found then
    raise exception 'REPORT_NOT_FOUND: This report is no longer available.';
  end if;
  if v_report.status <> 'open' then
    raise exception 'REPORT_CLOSED: This report has already been reviewed.';
  end if;

  if p_action in ('dismiss', 'reviewed') then
    update public.reports
      set status = case when p_action = 'dismiss' then 'dismissed' else 'reviewed' end
      where id = v_report.id;
    get diagnostics v_closed = row_count;
    if p_action = 'dismiss' and v_report.target_type = 'message' then
      update private.game_messages m set removed = null where m.id = v_report.target_id and m.removed = 'reports';
      update public.reports r set status = 'dismissed' where r.status = 'open' and r.target_type = 'message' and r.target_id = v_report.target_id;
    end if;
  else
    if v_report.target_type = 'pick' then
      select pk.user_id into v_target from public.picks pk where pk.id = v_report.target_id;
    elsif v_report.target_type = 'parlay' then
      select pa.user_id into v_target from public.parlays pa where pa.id = v_report.target_id;
    elsif v_report.target_type = 'profile' then
      select pr.user_id into v_target from public.profiles pr where pr.user_id = v_report.target_id;
    elsif v_report.target_type = 'message' then
      select m.user_id into v_target from private.game_messages m where m.id = v_report.target_id;
    end if;
    if v_target is null then
      raise exception 'PROFILE_NOT_FOUND: The reported item no longer exists.';
    end if;

    select pr.username_hidden into v_hidden from public.profiles pr where pr.user_id = v_target for update;
    if not found then
      raise exception 'PROFILE_NOT_FOUND: The reported item no longer exists.';
    end if;
    if v_target = v_mod or exists (select 1 from private.moderators m where m.user_id = v_target) then
      raise exception 'PROTECTED_USER: Moderator accounts cannot be changed from this review page.';
    end if;

    if not (p_action = 'hide_username' and v_hidden) then
      perform public.moderate_user(v_target, p_action);
    end if;

    update public.reports r
      set status = 'reviewed'
      where r.status = 'open'
        and (
          (r.target_type = v_report.target_type and r.target_id = v_report.target_id)
          or (
            (p_action = 'ban' or r.reason = 'offensive_username')
            and (
              (r.target_type = 'profile' and r.target_id = v_target)
              or (r.target_type = 'pick' and exists (
                select 1 from public.picks pk where pk.id = r.target_id and pk.user_id = v_target
              ))
              or (r.target_type = 'parlay' and exists (
                select 1 from public.parlays pa where pa.id = r.target_id and pa.user_id = v_target
              ))
              or (p_action = 'ban' and r.target_type = 'message' and exists (
                select 1 from private.game_messages m where m.id = r.target_id and m.user_id = v_target
              ))
            )
          )
        );
    get diagnostics v_closed = row_count;
  end if;

  return jsonb_build_object('ok', true, 'action', p_action, 'closed', v_closed);
end;
$$;

-- Grants
grant select on public.parlays, public.parlay_legs, public.parlay_likes to anon, authenticated;
grant execute on function public.post_parlay(jsonb, numeric, text) to authenticated;
grant execute on function public.get_community_parlays(text, integer, timestamptz, uuid, text) to anon, authenticated;
grant execute on function public.get_user_parlay_summary(text) to anon, authenticated;
grant execute on function public.toggle_parlay_like(uuid) to authenticated;
grant execute on function public.delete_parlay(uuid) to authenticated;
grant execute on function public.moderator_clear_parlay_note(uuid) to authenticated;
grant execute on function public.moderator_list_reports(integer, timestamptz, uuid) to authenticated;
grant execute on function public.moderator_resolve_report(uuid, text) to authenticated;
