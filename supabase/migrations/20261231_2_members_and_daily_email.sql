-- Club members page, and who asked for the daily email.
-- Run once in the Supabase SQL editor, after 20261231_1. Safe to run twice.

-- 1. Members: only what profiles already show. No email address is read here. -----------------------------------------------
create or replace function public.get_members(p_sort text default 'new', p_search text default '', p_limit integer default 30, p_offset integer default 0)
returns table (user_id uuid, username text, avatar_version bigint, badge text, joined timestamptz, wins bigint, losses bigint, pushes bigint, net_units numeric, follower_count bigint, member_count bigint)
language sql stable security invoker set search_path = '' as $$
  with m as (
    select pr.user_id, pr.username, pr.avatar_version, pr.badge, pr.created_at,
      coalesce(t.w, 0) as w, coalesce(t.l, 0) as l, coalesce(t.p, 0) as p, coalesce(t.units, 0) as units,
      (select count(*) from public.follows f where f.followed_id = pr.user_id) as followers, count(*) over () as n
    from public.profiles pr
    left join lateral (
      select count(*) filter (where k.status = 'won') as w, count(*) filter (where k.status = 'lost') as l, count(*) filter (where k.status = 'push') as p, round(sum(k.net_units), 2) as units
      from public.picks k where k.user_id = pr.user_id and k.status in ('won', 'lost', 'push')
    ) t on true
    where not pr.is_banned and strpos(pr.username_lower, lower(left(trim(coalesce(p_search, '')), 20))) > 0
  )
  select m.user_id, m.username, m.avatar_version, m.badge, m.created_at, m.w, m.l, m.p, m.units, m.followers, m.n from m
  order by case when p_sort = 'picks' then m.w + m.l + m.p end desc nulls last, case when p_sort = 'followers' then m.followers end desc nulls last,
    case when p_sort = 'name' then lower(m.username) end asc nulls last, m.created_at desc, m.user_id
  limit greatest(1, least(coalesce(p_limit, 30), 50)) offset greatest(0, coalesce(p_offset, 0));
$$;
revoke all on function public.get_members(text, text, integer, integer) from public;
grant execute on function public.get_members(text, text, integer, integer) to anon, authenticated;

-- 2. Daily email: off until someone turns it on. Kept in the private schema, so the site can't list who gets it. --------------
create table if not exists private.email_subscriptions (
  user_id uuid primary key references auth.users(id) on delete cascade,
  daily boolean not null default false,
  token uuid not null default gen_random_uuid() unique,      -- for the one-tap unsubscribe link in each email
  agreed_at timestamptz,
  changed_at timestamptz not null default now()
);
alter table private.email_subscriptions enable row level security;
revoke all on private.email_subscriptions from public, anon, authenticated;

create or replace function public.get_daily_email()
returns boolean language sql stable security definer set search_path = '' as $$
  select coalesce((select s.daily from private.email_subscriptions s where s.user_id = auth.uid()), false);
$$;
revoke all on function public.get_daily_email() from public, anon, authenticated;
grant execute on function public.get_daily_email() to authenticated;

create or replace function public.set_daily_email(p_on boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
  v_uid uuid := auth.uid();
  v_on boolean := coalesce(p_on, false);
begin
  if v_uid is null then raise exception 'AUTH_REQUIRED'; end if;
  if v_on and exists (select 1 from public.profiles p where p.user_id = v_uid and p.is_banned) then raise exception 'ACCOUNT_BANNED: This account cannot sign up for emails.'; end if;
  insert into private.email_subscriptions as s (user_id, daily, agreed_at) values (v_uid, v_on, case when v_on then now() end)
  on conflict (user_id) do update set daily = excluded.daily, changed_at = now(),
    agreed_at = case when excluded.daily and not s.daily then now() else s.agreed_at end,
    token = case when excluded.daily and not s.daily then gen_random_uuid() else s.token end;      -- an old email can't undo a new sign-up
  return v_on;
end;
$$;
revoke all on function public.set_daily_email(boolean) from public, anon, authenticated;
grant execute on function public.set_daily_email(boolean) to authenticated;

-- The link in an email works without signing in. It can only turn emails off, and says nothing about whose they were.
create or replace function public.stop_daily_email(p_token uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
  update private.email_subscriptions set daily = false, changed_at = now() where token = p_token and daily;
  return true;
end;
$$;
revoke all on function public.stop_daily_email(uuid) from public;
grant execute on function public.stop_daily_email(uuid) to anon, authenticated;
