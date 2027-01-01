-- Ask Russdex: per-user daily AI question cap (enforced server-side).
-- Run once in the Supabase SQL editor (or via apply_migration) after Russ approves.
-- Stores only user_id, ET day, count, and timestamp — no question text or PII.

begin;

create table if not exists private.ask_russdex_usage (
  user_id uuid not null references auth.users(id) on delete cascade,
  day_et date not null,
  used integer not null default 0 check (used >= 0),
  updated_at timestamptz not null default now(),
  primary key (user_id, day_et)
);

-- Defense in depth: private schema is not exposed to PostgREST, and RLS is still enabled.
alter table private.ask_russdex_usage enable row level security;
revoke all on table private.ask_russdex_usage from public, anon, authenticated;

-- Signed-in users can read their own remaining daily AI questions (fixed cap = 10).
create or replace function public.get_ask_russdex_quota()
returns jsonb
language plpgsql
stable
security definer
set search_path to ''
as $function$
declare
  v_uid uuid := auth.uid();
  v_limit integer := 10;
  v_day date := (now() at time zone 'America/New_York')::date;
  v_used integer := 0;
  v_reset timestamptz := ((v_day + 1)::timestamp at time zone 'America/New_York');
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select u.used into v_used
  from private.ask_russdex_usage u
  where u.user_id = v_uid and u.day_et = v_day;

  v_used := coalesce(v_used, 0);

  return jsonb_build_object(
    'used', v_used,
    'remaining', greatest(v_limit - v_used, 0),
    'daily_limit', v_limit,
    'day_et', v_day,
    'reset_at', v_reset
  );
end;
$function$;

-- Atomically consume one daily AI question for a verified user (service_role only, called by Edge Function).
create or replace function public.consume_ask_russdex_quota(
  p_user_id uuid,
  p_limit integer default 10
)
returns jsonb
language plpgsql
volatile
security definer
set search_path to ''
as $function$
declare
  v_limit integer := greatest(1, least(coalesce(p_limit, 10), 100));
  v_day date := (now() at time zone 'America/New_York')::date;
  v_reset timestamptz := ((v_day + 1)::timestamp at time zone 'America/New_York');
  v_banned boolean := false;
  v_used integer;
begin
  if p_user_id is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select coalesce(pr.is_banned, false) into v_banned
  from public.profiles pr
  where pr.user_id = p_user_id;

  if v_banned then
    return jsonb_build_object(
      'allowed', false,
      'reason', 'account_banned',
      'used', v_limit,
      'remaining', 0,
      'daily_limit', v_limit,
      'day_et', v_day,
      'reset_at', v_reset
    );
  end if;

  insert into private.ask_russdex_usage (user_id, day_et, used, updated_at)
  values (p_user_id, v_day, 1, now())
  on conflict (user_id, day_et) do update
    set used = private.ask_russdex_usage.used + 1,
        updated_at = now()
    where private.ask_russdex_usage.used < v_limit
  returning used into v_used;

  if not found then
    select u.used into v_used
    from private.ask_russdex_usage u
    where u.user_id = p_user_id and u.day_et = v_day;
    v_used := coalesce(v_used, v_limit);
    return jsonb_build_object(
      'allowed', false,
      'reason', 'cap_reached',
      'used', v_used,
      'remaining', 0,
      'daily_limit', v_limit,
      'day_et', v_day,
      'reset_at', v_reset
    );
  end if;

  return jsonb_build_object(
    'allowed', true,
    'used', v_used,
    'remaining', greatest(v_limit - v_used, 0),
    'daily_limit', v_limit,
    'day_et', v_day,
    'reset_at', v_reset
  );
end;
$function$;

-- Refund one question if upstream Gemini fails or returns 429 (service_role only).
create or replace function public.refund_ask_russdex_quota(
  p_user_id uuid,
  p_day_et date default null
)
returns boolean
language plpgsql
volatile
security definer
set search_path to ''
as $function$
declare
  v_day date := coalesce(p_day_et, (now() at time zone 'America/New_York')::date);
begin
  if p_user_id is null then
    return false;
  end if;

  update private.ask_russdex_usage
  set used = greatest(used - 1, 0),
      updated_at = now()
  where user_id = p_user_id and day_et = v_day and used > 0;

  return found;
end;
$function$;

-- Strict least-privilege permissions: revoke default PUBLIC/anon execute on all three functions.
revoke all on function public.get_ask_russdex_quota() from public, anon, authenticated;
grant execute on function public.get_ask_russdex_quota() to authenticated, service_role;

revoke all on function public.consume_ask_russdex_quota(uuid, integer) from public, anon, authenticated;
grant execute on function public.consume_ask_russdex_quota(uuid, integer) to service_role;

revoke all on function public.refund_ask_russdex_quota(uuid, date) from public, anon, authenticated;
grant execute on function public.refund_ask_russdex_quota(uuid, date) to service_role;

notify pgrst, 'reload schema';
commit;
