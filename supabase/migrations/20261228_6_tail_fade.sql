-- Tail and Fade: say you're with or against someone's pick, until its game starts. Only the totals are public.
-- Run once in the Supabase SQL editor, after 20261228_5_units_and_delete.sql. Safe to run twice.

do $$ begin
  if not exists (select 1 from information_schema.columns where table_schema = 'public' and table_name = 'picks' and column_name = 'custom') then
    raise exception 'Run 20261228_5_units_and_delete.sql first, then this file.';
  end if;
end $$;

alter table public.picks add column if not exists tails integer not null default 0;
alter table public.picks add column if not exists fades integer not null default 0;

create table if not exists public.pick_reactions (
  pick_id uuid not null references public.picks(id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  kind text not null check (kind in ('tail', 'fade')),
  created_at timestamptz not null default now(),
  primary key (pick_id, user_id)
);
create index if not exists idx_pick_reactions_user on public.pick_reactions (user_id);
alter table public.pick_reactions enable row level security;
revoke all on public.pick_reactions from public, anon, authenticated;
grant select on public.pick_reactions to anon, authenticated;      -- row rules below: only your own, so nothing when signed out
drop policy if exists "pick_reactions_own_read" on public.pick_reactions;
create policy "pick_reactions_own_read" on public.pick_reactions for select to authenticated using ((select auth.uid()) = user_id);

-- Totals follow the rows, including when an account is deleted.
create or replace function private.count_reactions()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  v_pick uuid := case when tg_op = 'DELETE' then old.pick_id else new.pick_id end;
begin
  update public.picks p set
    tails = (select count(*) from public.pick_reactions r where r.pick_id = v_pick and r.kind = 'tail'),
    fades = (select count(*) from public.pick_reactions r where r.pick_id = v_pick and r.kind = 'fade')
  where p.id = v_pick;
  return null;
end;
$$;
revoke all on function private.count_reactions() from public, anon, authenticated;
drop trigger if exists count_reactions on public.pick_reactions;
create trigger count_reactions after insert or update or delete on public.pick_reactions for each row execute function private.count_reactions();

-- p_kind: 'tail', 'fade', or null to take it back.
create or replace function public.react_to_pick(p_pick_id uuid, p_kind text)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_pick public.picks%rowtype;
  v_game public.games%rowtype;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  select * into v_profile from public.profiles where user_id = v_uid;
  if not found then raise exception 'PROFILE_REQUIRED: Choose a username first.'; end if;
  if v_profile.is_banned then raise exception 'ACCOUNT_BANNED: This account cannot tail or fade picks.'; end if;
  if p_kind is not null and p_kind not in ('tail', 'fade') then raise exception 'INVALID_REACTION: Choose tail or fade.'; end if;
  select * into v_pick from public.picks where id = p_pick_id for update;      -- one at a time, so the totals stay right
  if not found then raise exception 'PICK_NOT_FOUND: That pick is gone.'; end if;
  if v_pick.user_id = v_uid then raise exception 'INVALID_REACTION: You cannot tail or fade your own pick.'; end if;
  select * into v_game from public.games where game_id = v_pick.game_id;
  if v_pick.status <> 'pending' or v_game.status in ('live', 'final') or v_game.start_utc <= now() then
    raise exception 'GAME_STARTED: This game has started, so tails and fades are locked.';
  end if;
  if p_kind is null then
    delete from public.pick_reactions where pick_id = p_pick_id and user_id = v_uid;
  else
    insert into public.pick_reactions (pick_id, user_id, kind) values (p_pick_id, v_uid, p_kind)
    on conflict (pick_id, user_id) do update set kind = excluded.kind, created_at = now();
  end if;
  return (select jsonb_build_object('tails', p.tails, 'fades', p.fades, 'mine', p_kind) from public.picks p where p.id = p_pick_id);
end;
$$;
revoke all on function public.react_to_pick(uuid, text) from public, anon, authenticated;
grant execute on function public.react_to_pick(uuid, text) to authenticated;

drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(
  p_mode text default 'latest', p_limit integer default 20, p_before_created_at timestamptz default null,
  p_before_id uuid default null, p_game_id text default null, p_username text default null
)
returns table (
  id uuid, user_id uuid, username text, avatar_version bigint, game_id text, sport text, away_abbr text, home_abbr text, start_utc timestamptz, game_status text,
  market text, side text, line numeric, price integer, book text, status text, net_units numeric, away_score integer, home_score integer,
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric, note text, custom boolean, tails integer, fades integer, my_reaction text
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom, p.tails, p.fades,
    (select r.kind from public.pick_reactions r where r.pick_id = p.id and r.user_id = (select auth.uid()))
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
