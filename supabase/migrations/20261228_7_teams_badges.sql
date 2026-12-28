-- Several favorite teams, and badges earned from graded picks.
-- Run once in the Supabase SQL editor, after 20261228_6_tail_fade.sql. Safe to run twice.

do $$ begin
  if to_regclass('public.pick_reactions') is null then raise exception 'Run 20261228_6_tail_fade.sql first, then this file.'; end if;
end $$;

-- 1. Teams: up to 8, first one is the main team ------------------------------------------------------------------------------
alter table public.profiles add column if not exists favorite_teams text[] not null default '{}';
alter table public.profiles add column if not exists badge text not null default '';      -- the badge shown next to the name
alter table public.profiles drop constraint if exists profiles_favorite_teams_max;
alter table public.profiles add constraint profiles_favorite_teams_max check (cardinality(favorite_teams) <= 8);
update public.profiles set favorite_teams = array[favorite_team] where favorite_team <> '' and favorite_teams = '{}';

create or replace function public.update_profile(p_bio text, p_favorite_teams text[])
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_bio text := trim(regexp_replace(coalesce(p_bio, ''), '[[:cntrl:][:space:]]+', ' ', 'g'));
  v_teams text[];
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
  -- Keep their order, drop repeats and blanks.
  select coalesce(array_agg(t order by n), '{}') into v_teams
  from (select trim(x) as t, min(o) as n from unnest(coalesce(p_favorite_teams, '{}')) with ordinality u(x, o) where trim(coalesce(x, '')) <> '' group by 1) z;
  if cardinality(v_teams) > 8 then raise exception 'INVALID_TEAM: Choose up to 8 teams.'; end if;
  if exists (select 1 from unnest(v_teams) t where t !~ '^[a-z]{2,6}/[A-Z0-9&-]{1,6}$') then raise exception 'INVALID_TEAM: Pick a team from the list.'; end if;
  update public.profiles set bio = v_bio, favorite_teams = v_teams, favorite_team = coalesce(v_teams[1], ''), updated_at = now() where user_id = v_uid;
  return jsonb_build_object('bio', v_bio, 'favorite_teams', to_jsonb(v_teams));
end;
$$;
revoke all on function public.update_profile(text, text[]) from public, anon, authenticated;
grant execute on function public.update_profile(text, text[]) to authenticated;

-- Pages opened before this update still send one team: change the main team and keep the rest.
create or replace function public.update_profile(p_bio text, p_favorite_team text)
returns jsonb language sql security definer set search_path = '' as $$
  select public.update_profile(p_bio, array[p_favorite_team] || coalesce((select p.favorite_teams[2:] from public.profiles p where p.user_id = auth.uid()), '{}'));
$$;
revoke all on function public.update_profile(text, text) from public, anon, authenticated;
grant execute on function public.update_profile(text, text) to authenticated;

-- 2. Badges -----------------------------------------------------------------------------------------------------------------
-- Worked out from graded picks, which can't be deleted, so a badge once earned stays. Typed-in lines don't count.
-- Nothing here rewards bigger bets or posting every day. Names and artwork live in community.js.
create or replace function public.get_badges(p_user_id uuid)
returns jsonb language sql stable security invoker set search_path = '' as $$
  with p as (
    select k.*, row_number() over (order by k.graded_at, k.created_at, k.id) as n, sum(k.net_units) over (order by k.graded_at, k.created_at, k.id) as running
    from public.picks k where k.user_id = p_user_id and k.status in ('won', 'lost', 'push') and not k.custom
  ),
  runs as (      -- each loss starts a new run; pushes don't break one
    select count(*) filter (where status = 'won') as wins
    from (select status, count(*) filter (where status = 'lost') over (order by n) as run from p) x group by run
  ),
  won as (select * from p where status = 'won'),
  b(ord, id, value, goals) as (values
    (1, 'founder', (select count(*) from public.profiles f where f.user_id = p_user_id and f.created_at < '2027-02-01 05:00+00'), array[1]),
    (2, 'first', (select least(count(*), 1) from p), array[1]),
    (3, 'streak', (select coalesce(max(wins), 0) from runs), array[3, 5, 10]),
    (4, 'underdog', (select count(*) from won where price >= 150), array[1, 5, 15]),
    (5, 'russdex', (select count(*) from won where rx_side is not null and rx_side <> side and rx_status = 'lost'), array[1, 10, 30]),
    (6, 'mover', (select count(*) from p where line_move = 1), array[5, 25, 75]),
    (7, 'green', (select coalesce(max(n), 0) from p where running > 0), array[25, 100, 250]),
    (8, 'sports', (select count(distinct sport) from won), array[3, 5, 7]),
    (9, 'loyal', (select coalesce(max(c), 0) from (select count(*) as c from won where market in ('moneyline', 'spread') and side <> 'DRAW' group by sport, side) t), array[5, 15, 40]),
    (10, 'reasons', (select count(*) from p where note <> ''), array[5, 25, 100]),
    (11, 'crowd', (select coalesce(sum(tails), 0) from won), array[5, 25, 100]),
    (12, 'record', (select count(*) from p), array[25, 100, 250])
  )
  select jsonb_agg(jsonb_build_object('id', id, 'value', value, 'goals', to_jsonb(goals)) order by ord) from b;
