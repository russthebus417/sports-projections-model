-- Lock a pick permanently when its selection's market line or odds first move.
begin;
alter table public.picks add column if not exists line_locked_at timestamptz;

-- Backfill provably moved standard picks. Earlier moves that reversed are unknown.
update public.picks p set line_locked_at=clock_timestamp()
from public.quotes q
where p.status='pending' and not p.custom and p.line_locked_at is null
  and q.game_id=p.game_id and q.market=p.market and q.side=p.side
  and (q.price is distinct from p.price or (p.market<>'moneyline' and q.line is distinct from p.line));

create or replace function private.lock_changed_picks()
returns trigger language plpgsql security definer set search_path='' as $$
begin
  update public.picks p set line_locked_at=clock_timestamp()
  where p.game_id=new.game_id and p.market=new.market and p.side=new.side
    and p.status='pending' and p.line_locked_at is null;
  return new;
end;
$$;
revoke all on function private.lock_changed_picks() from public, anon, authenticated;
drop trigger if exists lock_changed_picks on public.quotes;
create trigger lock_changed_picks after update of line, price on public.quotes
for each row
when (old.price is distinct from new.price or (new.market<>'moneyline' and old.line is distinct from new.line))
execute function private.lock_changed_picks();

-- Serialize normal postings with the current quote to prevent concurrent stale submissions.
create or replace function private.lock_pick_quote_on_insert()
returns trigger language plpgsql security definer set search_path='' as $$
declare v_quote public.quotes%rowtype;
begin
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
revoke all on function private.lock_pick_quote_on_insert() from public, anon, authenticated;
drop trigger if exists lock_pick_quote_on_insert on public.picks;
create trigger lock_pick_quote_on_insert before insert on public.picks
for each row execute function private.lock_pick_quote_on_insert();

create or replace function public.delete_pick(p_pick_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_pick public.picks%rowtype;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  -- Lock in game -> quote -> pick order, matching the market sync.
  select * into v_pick from public.picks where id = p_pick_id and user_id = v_uid;
  if not found then raise exception 'PICK_NOT_FOUND: That pick is already gone.'; end if;
  select * into v_game from public.games where game_id = v_pick.game_id for share;
  select * into v_quote from public.quotes where game_id=v_pick.game_id and market=v_pick.market and side=v_pick.side for share;
  select * into v_pick from public.picks where id=p_pick_id and user_id=v_uid for update;
  if not found then raise exception 'PICK_NOT_FOUND: That pick is already gone.'; end if;
  if v_pick.status <> 'pending' or v_game.status is distinct from 'scheduled' or v_game.start_utc <= clock_timestamp() then
    raise exception 'GAME_STARTED: This game has started, so the pick stays on your record.';
  end if;
  if v_pick.line_locked_at is not null then
    raise exception 'PICK_LOCKED: The line or odds changed after you posted. This pick is locked and stays on your record.';
  end if;
  if v_quote.game_id is null or v_quote.is_stale or v_quote.updated_at < clock_timestamp() -
     (case when v_game.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end) then
    raise exception 'QUOTE_STALE: Current odds are unavailable. Try again after the next refresh.';
  end if;
  -- A report about this person still needs a look, so point it at their profile.
  update public.reports r set target_type = 'profile', target_id = v_uid
  where r.status = 'open' and r.target_type = 'pick' and r.target_id = v_pick.id
    and not exists (select 1 from public.reports o where o.reporter_id = r.reporter_id and o.target_type = 'profile' and o.target_id = v_uid);
  insert into private.deleted_picks (pick_id, user_id, posted_at) values (v_pick.id, v_uid, v_pick.created_at) on conflict do nothing;
  delete from private.deleted_picks d where d.user_id = v_uid and d.posted_at < now() - interval '3 days';
  delete from public.picks where id = v_pick.id;
  return true;
end;
$$;
revoke all on function public.delete_pick(uuid) from public, anon, authenticated;
grant execute on function public.delete_pick(uuid) to authenticated;


drop function if exists public.get_community_feed(text, integer, timestamptz, uuid, text, text);
create function public.get_community_feed(
  p_mode text default 'latest', p_limit integer default 20, p_before_created_at timestamptz default null,
  p_before_id uuid default null, p_game_id text default null, p_username text default null
)
returns table (
  id uuid, user_id uuid, username text, avatar_version bigint, game_id text, sport text, away_abbr text, home_abbr text, start_utc timestamptz, game_status text,
  market text, side text, line numeric, price integer, book text, status text, net_units numeric, away_score integer, home_score integer,
  created_at timestamptz, graded_at timestamptz, rx_side text, rx_line numeric, units numeric, note text, custom boolean, tails integer, fades integer, my_reaction text, badge text, source_pick_id uuid, source_kind text, source_username text, line_locked_at timestamptz
)
language sql stable security invoker set search_path = '' as $$
  select p.id, p.user_id, pr.username, pr.avatar_version, p.game_id, p.sport, g.away_abbr, g.home_abbr, g.start_utc, g.status,
    p.market, p.side, p.line, p.price, p.book, p.status, p.net_units, gr.away_score, gr.home_score, p.created_at, p.graded_at, p.rx_side, p.rx_line, p.units, p.note, p.custom,
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='tail'),
    (select count(*)::integer from public.pick_attributions a where a.source_pick_id=p.id and a.kind='fade'),
    (select a.kind from public.pick_attributions a join public.picks child on child.id=a.pick_id where a.source_pick_id=p.id and child.user_id=(select auth.uid()) limit 1),
    pr.badge, a.source_pick_id, a.kind, source_pr.username, p.line_locked_at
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



notify pgrst, 'reload schema';
commit;
