-- Duel scoring by net units.
-- Each duel pick risks 1 unit at its locked price: a win pays the locked odds (-160 wins +0.625u, +150 wins +1.5u),
-- a loss is -1u, and a push or void is 0. private.grade_duel_picks() already stores that amount in net_units
-- through private.price_units(), so only settling changes here.
-- The side with the highest total net units wins the duel. If net units are level, the side with more wins wins.
-- If both are still level, the duel is a draw. The no-picks rules are unchanged.

begin;

create or replace function private.settle_duels() returns integer language plpgsql security definer set search_path = '' as $$
declare r record; v_n integer := 0; a record; b record; v_outcome text; v_open_slate boolean;
begin
  for r in select * from private.duels d where d.status = 'active' for update loop
    if exists (select 1 from private.duel_picks p where p.duel_id = r.id and p.status = 'pending') then continue; end if;
    select exists (select 1 from public.games g where private.et_day(g.start_utc) = r.slate_day and g.status = 'scheduled' and g.start_utc > now()) into v_open_slate;
    if v_open_slate and (
        (select count(*) from private.duel_picks p where p.duel_id = r.id and p.user_id = r.challenger_id) < 3
        or (select count(*) from private.duel_picks p where p.duel_id = r.id and p.user_id = r.opponent_id) < 3) then
      continue;   -- someone can still lock in picks on games that haven't started
    end if;
    select count(*) filter (where status = 'won') w, coalesce(sum(net_units), 0) u, count(*) n into a
      from private.duel_picks p where p.duel_id = r.id and p.user_id = r.challenger_id;
    select count(*) filter (where status = 'won') w, coalesce(sum(net_units), 0) u, count(*) n into b
      from private.duel_picks p where p.duel_id = r.id and p.user_id = r.opponent_id;
    if a.n = 0 and b.n = 0 then v_outcome := 'void';
    elsif a.n = 0 then v_outcome := 'opponent';
    elsif b.n = 0 then v_outcome := 'challenger';
    elsif a.u <> b.u then v_outcome := case when a.u > b.u then 'challenger' else 'opponent' end;
    elsif a.w <> b.w then v_outcome := case when a.w > b.w then 'challenger' else 'opponent' end;
    else v_outcome := 'draw';
    end if;
    update private.duels set status = 'done', outcome = v_outcome, finished_at = now(),
      winner_id = case v_outcome when 'challenger' then r.challenger_id when 'opponent' then r.opponent_id end
    where id = r.id;
    v_n := v_n + 1;
  end loop;
  return v_n;
end;
$$;

revoke all on function private.settle_duels() from public, anon, authenticated;

commit;
