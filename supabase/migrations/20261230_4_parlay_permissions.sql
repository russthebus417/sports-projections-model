-- Match single-pick permissions: only signed-in users may call parlay write functions.
-- Parlay tables are read-only for clients; writes go through security definer RPCs.
revoke all on function public.post_parlay(jsonb, numeric, text) from public, anon;
revoke all on function public.toggle_parlay_like(uuid) from public, anon;
revoke all on function public.delete_parlay(uuid) from public, anon;
revoke all on function public.moderator_clear_parlay_note(uuid) from public, anon;
grant execute on function public.post_parlay(jsonb, numeric, text) to authenticated;
grant execute on function public.toggle_parlay_like(uuid) to authenticated;
grant execute on function public.delete_parlay(uuid) to authenticated;
grant execute on function public.moderator_clear_parlay_note(uuid) to authenticated;

revoke insert, update, delete, truncate, references, trigger on public.parlays, public.parlay_legs, public.parlay_likes from public, anon, authenticated;
grant select on public.parlays, public.parlay_legs, public.parlay_likes to anon, authenticated;

notify pgrst, 'reload schema';