$$;
revoke all on function public.get_badges(uuid) from public;
grant execute on function public.get_badges(uuid) to anon, authenticated;

create or replace function public.set_badge(p_badge text)
returns text language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_badge text := coalesce(p_badge, '');
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  if not exists (select 1 from public.profiles p where p.user_id = v_uid and not p.is_banned) then raise exception 'PROFILE_REQUIRED: Choose a username first.'; end if;
  if v_badge <> '' and not exists (
    select 1 from jsonb_array_elements(public.get_badges(v_uid)) b where b->>'id' = v_badge and (b->>'value')::numeric >= (b->'goals'->>0)::numeric
  ) then
    raise exception 'INVALID_BADGE: You have not earned that badge yet.';
  end if;
  update public.profiles set badge = v_badge, updated_at = now() where user_id = v_uid;
  return v_badge;
end;
$$;
revoke all on function public.set_badge(text) from public, anon, authenticated;
grant execute on function public.set_badge(text) to authenticated;

-- 3. Profile and feed -------------------------------------------------------------------------------------------------------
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
    'user', (select jsonb_build_object('user_id', user_id, 'username', username, 'bio', bio, 'favorite_team', favorite_team, 'favorite_teams', to_jsonb(favorite_teams), 'badge', badge, 'avatar_version', avatar_version, 'avatar_locked', avatar_locked, 'created_at', created_at,
              'followers', (select count(*) from public.follows f where f.followed_id = who.user_id), 'following', (select count(*) from public.follows f where f.follower_id = who.user_id)) from who),
    'badges', public.get_badges((select user_id from who)),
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
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric, note text, custom boolean, tails integer, fades integer, my_reaction text, badge text
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom, p.tails, p.fades,
    (select r.kind from public.pick_reactions r where r.pick_id = p.id and r.user_id = (select auth.uid())), pr.badge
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

-- 4. Who follows whom, and your own record on picks you tailed or faded --------------------------------------------------------
create or replace function public.get_follow_list(p_username text, p_kind text, p_limit integer default 100)
returns table (user_id uuid, username text, avatar_version bigint, badge text, wins bigint, losses bigint)
language sql stable security invoker set search_path = '' as $$
  select o.user_id, o.username, o.avatar_version, o.badge,
    (select count(*) from public.picks k where k.user_id = o.user_id and k.status = 'won'), (select count(*) from public.picks k where k.user_id = o.user_id and k.status = 'lost')
  from public.profiles w
  join public.follows f on (p_kind = 'followers' and f.followed_id = w.user_id) or (p_kind = 'following' and f.follower_id = w.user_id)
  join public.profiles o on o.user_id = case when p_kind = 'followers' then f.follower_id else f.followed_id end
  where w.username_lower = lower(coalesce(p_username, '')) and not w.is_banned and not o.is_banned
  order by f.created_at desc, o.username
  limit greatest(1, least(coalesce(p_limit, 100), 200));
$$;
revoke all on function public.get_follow_list(text, text, integer) from public;
grant execute on function public.get_follow_list(text, text, integer) to anon, authenticated;

-- Only ever the caller's own: the row rules on pick_reactions hide everyone else's.
create or replace function public.get_my_tails()
returns jsonb language sql stable security invoker set search_path = '' as $$
  select jsonb_build_object(
    'tail', jsonb_build_object('w', count(*) filter (where r.kind = 'tail' and k.status = 'won'), 'l', count(*) filter (where r.kind = 'tail' and k.status = 'lost'), 'open', count(*) filter (where r.kind = 'tail' and k.status = 'pending')),
    'fade', jsonb_build_object('w', count(*) filter (where r.kind = 'fade' and k.status = 'lost'), 'l', count(*) filter (where r.kind = 'fade' and k.status = 'won'), 'open', count(*) filter (where r.kind = 'fade' and k.status = 'pending')))
  from public.pick_reactions r join public.picks k on k.id = r.pick_id where r.user_id = (select auth.uid());
$$;
revoke all on function public.get_my_tails() from public, anon, authenticated;
grant execute on function public.get_my_tails() to authenticated;

notify pgrst, 'reload schema';
