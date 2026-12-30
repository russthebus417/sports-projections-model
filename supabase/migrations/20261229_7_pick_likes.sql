-- Community pick likes: one like per user per pick, no notifications.

create table if not exists public.pick_likes (
  pick_id uuid not null references public.picks(id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (pick_id, user_id)
);

create index if not exists pick_likes_user_id_idx
  on public.pick_likes (user_id, created_at desc);

alter table public.pick_likes enable row level security;

revoke all on public.pick_likes from public, anon, authenticated;
grant select on public.pick_likes to anon, authenticated;
grant insert, delete on public.pick_likes to authenticated;

drop policy if exists pick_likes_public_read on public.pick_likes;
create policy pick_likes_public_read
  on public.pick_likes
  for select
  to anon, authenticated
  using (true);

drop policy if exists pick_likes_self_insert on public.pick_likes;
create policy pick_likes_self_insert
  on public.pick_likes
  for insert
  to authenticated
  with check (
    (select auth.uid()) = user_id
    and exists (
      select 1
      from public.profiles p
      where p.user_id = (select auth.uid())
        and not p.is_banned
    )
  );

drop policy if exists pick_likes_self_delete on public.pick_likes;
create policy pick_likes_self_delete
  on public.pick_likes
  for delete
  to authenticated
  using ((select auth.uid()) = user_id);

create or replace function public.toggle_pick_like(p_pick_id uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := (select auth.uid());
  v_banned boolean;
  v_liked boolean;
  v_count integer;
begin
  if v_uid is null then
    raise exception 'Sign in to like picks' using errcode = '42501';
  end if;

  select p.is_banned into v_banned
  from public.profiles p
  where p.user_id = v_uid;

  if not found then
    raise exception 'Choose a username first' using errcode = '42501';
  end if;
  if v_banned then
    raise exception 'Account is restricted' using errcode = '42501';
  end if;

  if not exists (
    select 1
    from public.picks pk
    join public.profiles pr on pr.user_id = pk.user_id
    where pk.id = p_pick_id
      and not pr.is_banned
  ) then
    raise exception 'Pick not found' using errcode = 'P0002';
  end if;

  delete from public.pick_likes
  where pick_id = p_pick_id
    and user_id = v_uid;

  if found then
    v_liked := false;
  else
    insert into public.pick_likes (pick_id, user_id)
    values (p_pick_id, v_uid)
    on conflict do nothing;
    v_liked := true;
  end if;

  select count(*)::integer into v_count
  from public.pick_likes
  where pick_id = p_pick_id;

  return jsonb_build_object(
    'pick_id', p_pick_id,
    'liked', v_liked,
    'likes', v_count
  );
end;
$$;

revoke all on function public.toggle_pick_like(uuid) from public, anon;
grant execute on function public.toggle_pick_like(uuid) to authenticated;

drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(
  p_mode text default 'latest',
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null,
  p_game_id text default null,
  p_username text default null
)
returns table(
  id uuid,
  user_id uuid,
  username text,
  avatar_version bigint,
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
  graded_at timestamptz,
  rx_side text,
  rx_line numeric,
  units numeric,
  note text,
  custom boolean,
  tails integer,
  fades integer,
  my_reaction text,
  badge text,
  source_pick_id uuid,
  source_kind text,
  source_username text,
  line_locked_at timestamptz,
  live boolean,
  live_away_score integer,
  live_home_score integer,
  live_detail text,
  likes integer,
  liked_by_me boolean
)
language sql
stable
set search_path to ''
as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom,
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='tail'),
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='fade'),
    (select a.kind from public.pick_attributions a join public.picks child on child.id=a.pick_id where a.source_pick_id=p.id and child.user_id=(select auth.uid()) limit 1),
    pr.badge, a.source_pick_id, a.kind, source_pr.username, p.line_locked_at,
    p.live, p.live_away_score, p.live_home_score, p.live_detail,
    (select count(*)::integer from public.pick_likes l where l.pick_id = p.id),
    exists (select 1 from public.pick_likes l where l.pick_id = p.id and l.user_id = (select auth.uid()))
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
