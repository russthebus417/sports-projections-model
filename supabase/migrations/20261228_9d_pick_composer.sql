-- Decimal community-pick units. Run after 20261228_5_units_and_delete.sql.
-- Keep existing picks, prices, grading, authorizations and daily caps unchanged.
begin;

alter table public.picks drop constraint if exists picks_units_range;
-- Unconstrained numeric plus a scale check avoids silently rounding invalid input.
alter table public.picks alter column units type numeric;
alter table public.picks add constraint picks_units_range
  check (units between 0.01 and 5 and units = trunc(units, 2));

create or replace function public.post_pick(
  p_game_id text,
  p_market text,
  p_side text,
  p_displayed_price integer,
  p_displayed_line numeric default null,
  p_units numeric default 1,
  p_note text default '',
  p_custom boolean default false,      -- the price and line are the poster's own, not the one on screen
  p_book text default null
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
$$;
revoke all on function public.post_pick(text, text, text, integer, numeric, numeric, text, boolean, text) from public, anon, authenticated;
grant execute on function public.post_pick(text, text, text, integer, numeric, numeric, text, boolean, text) to authenticated;


-- A derived pick is a normal, independently graded pick. Attribution never
-- changes the original pick and is automatically removed with either pick.
create table if not exists public.pick_attributions (
  pick_id uuid primary key references public.picks(id) on delete cascade,
  source_pick_id uuid not null references public.picks(id) on delete cascade,
  kind text not null check (kind in ('tail', 'fade')),
  check (pick_id <> source_pick_id)
);
create index if not exists idx_pick_attributions_source on public.pick_attributions(source_pick_id);
alter table public.pick_attributions enable row level security;
revoke all on public.pick_attributions from public, anon, authenticated;
grant select on public.pick_attributions to anon, authenticated;
drop policy if exists pick_attributions_read on public.pick_attributions;
create policy pick_attributions_read on public.pick_attributions for select to anon, authenticated
using (exists(select 1 from public.picks p join public.profiles pr on pr.user_id=p.user_id where p.id=pick_id and not pr.is_banned)
  and exists(select 1 from public.picks p join public.profiles pr on pr.user_id=p.user_id where p.id=source_pick_id and not pr.is_banned));

-- Lock the source and use the existing post_pick checks (auth, prices, timing,
-- duplicate and daily caps, notes, units). Attribution and posting are atomic.
create or replace function public.post_derived_pick(
  p_source_pick_id uuid, p_kind text, p_side text, p_displayed_price integer,
  p_displayed_line numeric default null, p_units numeric default 1,
  p_note text default '', p_custom boolean default false, p_book text default null
)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_source public.picks%rowtype;
  v_post jsonb;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  if p_kind is null or p_kind not in ('tail','fade') then
    raise exception 'INVALID_REACTION: Choose Tail or Fade.';
  end if;
  select * into v_source from public.picks where id=p_source_pick_id for key share;
  if not found or not exists (select 1 from public.profiles pr where pr.user_id=v_source.user_id and not pr.is_banned) then
    raise exception 'PICK_NOT_FOUND: The original pick is no longer available.';
  end if;
  if v_source.user_id=v_uid then raise exception 'INVALID_REACTION: Choose someone else''s pick.'; end if;
  if v_source.status <> 'pending' then raise exception 'GAME_STARTED: This pick is no longer open.'; end if;
  if p_side is null or (p_kind='tail' and p_side is distinct from v_source.side)
      or (p_kind='fade' and p_side is not distinct from v_source.side) then
    raise exception 'INVALID_REACTION: Choose the matching side to tail, or an opposing outcome to fade.';
  end if;
  v_post := public.post_pick(v_source.game_id, v_source.market, p_side, p_displayed_price,
    p_displayed_line, p_units, p_note, p_custom, p_book);
  insert into public.pick_attributions(pick_id, source_pick_id, kind)
    values ((v_post->>'id')::uuid, v_source.id, p_kind);
  return v_post;
end;
$$;
revoke all on function public.post_derived_pick(uuid, text, text, integer, numeric, numeric, text, boolean, text) from public, anon, authenticated;
grant execute on function public.post_derived_pick(uuid, text, text, integer, numeric, numeric, text, boolean, text) to authenticated;

-- Public counts now describe actual posted picks, not historical reactions.
-- Keep the old reaction rows intact without pretending that they were picks.
drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(
  p_mode text default 'latest', p_limit integer default 20, p_before_created_at timestamptz default null,
  p_before_id uuid default null, p_game_id text default null, p_username text default null
)
returns table (
  id uuid, user_id uuid, username text, avatar_version bigint, game_id text, sport text, away_abbr text, home_abbr text, start_utc timestamptz, game_status text,
  market text, side text, line numeric, price integer, book text, status text, net_units numeric, away_score integer, home_score integer,
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric, note text, custom boolean, tails integer, fades integer, my_reaction text, badge text, source_pick_id uuid, source_kind text, source_username text
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom,
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='tail'),
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='fade'),
    (select a.kind from public.pick_attributions a join public.picks child on child.id=a.pick_id where a.source_pick_id=p.id and child.user_id=(select auth.uid()) limit 1),
    pr.badge, a.source_pick_id, a.kind, source_pr.username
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
revoke all on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) from public;
grant execute on function public.get_community_feed(text, integer, timestamptz, uuid, text, text) to anon, authenticated;


-- Compare the result of the user's own posted pick, including its actual line.
create or replace function public.get_my_tails()
returns jsonb language sql stable security invoker set search_path = '' as $$
  select jsonb_build_object(
    'basis', 'posted_picks',
    'tail', jsonb_build_object('w', count(*) filter (where a.kind='tail' and k.status='won'), 'l', count(*) filter (where a.kind='tail' and k.status='lost'), 'open', count(*) filter (where a.kind='tail' and k.status='pending')),
    'fade', jsonb_build_object('w', count(*) filter (where a.kind='fade' and k.status='won'), 'l', count(*) filter (where a.kind='fade' and k.status='lost'), 'open', count(*) filter (where a.kind='fade' and k.status='pending')))
  from public.pick_attributions a join public.picks k on k.id=a.pick_id where k.user_id=(select auth.uid());
$$;
revoke all on function public.get_my_tails() from public, anon, authenticated;
grant execute on function public.get_my_tails() to authenticated;

-- The frontend checks this before offering hundredth-unit entry and attribution.
create or replace function public.community_decimal_units()
returns boolean language sql stable security invoker set search_path = ''
as $$ select true $$;
revoke all on function public.community_decimal_units() from public, anon, authenticated;
grant execute on function public.community_decimal_units() to anon, authenticated;
notify pgrst, 'reload schema';
commit;
