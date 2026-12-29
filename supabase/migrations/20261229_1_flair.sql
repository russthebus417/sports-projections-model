-- Hot streak flames: a read-only lookup of each person's current win run.
-- Additive only: no existing table, policy or function changes.
-- A run counts graded wins in a row, newest first. Pushes and voids don't break it; a loss ends it.
-- Same graded order as get_badges (graded_at, created_at, id). Banned people are left out.
begin;

create or replace function public.get_hot_streaks(p_user_ids uuid[])
returns table (user_id uuid, streak integer)
language sql stable security invoker set search_path = '' as $$
  with who as (
    select pr.user_id
    from public.profiles pr
    where pr.user_id = any ((coalesce(p_user_ids, '{}'::uuid[]))[1:100])
      and not pr.is_banned
  ),
  graded as (
    select k.user_id, k.status,
      row_number() over (partition by k.user_id order by k.graded_at desc nulls last, k.created_at desc, k.id desc) as rn
    from public.picks k
    join who on who.user_id = k.user_id
    where k.status in ('won', 'lost', 'push')
  ),
  stop as (
    select g.user_id, min(g.rn) as lost_at from graded g where g.status = 'lost' group by g.user_id
  )
  select g.user_id, count(*) filter (where g.status = 'won')::integer as streak
  from graded g
  left join stop s on s.user_id = g.user_id
  where s.lost_at is null or g.rn < s.lost_at
  group by g.user_id
  having count(*) filter (where g.status = 'won') >= 3;
$$;

revoke all on function public.get_hot_streaks(uuid[]) from public;
grant execute on function public.get_hot_streaks(uuid[]) to anon, authenticated;

notify pgrst, 'reload schema';
commit;
