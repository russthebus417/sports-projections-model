-- Profiles: pictures, bios, and each pick measured against the books and against Russdex.
-- Run once in the Supabase SQL editor, after 20261228_3. Safe to run twice.

-- 1. Profile fields ----------------------------------------------------------------------------------------------------
alter table public.profiles add column if not exists bio text not null default '';
alter table public.profiles add column if not exists favorite_team text not null default '';
alter table public.profiles add column if not exists avatar_version bigint;
alter table public.profiles add column if not exists avatar_locked boolean not null default false;
alter table public.profiles drop constraint if exists profiles_bio_length;
alter table public.profiles add constraint profiles_bio_length check (char_length(bio) <= 160);
alter table public.profiles drop constraint if exists profiles_favorite_format;
alter table public.profiles add constraint profiles_favorite_format check (favorite_team = '' or favorite_team ~ '^[a-z]{2,6}/[A-Z0-9&-]{1,6}$');

-- 2. Pictures: one small JPEG per person, always at <user id>/avatar.jpg ------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('avatars', 'avatars', true, 204800, array['image/jpeg'])
on conflict (id) do update set public = excluded.public, file_size_limit = excluded.file_size_limit, allowed_mime_types = excluded.allowed_mime_types;

create or replace function private.can_upload_avatar(p_uid uuid)
returns boolean language sql stable security definer set search_path = '' as $$
  select exists (select 1 from public.profiles p where p.user_id = p_uid and not p.is_banned and not p.avatar_locked);
$$;
revoke all on function private.can_upload_avatar(uuid) from public, anon, authenticated;
grant execute on function private.can_upload_avatar(uuid) to authenticated;

drop policy if exists "avatars_own_read" on storage.objects;
create policy "avatars_own_read" on storage.objects for select to authenticated
  using (bucket_id = 'avatars' and (name = (select auth.uid())::text || '/avatar.jpg' or private.is_moderator((select auth.uid()))));
drop policy if exists "avatars_own_insert" on storage.objects;
create policy "avatars_own_insert" on storage.objects for insert to authenticated
  with check (bucket_id = 'avatars' and name = (select auth.uid())::text || '/avatar.jpg' and private.can_upload_avatar((select auth.uid())));
drop policy if exists "avatars_own_update" on storage.objects;
create policy "avatars_own_update" on storage.objects for update to authenticated
  using (bucket_id = 'avatars' and name = (select auth.uid())::text || '/avatar.jpg')
  with check (bucket_id = 'avatars' and name = (select auth.uid())::text || '/avatar.jpg' and private.can_upload_avatar((select auth.uid())));
drop policy if exists "avatars_own_delete" on storage.objects;
create policy "avatars_own_delete" on storage.objects for delete to authenticated
  using (bucket_id = 'avatars' and (name = (select auth.uid())::text || '/avatar.jpg' or private.is_moderator((select auth.uid()))));

