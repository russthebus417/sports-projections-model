-- Keep corrected final scores from leaving pushes, wins or voids on the Bad Beat list.
-- Requires 20261229_2_competition.sql. Replaces functions only; applying this migration changes no data.

begin;

create or replace function private.collect_bad_beats() returns integer language plpgsql security definer set search_path = '' as $$
declare v_n integer;
begin
  insert into private.bad_beats (pick_id, week_start, margin, label)
  select p.id, private.cw_week(private.et_day(g.start_utc)), x.margin,
    case
      when p.market = 'moneyline' then 'Lost by ' || trim_scale(x.margin) || case when x.margin = 1 then ' point' else ' points' end
      else 'Missed by ' || case when x.margin = 0.5 then 'half a point' else trim_scale(x.margin) || ' point' end
    end
  from public.picks p
  join public.games g on g.game_id = p.game_id
  join public.game_results gr on gr.game_id = p.game_id and not gr.is_void
  join public.profiles pr on pr.user_id = p.user_id and not pr.is_banned
  cross join lateral (select private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) as margin) x
  where p.status = 'lost' and x.margin is not null
    and private.grade_side(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) = 'lost'
    and private.cw_week(private.et_day(g.start_utc)) >= private.cw_week(private.et_day(now())) - 7
  on conflict (pick_id) do nothing;
  get diagnostics v_n = row_count;
  -- A pick that was deleted, or whose owner was banned, drops out with its votes.
  delete from private.bad_beats b where not exists (
    select 1 from public.picks p join public.profiles pr on pr.user_id = p.user_id where p.id = b.pick_id and not pr.is_banned);
  return v_n;
end;
$$;

create or replace function private.award_bad_beat(p_week date) returns boolean language plpgsql security definer set search_path = '' as $$
declare v_week date := private.cw_week(p_week); v_pick uuid; v_votes integer;
begin
  if v_week + 7 > private.et_day(now()) then return false; end if;
  if exists (select 1 from private.bad_beat_crowns c where c.week_start = v_week) then return false; end if;
  select b.pick_id, (select count(*) from private.bad_beat_votes v where v.pick_id = b.pick_id)::integer into v_pick, v_votes
  from private.bad_beats b
  where b.week_start = v_week
    and exists (
    select 1 from public.picks p
    join public.games g on g.game_id = p.game_id
    join public.game_results gr on gr.game_id = p.game_id
    where p.id = b.pick_id
      and p.status = 'lost' and not gr.is_void
        and private.grade_side(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) = 'lost'
        and private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) is not null
  )
  order by 2 desc, b.margin asc, b.found_at asc
  limit 1;
  if v_pick is null then return false; end if;
  insert into private.bad_beat_crowns (week_start, pick_id, votes) values (v_week, v_pick, v_votes) on conflict do nothing;
  return true;
end;
$$;

create or replace function public.get_bad_beats(p_back integer default 0)
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare v_week date := private.cw_week(private.et_day(now())) - 7 * greatest(0, least(coalesce(p_back, 0), 8)); v_uid uuid := auth.uid();
begin
  return jsonb_build_object('week', v_week, 'current', v_week = private.cw_week(private.et_day(now())),
    'beats', (select coalesce(jsonb_agg(x order by x.votes desc, x.margin asc), '[]'::jsonb) from (
      select b.pick_id, cur.margin,
        case when cur.margin = b.margin then b.label
          when p.market = 'moneyline' then 'Lost by ' || trim_scale(cur.margin) || case when cur.margin = 1 then ' point' else ' points' end
          else 'Missed by ' || case when cur.margin = 0.5 then 'half a point' else trim_scale(cur.margin) || ' point' end
        end as label, pr.username, pr.avatar_version, p.user_id, p.sport, p.market, p.side, p.line, p.price,
        g.away_abbr, g.home_abbr, gr.away_score, gr.home_score,
        (select count(*) from private.bad_beat_votes v where v.pick_id = b.pick_id)::integer as votes,
        exists (select 1 from private.bad_beat_votes v where v.pick_id = b.pick_id and v.user_id = v_uid) as voted,
        exists (select 1 from private.bad_beat_crowns c where c.pick_id = b.pick_id) as crowned
      from private.bad_beats b
      join public.picks p on p.id = b.pick_id
      join public.profiles pr on pr.user_id = p.user_id and not pr.is_banned
      join public.games g on g.game_id = p.game_id
      left join public.game_results gr on gr.game_id = p.game_id
      cross join lateral (select private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) as margin) cur
      where b.week_start = v_week
      and p.status = 'lost' and not gr.is_void
        and private.grade_side(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) = 'lost'
        and private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) is not null
      order by votes desc, cur.margin asc limit 10) x));
end;
$$;

create or replace function public.vote_bad_beat(p_pick uuid)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare v_uid uuid := private.player(); v_week date;
begin
  select b.week_start into v_week from private.bad_beats b where b.pick_id = p_pick
    and exists (
    select 1 from public.picks p
    join public.games g on g.game_id = p.game_id
    join public.game_results gr on gr.game_id = p.game_id
    where p.id = b.pick_id
      and p.status = 'lost' and not gr.is_void
        and private.grade_side(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) = 'lost'
        and private.bad_beat_margin(p.sport, p.market, p.side, p.line, g.away_abbr, g.home_abbr, gr.away_score, gr.home_score) is not null
  );
  if v_week is null then raise exception 'BEAT_NOT_FOUND: That pick is not on the bad beat list.'; end if;
  if v_week <> private.cw_week(private.et_day(now())) then raise exception 'BEAT_CLOSED: Voting for that week has ended.'; end if;
  insert into private.bad_beat_votes (pick_id, user_id) values (p_pick, v_uid) on conflict do nothing;
  return jsonb_build_object('pick_id', p_pick, 'votes', (select count(*) from private.bad_beat_votes v where v.pick_id = p_pick));
end;
$$;

commit;
