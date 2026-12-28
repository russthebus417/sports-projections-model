-- Game chat: short public messages on each game, with reporting and moderation.
-- Run once in the Supabase SQL editor, after 20261228_8_games.sql. Safe to run twice.

do $$ begin
  if to_regprocedure('private.clean_text(text,integer)') is null then raise exception 'Run 20261228_8_games.sql first, then this file.'; end if;
end $$;

create table if not exists private.game_messages (
  id uuid primary key default gen_random_uuid(),
  game_id text not null references public.games(game_id) on delete cascade,
  user_id uuid not null references public.profiles(user_id) on delete cascade,
  body text not null check (char_length(body) between 1 and 240),
  created_at timestamptz not null default now(),
  removed text check (removed in ('author', 'moderator', 'reports'))
);
create index if not exists idx_game_messages_game on private.game_messages (game_id, created_at desc);
create index if not exists idx_game_messages_user on private.game_messages (user_id, created_at desc);
create index if not exists idx_game_messages_age on private.game_messages (created_at);
alter table private.game_messages enable row level security;
revoke all on private.game_messages from public, anon, authenticated;

create or replace function private.chat_open(p_start timestamptz) returns boolean language sql stable set search_path = '' as $$ select p_start between now() - interval '12 hours' and now() + interval '7 days' $$;

create or replace function public.get_messages(p_game_id text)
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object('open', private.chat_open(g.start_utc), 'away', g.away_abbr, 'home', g.home_abbr, 'started', g.start_utc <= now(),
    'line', (select jsonb_build_object('pa', round(a.fair, 3), 'ph', round(h.fair, 3), 'ma', round(a.model, 3), 'mh', round(h.model, 3)) from private.market_refs a join private.market_refs h on h.game_id = a.game_id and h.market = 'moneyline' and h.side = g.home_abbr
      where a.game_id = g.game_id and a.market = 'moneyline' and a.side = g.away_abbr),
    'crowd', case when g.start_utc <= now() or exists (select 1 from private.contest_picks c where c.game_id = g.game_id and c.user_id = auth.uid()) then
      (select jsonb_build_object('a', count(*) filter (where c.side = g.away_abbr), 'h', count(*) filter (where c.side = g.home_abbr)) from private.contest_picks c where c.game_id = g.game_id) end,
    'messages', (select coalesce(jsonb_agg(z order by z->>'at', z->>'id'), '[]'::jsonb) from (
      select jsonb_build_object('id', m.id, 'user_id', m.user_id, 'username', p.username, 'avatar_version', p.avatar_version, 'badge', p.badge, 'body', m.body, 'at', m.created_at) as z
      from private.game_messages m join public.profiles p on p.user_id = m.user_id
      where m.game_id = g.game_id and m.removed is null and not p.is_banned order by m.created_at desc, m.id desc limit 80) q))
  from public.games g where g.game_id = p_game_id;
$$;

create or replace function public.post_message(p_game_id text, p_body text)
returns uuid language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_body text := private.clean_text(p_body, 240); v_id uuid;
begin
  if v_body = '' then raise exception 'INVALID_TEXT: Write something first.'; end if;
  if not exists (select 1 from public.games g where g.game_id = p_game_id and private.chat_open(g.start_utc)) then raise exception 'CHAT_CLOSED: This chat is closed.'; end if;
  perform 1 from public.profiles where user_id = v_uid for update;      -- one at a time per person, so the limits hold
  if (select count(*) from private.game_messages m where m.user_id = v_uid and m.created_at > now() - interval '1 minute') >= 6
     or (select count(*) from private.game_messages m where m.user_id = v_uid and m.created_at > now() - interval '1 day') >= 200 then
    raise exception 'SLOW_DOWN: You''re posting fast. Wait a minute and try again.';
  end if;
  if exists (select 1 from private.game_messages m where m.user_id = v_uid and m.game_id = p_game_id and m.body = v_body and m.created_at > now() - interval '5 minutes') then raise exception 'SLOW_DOWN: You just said that.'; end if;
  delete from private.game_messages m where m.created_at < now() - interval '60 days';
  insert into private.game_messages (game_id, user_id, body) values (p_game_id, v_uid, v_body) returning id into v_id;
  return v_id;
end;
$$;