create or replace function public.update_profile(p_bio text, p_favorite_team text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_bio text := trim(regexp_replace(coalesce(p_bio, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
  v_team text := trim(coalesce(p_favorite_team, ''));
  v_row public.profiles%rowtype;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_row from public.profiles where user_id = v_uid;
  if not found then raise exception 'PROFILE_REQUIRED: Choose a username first.'; end if;
  if v_row.is_banned then raise exception 'ACCOUNT_BANNED: This account cannot update its profile.'; end if;
  if char_length(v_bio) > 160 then raise exception 'INVALID_BIO: Keep your bio to 160 characters.'; end if;
  if v_bio ~* '(https?:|www\.|[a-z0-9-]\.(com|net|org|io|gg|bet|co|me|xyz|link|app)\M|[^[:space:]]+@[^[:space:]]+\.)' then
    raise exception 'INVALID_BIO: Links and email addresses are not allowed in a bio.';
  end if;
  if exists (select 1 from private.reserved_usernames r where r.reason = 'offensive' and lower(v_bio) ~ ('\m' || r.username_lower || 's?\M')) then
    raise exception 'INVALID_BIO: Please choose different words for your bio.';
  end if;
  if v_team <> '' and v_team !~ '^[a-z]{2,6}/[A-Z0-9&-]{1,6}$' then raise exception 'INVALID_TEAM: Pick a team from the list.'; end if;
  update public.profiles set bio = v_bio, favorite_team = v_team, updated_at = now() where user_id = v_uid;
  return jsonb_build_object('bio', v_bio, 'favorite_team', v_team);
end;
$$;
revoke all on function public.update_profile(text, text) from public, anon, authenticated;
grant execute on function public.update_profile(text, text) to authenticated;

-- Called after the file is uploaded (true) or removed (false).
create or replace function public.set_avatar(p_on boolean)
returns bigint language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_version bigint;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  if p_on then
    if not private.can_upload_avatar(v_uid) then raise exception 'AVATAR_LOCKED: Pictures are turned off for this account.'; end if;
    if not exists (select 1 from storage.objects o where o.bucket_id = 'avatars' and o.name = v_uid::text || '/avatar.jpg') then
      raise exception 'AVATAR_MISSING: The picture did not finish uploading. Please try again.';
    end if;
    v_version := (extract(epoch from now()) * 1000)::bigint;
  end if;
  update public.profiles set avatar_version = v_version, updated_at = now() where user_id = v_uid;
  return v_version;
end;
$$;
revoke all on function public.set_avatar(boolean) from public, anon, authenticated;
grant execute on function public.set_avatar(boolean) to authenticated;

-- Moderators: take down a picture and bio, or let someone use pictures again.
create or replace function public.moderator_clear_profile(p_user_id uuid, p_allow boolean default false)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  v_mod uuid := auth.uid();
begin
  if v_mod is null or not private.is_moderator(v_mod) or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  if not p_allow and exists (select 1 from private.moderators m where m.user_id = p_user_id) then
    raise exception 'PROTECTED_USER: Moderator accounts cannot be changed here.';
  end if;
  if p_allow then
    update public.profiles set avatar_locked = false, updated_at = now() where user_id = p_user_id;
  else
    update public.profiles set avatar_version = null, avatar_locked = true, bio = '', updated_at = now() where user_id = p_user_id;
    update public.reports set status = 'reviewed' where status = 'open' and target_type = 'profile' and target_id = p_user_id and reason = 'offensive_picture';
  end if;
  return true;
end;
$$;
revoke all on function public.moderator_clear_profile(uuid, boolean) from public, anon, authenticated;
grant execute on function public.moderator_clear_profile(uuid, boolean) to authenticated;

alter table public.reports drop constraint if exists reports_reason_check;
alter table public.reports add constraint reports_reason_check check (reason in ('offensive_username', 'offensive_picture', 'spam', 'impersonation', 'harassment', 'other'));

-- 3. What the books and Russdex said, saved with every pick --------------------------------------------------------------
create table if not exists private.market_refs (
  game_id text not null references public.games(game_id) on delete cascade,
  market text not null,
  side text not null,
  line numeric,                -- the books' usual line, from this side's point of view
  fair numeric,                -- chance the books' odds give this side, fee taken out
  model numeric,               -- chance Russdex gives it
  updated_at timestamptz not null default now(),
  primary key (game_id, market, side)
);
alter table private.market_refs enable row level security;
revoke all on private.market_refs from public, anon, authenticated;

alter table public.picks add column if not exists market_line numeric;    -- books' usual line when posted
alter table public.picks add column if not exists market_prob numeric;    -- books' chance for this pick when posted
alter table public.picks add column if not exists open_prob numeric;      -- books' chance at their usual line when posted
alter table public.picks add column if not exists close_line numeric;     -- the same two just before the game
alter table public.picks add column if not exists close_prob numeric;
alter table public.picks add column if not exists line_move smallint;     -- 1 the line moved toward the pick, -1 away, 0 neither
alter table public.picks add column if not exists rx_side text;           -- the side Russdex liked more than the books did when the pick was posted
alter table public.picks add column if not exists rx_line numeric;
alter table public.picks add column if not exists rx_price integer;
alter table public.picks add column if not exists rx_status text;
alter table public.picks add column if not exists rx_units numeric(10, 4);

create or replace function private.decimal_or_null(p text)
returns numeric language sql immutable set search_path = '' as $$
  select case when p ~ '^-?[0-9]{1,9}(\.[0-9]+)?$' then p::numeric else null end;
$$;

create or replace function private.price_chance(p_price integer)
returns numeric language sql immutable set search_path = '' as $$
  select case when p_price > 0 then 100.0 / (p_price + 100) when p_price < 0 then (-p_price)::numeric / (100 - p_price) end;
$$;

create or replace function private.price_units(p_status text, p_price integer)
returns numeric language sql immutable set search_path = '' as $$
  select case p_status when 'won' then round(case when p_price > 0 then p_price / 100.0 else 100.0 / (-p_price) end, 4) when 'lost' then -1 when 'push' then 0 when 'void' then 0 end;
$$;

-- Same rules as private.grade_pending_picks().
create or replace function private.grade_side(p_sport text, p_market text, p_side text, p_line numeric, p_away text, p_home text, p_away_score integer, p_home_score integer)
returns text language sql immutable set search_path = '' as $$
  select case
    when p_away_score is null or p_home_score is null then null
    when p_market = 'moneyline' and p_side = 'DRAW' then case when p_away_score = p_home_score then 'won' else 'lost' end
    when p_market = 'moneyline' and p_side in (p_away, p_home) then
      case when p_away_score = p_home_score then case when p_sport = 'soccer' then 'lost' else 'push' end
           when (p_away_score > p_home_score) = (p_side = p_away) then 'won' else 'lost' end
    when p_line is null then null
    when p_market = 'total' and p_side in ('over', 'under') then
      case when p_away_score + p_home_score = p_line then 'push' when (p_away_score + p_home_score > p_line) = (p_side = 'over') then 'won' else 'lost' end
    when p_market = 'spread' and p_side in (p_away, p_home) then
      case sign((case when p_side = p_away then p_away_score - p_home_score else p_home_score - p_away_score end) + p_line) when 1 then 'won' when -1 then 'lost' else 'push' end
  end;
$$;

create or replace function private.store_market_refs(p_dash jsonb)
returns integer language plpgsql security definer set search_path = '' as $$
declare
  v_count integer;
begin
  with rows as (
    select distinct on (game_id, market, side) * from (
      select (g->>'sport') || ':' || (g->>'event_id') as game_id, m->>'market' as market,
        case when s.k = 'd' then 'DRAW' else m->'side_labels'->>s.k end as side,
        case when m->>'market' = 'total' then private.decimal_or_null(m->'consensus'->>'line')
             when m->>'market' = 'spread' then private.decimal_or_null(m->'consensus'->>'line') * case when s.k = 'a' then -1 else 1 end end as line,
        private.decimal_or_null(m->'consensus'->>(case s.k when 'd' then 'fair_prob_draw' else 'fair_prob_' || s.k end)) as fair,
        private.decimal_or_null(m->'model'->>(case s.k when 'd' then 'prob_draw' else 'prob_' || s.k end)) as model
      from jsonb_array_elements(private.json_array(p_dash->'slate')) g,
           jsonb_array_elements(private.json_array(g->'markets')) m,
           (values ('a'), ('b'), ('d')) s(k)
      where m->>'market' in ('moneyline', 'spread', 'total') and (s.k <> 'd' or (g->>'sport' = 'soccer' and m->>'market' = 'moneyline'))
        and not (g->>'sport' = 'ufc' and m->>'market' = 'total')
    ) x where side is not null
  )
  insert into private.market_refs (game_id, market, side, line, fair, model, updated_at)
  select r.game_id, r.market, r.side, r.line, r.fair, r.model, now()
  from rows r join public.games gm on gm.game_id = r.game_id
  where gm.start_utc > now() and r.fair between 0.001 and 0.999
  on conflict (game_id, market, side) do update set line = excluded.line, fair = excluded.fair, model = excluded.model, updated_at = excluded.updated_at;
  get diagnostics v_count = row_count;
  -- Keep the latest pregame numbers on open picks; they stop changing at the start, so they end up as the closing line.
  update public.picks p set close_line = r.line, close_prob = r.fair
  from private.market_refs r join public.games gm on gm.game_id = r.game_id
  where p.status = 'pending' and r.game_id = p.game_id and r.market = p.market and r.side = p.side
    and gm.start_utc > now() and r.updated_at > now() - interval '45 minutes';
  delete from private.market_refs r using public.games gm where gm.game_id = r.game_id and gm.start_utc < now() - interval '3 days';
  return v_count;
end;
$$;

create or replace function private.stamp_pick()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  v_ref private.market_refs%rowtype;
begin
  select * into v_ref from private.market_refs r where r.game_id = new.game_id and r.market = new.market and r.side = new.side;
  new.market_line := v_ref.line;
  -- A shopped line can differ from the usual one; then its own price says best what the books think of it.
  new.market_prob := case when v_ref.fair is not null and v_ref.line is not distinct from new.line then v_ref.fair else private.price_chance(new.price) end;
  new.open_prob := v_ref.fair; new.close_line := v_ref.line; new.close_prob := v_ref.fair;
  new.line_move := null; new.rx_status := null; new.rx_units := null; new.rx_side := null; new.rx_line := null; new.rx_price := null;
  select r.side, q.line, q.price into new.rx_side, new.rx_line, new.rx_price
  from private.market_refs r join public.quotes q on q.game_id = r.game_id and q.market = r.market and q.side = r.side
  where r.game_id = new.game_id and r.market = new.market and r.model is not null and r.fair is not null and r.model - r.fair > 0.002
  order by r.model - r.fair desc limit 1;
  return new;
end;
$$;
drop trigger if exists stamp_pick on public.picks;
create trigger stamp_pick before insert on public.picks for each row execute function private.stamp_pick();

create or replace function private.finish_pick()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  v_game public.games%rowtype;
  v_result public.game_results%rowtype;
begin
  if old.status <> 'pending' or new.status = 'pending' then return new; end if;
  if new.status = 'void' then
    if new.rx_side is not null then new.rx_status := 'void'; new.rx_units := 0; end if;
    return new;
  end if;
  select * into v_game from public.games where game_id = new.game_id;
  select * into v_result from public.game_results where game_id = new.game_id;
  if new.rx_side is not null then
    new.rx_status := private.grade_side(new.sport, new.market, new.rx_side, new.rx_line, v_game.away_abbr, v_game.home_abbr, v_result.away_score, v_result.home_score);
    new.rx_units := private.price_units(new.rx_status, new.rx_price);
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
drop trigger if exists finish_pick on public.picks;
create trigger finish_pick before update of status on public.picks for each row execute function private.finish_pick();

revoke all on function private.decimal_or_null(text) from public, anon, authenticated;
revoke all on function private.price_chance(integer) from public, anon, authenticated;
revoke all on function private.price_units(text, integer) from public, anon, authenticated;
revoke all on function private.grade_side(text, text, text, numeric, text, text, integer, integer) from public, anon, authenticated;
revoke all on function private.store_market_refs(jsonb) from public, anon, authenticated;
revoke all on function private.stamp_pick() from public, anon, authenticated;
revoke all on function private.finish_pick() from public, anon, authenticated;

-- 4. Profile page, feed and leaderboard ----------------------------------------------------------------------------------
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
    'total', (select jsonb_build_object('w', count(*) filter (where status = 'won'), 'l', count(*) filter (where status = 'lost'), 'p', count(*) filter (where status = 'push'), 'units', round(coalesce(sum(net_units), 0), 2)) from done),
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
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line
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

drop function if exists public.get_leaderboard(text, integer);
create function public.get_leaderboard(p_period text default 'week', p_limit integer default 50)
returns table (user_id uuid, username text, avatar_version bigint, wins bigint, losses bigint, pushes bigint, graded_count bigint, net_units numeric, follower_count bigint)
language sql stable security invoker set search_path = '' as $$
  select p.user_id, pr.username, pr.avatar_version, count(*) filter (where p.status = 'won'), count(*) filter (where p.status = 'lost'), count(*) filter (where p.status = 'push'),
    count(*), round(coalesce(sum(p.net_units), 0), 2), (select count(*) from public.follows f where f.followed_id = p.user_id)
  from public.picks p join public.profiles pr on pr.user_id = p.user_id
  where not pr.is_banned and p.status in ('won', 'lost', 'push')
    and (p_period = 'all' or (p_period = 'week' and p.graded_at >= now() - interval '7 days'))
  group by p.user_id, pr.username, pr.avatar_version
  having count(*) >= 10
  order by 8 desc, 4 desc, 7 desc
  limit greatest(1, least(coalesce(p_limit, 50), 100));
$$;
revoke all on function public.get_leaderboard(text, integer) from public;
grant execute on function public.get_leaderboard(text, integer) to anon, authenticated;

-- 5. The 10-minute sync, now also saving what the books and Russdex say ---------------------------------------------------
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

notify pgrst, 'reload schema';
