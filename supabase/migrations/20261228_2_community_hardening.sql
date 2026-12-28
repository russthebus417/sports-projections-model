-- Follow-up to 20261228_community_picks.sql. Run once in the Supabase SQL editor. Safe to run twice.

-- 1. A ban must survive deleting the account and signing up again with the same Google account.
--    Only a one-way fingerprint of the email is kept, and only for banned accounts.
create table if not exists private.banned_fingerprints (
  fingerprint text primary key,
  banned_at timestamptz not null default now()
);
alter table private.banned_fingerprints enable row level security;
revoke all on private.banned_fingerprints from public, anon, authenticated;

create or replace function private.account_fingerprint(p_uid uuid)
returns text language sql stable security definer set search_path = '' as $$
  select encode(sha256(convert_to(lower(u.email), 'UTF8')), 'hex') from auth.users u where u.id = p_uid and u.email is not null;
$$;
revoke all on function private.account_fingerprint(uuid) from public, anon, authenticated;

create or replace function private.track_bans()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
  v_print text := private.account_fingerprint(new.user_id);
begin
  if v_print is null then return new; end if;
  if tg_op = 'INSERT' then
    if exists (select 1 from private.banned_fingerprints b where b.fingerprint = v_print) then
      raise exception 'ACCOUNT_BANNED: This account cannot join the community.';
    end if;
  elsif new.is_banned and not old.is_banned then
    insert into private.banned_fingerprints (fingerprint) values (v_print) on conflict do nothing;
  elsif old.is_banned and not new.is_banned then
    delete from private.banned_fingerprints b where b.fingerprint = v_print;
  end if;
  return new;
end;
$$;
revoke all on function private.track_bans() from public, anon, authenticated;
drop trigger if exists track_bans on public.profiles;
create trigger track_bans before insert or update of is_banned on public.profiles
  for each row execute function private.track_bans();

insert into private.banned_fingerprints (fingerprint)
select private.account_fingerprint(p.user_id) from public.profiles p
where p.is_banned and private.account_fingerprint(p.user_id) is not null
on conflict do nothing;

-- 2. UFC results are stored as 1-0 for the winner, so a rounds total would always grade as "under".
--    Never offer that market. Fight winners are unaffected.
create or replace function private.skip_ufc_totals()
returns trigger language plpgsql set search_path = '' as $$
begin
  if new.market = 'total' and new.game_id like 'ufc:%' then return null; end if;
  return new;
end;
$$;
revoke all on function private.skip_ufc_totals() from public, anon, authenticated;
drop trigger if exists skip_ufc_totals on public.quotes;
create trigger skip_ufc_totals before insert or update on public.quotes
  for each row execute function private.skip_ufc_totals();
delete from public.quotes where market = 'total' and game_id like 'ufc:%';

-- 3. Close to game time, 90-minute-old odds let someone lock a price from before the injury news.
--    Within 3 hours of the start a price must be under 45 minutes old.
create or replace function private.require_fresh_price()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if exists (
    select 1 from public.games g join public.quotes q on q.game_id = g.game_id
    where g.game_id = new.game_id and q.market = new.market and q.side = new.side
      and g.start_utc < now() + interval '3 hours' and q.updated_at < now() - interval '45 minutes'
  ) then
    raise exception 'QUOTE_STALE: These odds are too old this close to the start. Try again after the next refresh.';
  end if;
  return new;
end;
$$;
revoke all on function private.require_fresh_price() from public, anon, authenticated;
drop trigger if exists require_fresh_price on public.picks;
create trigger require_fresh_price before insert on public.picks
  for each row execute function private.require_fresh_price();
