-- Live picks that keep up with the game. A score change no longer blocks a pick: it posts at the newest line when that is close to the one shown,
-- and asks again only after a real move. People can also enter the live line their own book gave them; like pregame, those don't count on leaderboards.

create or replace function public.get_live_line(p_game_id text) returns jsonb
language plpgsql security definer set search_path to '' as $$
declare v private.live_quotes%rowtype;
begin
  if auth.uid() is null then raise exception 'AUTH_REQUIRED'; end if;
  v := private.live_line(p_game_id, interval '4 seconds');
  return jsonb_build_object('game_id', v.game_id, 'live', v.state = 'in', 'state', v.state, 'detail', v.detail, 'away_score', v.away_score, 'home_score', v.home_score,
    'quotes', case when v.state = 'in' then v.quotes else '[]'::jsonb end, 'fetched_at', v.fetched_at, 'flexible', true);
end;
$$;

drop function if exists public.post_live_pick(text, text, text, integer, numeric, numeric, text, integer, integer);
create or replace function public.post_live_pick(p_game_id text, p_market text, p_side text, p_displayed_price integer, p_displayed_line numeric default null, p_units numeric default 1, p_note text default '',
  p_away_score integer default null, p_home_score integer default null, p_custom boolean default false, p_book text default null) returns jsonb
language plpgsql security definer set search_path to '' as $$
declare
  v_uid uuid := auth.uid(); v_profile public.profiles%rowtype; v_game public.games%rowtype; v_live private.live_quotes%rowtype; v_quote jsonb; v_pick public.picks%rowtype;
  v_day_start timestamptz := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York'; v_count integer;
  v_note text := trim(regexp_replace(coalesce(p_note, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
  v_line numeric; v_price integer; v_book text; v_custom boolean := false; v_wide boolean; v_moved boolean;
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
  if p_displayed_price is null or abs(p_displayed_price) < 100 or abs(p_displayed_price) > 10000 or (p_market <> 'moneyline' and p_displayed_line is null) then raise exception 'INVALID_LINE: Enter a line and odds.'; end if;
  select (select count(*) from public.picks where user_id = v_uid and created_at >= v_day_start) + (select count(*) from private.deleted_picks where user_id = v_uid and posted_at >= v_day_start) into v_count;
  if v_count >= 20 then raise exception 'DAILY_CAP_REACHED: Daily limit of 20 community picks reached.'; end if;

  v_live := private.live_line(p_game_id, interval '2 seconds');
  if v_live.state is distinct from 'in' then raise exception 'NOT_LIVE: This game is not being played right now.'; end if;
  select q into v_quote from jsonb_array_elements(v_live.quotes) q where q->>'market' = p_market and q->>'side' = p_side;
  if v_quote is null then raise exception 'QUOTE_NOT_FOUND: The sportsbook has paused that live line. Try again in a moment.'; end if;
  select * into v_game from public.games where game_id = p_game_id;
  v_line := (v_quote->>'line')::numeric; v_price := (v_quote->>'price')::integer; v_book := v_quote->>'book'; v_wide := v_game.sport in ('nba', 'ncaab', 'nfl', 'ncaaf');

  if p_custom then
    -- The line their own book gave them: a real one, near the live line, and never one of the near-certain prices we leave out.
    if p_displayed_price <= -1000 or (p_market = 'moneyline' and abs(private.price_chance(p_displayed_price) - private.price_chance(v_price)) > 0.15) or (p_market <> 'moneyline' and abs(p_displayed_price) > 400) then
      raise exception 'INVALID_LINE: Those odds are too far from the live % at %.', case when v_price > 0 then '+' else '' end || v_price, v_book;
    end if;
    if p_market <> 'moneyline' and (p_displayed_line * 2 <> trunc(p_displayed_line * 2) or (p_market = 'total' and p_displayed_line <= 0) or abs(p_displayed_line - v_line) > case when v_wide then 5 else 1.5 end) then
      raise exception 'INVALID_LINE: That line is too far from the live %, or not a half or whole number.', trim_scale(v_line);
    end if;
    if p_book is not null and p_book not in ('DraftKings', 'FanDuel', 'BetMGM', 'Caesars', 'BetRivers', 'bet365', 'Fanatics', 'Hard Rock', 'theScore Bet', 'Other') then raise exception 'INVALID_LINE: Pick a sportsbook from the list.'; end if;
    v_custom := p_displayed_price <> v_price or (p_market <> 'moneyline' and p_displayed_line <> v_line);
    v_price := p_displayed_price; if p_market <> 'moneyline' then v_line := p_displayed_line; end if; v_book := coalesce(p_book, v_book);
  else
    -- Small moves post at the newest line, never the old one. After a big move they get to look first.
    v_moved := abs(private.price_chance(p_displayed_price) - private.price_chance(v_price)) > case when p_market = 'moneyline' then 0.05 else 0.06 end
      or (p_market <> 'moneyline' and abs(p_displayed_line - v_line) > case when v_wide then 2 else 0.5 end);
    if v_moved then raise exception 'PRICE_CHANGED|%|%|%', coalesce(v_line::text, ''), v_price, v_book; end if;
  end if;

  insert into public.picks (user_id, game_id, sport, market, side, line, price, book, units, note, custom, live, live_away_score, live_home_score, live_detail)
  values (v_uid, v_game.game_id, v_game.sport, p_market, p_side, v_line, v_price, v_book, p_units, v_note, v_custom, true, v_live.away_score, v_live.home_score, v_live.detail)
  returning * into v_pick;
  return jsonb_build_object('id', v_pick.id, 'game_id', v_pick.game_id, 'market', v_pick.market, 'side', v_pick.side, 'line', v_pick.line, 'price', v_pick.price, 'book', v_pick.book, 'units', v_pick.units, 'custom', v_pick.custom,
    'live', true, 'live_detail', v_pick.live_detail, 'away_score', v_pick.live_away_score, 'home_score', v_pick.live_home_score);
exception when unique_violation then
  raise exception 'ALREADY_PICKED: You already posted a live % pick on this game.', p_market;
end;
$$;

revoke all on function public.get_live_line(text), public.post_live_pick(text, text, text, integer, numeric, numeric, text, integer, integer, boolean, text) from public, anon;
grant execute on function public.get_live_line(text), public.post_live_pick(text, text, text, integer, numeric, numeric, text, integer, integer, boolean, text) to authenticated;