-- Your own, or anyone's for a moderator. Kept out of sight rather than erased, so a report on it can still be checked.
create or replace function public.delete_message(p_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_mod boolean := private.is_moderator(private.player());
begin
  update private.game_messages m set removed = case when m.user_id = v_uid then 'author' else 'moderator' end where m.id = p_id and (m.user_id = v_uid or v_mod);
  if not found then raise exception 'FORBIDDEN: You can only delete your own messages.' using errcode = '42501'; end if;
  if v_mod then update public.reports r set status = 'reviewed' where r.status = 'open' and r.target_type = 'message' and r.target_id = p_id; end if;
  return true;
end;
$$;

-- Reports ---------------------------------------------------------------------------------------------------------------------
alter table public.reports drop constraint if exists reports_target_type_check;
alter table public.reports add constraint reports_target_type_check check (target_type in ('pick', 'profile', 'message'));

create or replace function private.hide_reported_message()      -- three different people reporting it hides it until a moderator looks
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  if new.target_type = 'message' and (select count(*) from public.reports r where r.target_type = 'message' and r.target_id = new.target_id and r.status = 'open') >= 3 then
    update private.game_messages m set removed = 'reports' where m.id = new.target_id and m.removed is null;
  end if;
  return null;
end;
$$;
drop trigger if exists hide_reported_message on public.reports;
create trigger hide_reported_message after insert on public.reports for each row execute function private.hide_reported_message();

create or replace function public.moderator_list_reports(
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
  v_limit integer := least(greatest(coalesce(p_limit, 20), 1), 50);
  v_result jsonb;
begin
  if v_mod is null
     or not exists (select 1 from private.moderators m where m.user_id = v_mod)
     or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  if (p_before_created_at is null) <> (p_before_id is null) then
    raise exception 'INVALID_CURSOR';
  end if;

  with page as (
    select r.*
    from public.reports r
    where r.status = 'open'
      and (p_before_created_at is null or (r.created_at, r.id) < (p_before_created_at, p_before_id))
    order by r.created_at desc, r.id desc
    limit v_limit + 1
  ),
  numbered as (
    select page.*, row_number() over (order by page.created_at desc, page.id desc) as rn from page
  ),
  items as (
    select n.rn, jsonb_build_object(
      'id', n.id,
      'target_type', n.target_type,
      'target_id', n.target_id,
      'reason', n.reason,
      'created_at', n.created_at,
      'target_user_id', pr.user_id,
      'username', pr.username,
      'username_hidden', coalesce(pr.username_hidden, false),
      'is_banned', coalesce(pr.is_banned, false),
      'is_protected', coalesce(pr.user_id = v_mod, false)
        or exists (select 1 from private.moderators m where m.user_id = pr.user_id),
      'open_count', (
        select count(*) from public.reports other
        where other.status = 'open' and other.target_type = n.target_type and other.target_id = n.target_id
      ),
      'pick', case when pk.id is null then null else jsonb_build_object(
        'sport', pk.sport,
        'market', pk.market,
        'side', pk.side,
        'line', pk.line,
        'price', pk.price,
        'note', pk.note,
        'away_abbr', g.away_abbr,
        'home_abbr', g.home_abbr,
        'status', pk.status
      ) end,
      'message', case when gm.id is null then null else jsonb_build_object('body', gm.body, 'removed', gm.removed, 'away_abbr', mg.away_abbr, 'home_abbr', mg.home_abbr, 'game_id', gm.game_id) end
    ) as item
    from numbered n
    left join public.picks pk on n.target_type = 'pick' and pk.id = n.target_id
    left join public.games g on g.game_id = pk.game_id
    left join private.game_messages gm on n.target_type = 'message' and gm.id = n.target_id
    left join public.games mg on mg.game_id = gm.game_id
    left join public.profiles pr on pr.user_id = case
      when n.target_type = 'pick' then pk.user_id
      when n.target_type = 'profile' then n.target_id
      when n.target_type = 'message' then gm.user_id
    end
    where n.rn <= v_limit
  )
  select jsonb_build_object(
    'reports', coalesce((select jsonb_agg(items.item order by items.rn) from items), '[]'::jsonb),
    'has_more', (select count(*) > v_limit from page),
    'total', (select count(*) from public.reports where status = 'open')
  ) into v_result;
  return v_result;
end;
$$;

create or replace function public.moderator_resolve_report(p_report_id uuid, p_action text)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_mod uuid := auth.uid();
  v_report public.reports%rowtype;
  v_target uuid;
  v_hidden boolean;
  v_closed integer := 0;
begin
  if v_mod is null
     or not exists (select 1 from private.moderators m where m.user_id = v_mod)
     or exists (select 1 from public.profiles p where p.user_id = v_mod and p.is_banned) then
    raise exception 'FORBIDDEN: Moderator access required.' using errcode = '42501';
  end if;
  if p_action is null or p_action not in ('dismiss', 'reviewed', 'hide_username', 'ban') then
    raise exception 'INVALID_ACTION';
  end if;

  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtext('russdex_moderator_resolve_report'));

  select * into v_report from public.reports r where r.id = p_report_id for update;
  if not found then
    raise exception 'REPORT_NOT_FOUND: This report is no longer available.';
  end if;
  if v_report.status <> 'open' then
    raise exception 'REPORT_CLOSED: This report has already been reviewed.';
  end if;

  if p_action in ('dismiss', 'reviewed') then
    update public.reports
      set status = case when p_action = 'dismiss' then 'dismissed' else 'reviewed' end
      where id = v_report.id;
    get diagnostics v_closed = row_count;
    if p_action = 'dismiss' and v_report.target_type = 'message' then      -- nothing wrong with it, so put it back
      update private.game_messages m set removed = null where m.id = v_report.target_id and m.removed = 'reports';
      update public.reports r set status = 'dismissed' where r.status = 'open' and r.target_type = 'message' and r.target_id = v_report.target_id;
    end if;
  else
    if v_report.target_type = 'pick' then
      select pk.user_id into v_target from public.picks pk where pk.id = v_report.target_id;
    elsif v_report.target_type = 'profile' then
      select pr.user_id into v_target from public.profiles pr where pr.user_id = v_report.target_id;
    elsif v_report.target_type = 'message' then
      select m.user_id into v_target from private.game_messages m where m.id = v_report.target_id;
    end if;
    if v_target is null then
      raise exception 'PROFILE_NOT_FOUND: The reported item no longer exists.';
    end if;

    select pr.username_hidden into v_hidden from public.profiles pr where pr.user_id = v_target for update;
    if not found then
      raise exception 'PROFILE_NOT_FOUND: The reported item no longer exists.';
    end if;
    if v_target = v_mod or exists (select 1 from private.moderators m where m.user_id = v_target) then
      raise exception 'PROTECTED_USER: Moderator accounts cannot be changed from this review page.';
    end if;

    if not (p_action = 'hide_username' and v_hidden) then
      perform public.moderate_user(v_target, p_action);
    end if;

    update public.reports r
      set status = 'reviewed'
      where r.status = 'open'
        and (
          (r.target_type = v_report.target_type and r.target_id = v_report.target_id)
          or (
            (p_action = 'ban' or r.reason = 'offensive_username')
            and (
              (r.target_type = 'profile' and r.target_id = v_target)
              or (r.target_type = 'pick' and exists (
                select 1 from public.picks pk where pk.id = r.target_id and pk.user_id = v_target
              ))
              or (p_action = 'ban' and r.target_type = 'message' and exists (
                select 1 from private.game_messages m where m.id = r.target_id and m.user_id = v_target
              ))
            )
          )
        );
    get diagnostics v_closed = row_count;
  end if;

  return jsonb_build_object('ok', true, 'action', p_action, 'closed', v_closed);
end;
$$;

do $$ declare f text; begin
  foreach f in array array['private.chat_open(timestamptz)', 'private.hide_reported_message()', 'public.get_messages(text)', 'public.post_message(text,text)', 'public.delete_message(uuid)', 'public.moderator_list_reports(integer,timestamptz,uuid)', 'public.moderator_resolve_report(uuid,text)'] loop
    execute 'revoke all on function ' || f || ' from public, anon, authenticated';
    if f like 'public.%' then execute 'grant execute on function ' || f || ' to authenticated'; end if;
  end loop;
end $$;
grant execute on function public.get_messages(text) to anon;

notify pgrst, 'reload schema';
