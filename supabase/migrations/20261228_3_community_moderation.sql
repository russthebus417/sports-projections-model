-- Moderator report review. Adds new functions only; existing user-facing behavior is unchanged.
-- Uses existing moderation: dismiss or close reports, hide usernames, and ban users.

create function public.community_is_moderator()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
  select (select auth.uid()) is not null
    and exists (select 1 from private.moderators m where m.user_id = (select auth.uid()))
    and not exists (select 1 from public.profiles p where p.user_id = (select auth.uid()) and p.is_banned);
$$;

create function public.moderator_list_reports(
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
        'away_abbr', g.away_abbr,
        'home_abbr', g.home_abbr,
        'status', pk.status
      ) end
    ) as item
    from numbered n
    left join public.picks pk on n.target_type = 'pick' and pk.id = n.target_id
    left join public.games g on g.game_id = pk.game_id
    left join public.profiles pr on pr.user_id = case
      when n.target_type = 'pick' then pk.user_id
      when n.target_type = 'profile' then n.target_id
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

create function public.moderator_resolve_report(p_report_id uuid, p_action text)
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
  else
    if v_report.target_type = 'pick' then
      select pk.user_id into v_target from public.picks pk where pk.id = v_report.target_id;
    elsif v_report.target_type = 'profile' then
      select pr.user_id into v_target from public.profiles pr where pr.user_id = v_report.target_id;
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
            )
          )
        );
    get diagnostics v_closed = row_count;
  end if;

  return jsonb_build_object('ok', true, 'action', p_action, 'closed', v_closed);
end;
$$;

revoke all on function public.community_is_moderator() from public, anon, authenticated;
revoke all on function public.moderator_list_reports(integer, timestamptz, uuid) from public, anon, authenticated;
revoke all on function public.moderator_resolve_report(uuid, text) from public, anon, authenticated;
grant execute on function public.community_is_moderator() to authenticated;
grant execute on function public.moderator_list_reports(integer, timestamptz, uuid) to authenticated;
grant execute on function public.moderator_resolve_report(uuid, text) to authenticated;
