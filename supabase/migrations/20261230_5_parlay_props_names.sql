-- Parlay v2: player prop legs (server-side quotes + automatic grading) and generated parlay names.
-- Additive and backward-compatible with the live frontend.

-- 1) Optional generated name on parlays
alter table public.parlays add column if not exists name text;

-- 2) Prop leg support on parlay_legs
alter table public.parlay_legs drop constraint if exists parlay_legs_market_check;
alter table public.parlay_legs add constraint parlay_legs_market_check
  check (market in ('moneyline', 'spread', 'total', 'prop'));

alter table public.parlay_legs add column if not exists player_name text;
alter table public.parlay_legs add column if not exists player_team text;
alter table public.parlay_legs add column if not exists stat_key text;

alter table public.parlay_legs drop constraint if exists parlay_legs_prop_fields_check;
alter table public.parlay_legs add constraint parlay_legs_prop_fields_check
  check (
    market <> 'prop'
    or (
      nullif(trim(coalesce(player_name, '')), '') is not null
      and nullif(trim(coalesce(stat_key, '')), '') is not null
      and line is not null
      and side in ('over', 'under')
    )
  );

-- Allow user-built same-game parlays while retaining one selection per market.
do $$
declare c record;
begin
  for c in
    select conname from pg_constraint
    where conrelid = 'public.parlay_legs'::regclass and contype = 'u'
      and (select array_agg(a.attname::text order by a.attname::text)
           from pg_attribute a where a.attrelid = conrelid and a.attnum = any(conkey))
          = array['game_id','parlay_id']::text[]
  loop
    execute format('alter table public.parlay_legs drop constraint %I', c.conname);
  end loop;
end $$;

create unique index if not exists parlay_legs_unique_selection
  on public.parlay_legs (
    parlay_id, game_id, market,
    (case when market = 'prop' then lower(trim(player_name)) else '' end),
    (case when market = 'prop' then lower(trim(stat_key)) else '' end)
  );

-- 3) Server-side per-book player prop quotes (populated from published props.json)
create table if not exists private.prop_quotes (
  game_id text not null references public.games(game_id) on delete cascade,
  player_name text not null,
  player_team text,
  stat_key text not null,
  side text not null check (side in ('over', 'under')),
  book_key text not null,
  book text not null,
  line numeric not null,
  price integer not null check (price <= -100 or price >= 100),
  is_stale boolean not null default false,
  captured_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (game_id, player_name, stat_key, side, book_key)
);
alter table private.prop_quotes enable row level security;
revoke all on private.prop_quotes from public, anon, authenticated;

-- 4) Published player prop results (populated from published prop_results.json)
create table if not exists private.prop_results (
  game_id text not null references public.games(game_id) on delete cascade,
  player_name text not null,
  is_dnp boolean not null default false,
  stats jsonb not null default '{}'::jsonb,
  updated_at timestamptz not null default now(),
  primary key (game_id, player_name)
);
alter table private.prop_results enable row level security;
revoke all on private.prop_results from public, anon, authenticated;

-- 5) Store per-book prop quotes from published props.json
create or replace function private.store_prop_quotes(v_props jsonb)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_now timestamptz := now();
  v_published timestamptz;
  v_count integer := 0;
begin
  if v_props is null or jsonb_typeof(v_props->'games') <> 'object' then
    return 0;
  end if;
  v_published := private.safe_timestamp(v_props->>'generated_at');

  with src as (
    select
      g.key as game_id,
      pl.key as player_name,
      nullif(trim(pl.value->>'team'), '') as player_team,
      lower(trim(st.key)) as stat_key,
      s.side_key as side,
      bk->>'book' as book,
      case when (bk->>'line') ~ '^-?[0-9]{1,9}(\.[0-9]+)?$' then (bk->>'line')::numeric else null end as line,
      private.whole_number(bk->>s.side_key) as price,
      (
        v_published is null
        or v_published > v_now + interval '5 minutes'
        or v_published < v_now - interval '90 minutes'
      ) as is_stale,
      coalesce(v_published, 'epoch'::timestamptz) as quote_time
    from jsonb_each(v_props->'games') g
    join public.games pg on pg.game_id = g.key
    cross join lateral jsonb_each(case when jsonb_typeof(g.value) = 'object' then g.value else '{}'::jsonb end) pl
    cross join lateral jsonb_each(case when jsonb_typeof(pl.value->'stats') = 'object' then pl.value->'stats' else '{}'::jsonb end) st
    cross join lateral jsonb_array_elements(private.json_array(st.value->'books')) bk
    cross join (values ('over'), ('under')) as s(side_key)
    where nullif(trim(bk->>'book'), '') is not null
  ),
  clean as (
    select distinct on (game_id, player_name, stat_key, side, private.book_key(book))
      game_id, player_name, player_team, stat_key, side,
      private.book_key(book) as book_key, book, line, price, is_stale, quote_time
    from src
    where line is not null
      and price is not null and (price <= -100 or price >= 100)
      and nullif(trim(player_name), '') is not null
      and nullif(trim(stat_key), '') is not null
    order by game_id, player_name, stat_key, side, private.book_key(book), is_stale asc, quote_time desc
  )
  insert into private.prop_quotes (
    game_id, player_name, player_team, stat_key, side, book_key, book, line, price, is_stale, captured_at, updated_at
  )
  select game_id, player_name, player_team, stat_key, side, book_key, book, line, price, is_stale, quote_time, quote_time
  from clean
  on conflict (game_id, player_name, stat_key, side, book_key) do update
    set player_team = coalesce(excluded.player_team, private.prop_quotes.player_team),
        book = excluded.book,
        line = excluded.line,
        price = excluded.price,
        is_stale = excluded.is_stale,
        captured_at = excluded.captured_at,
        updated_at = excluded.updated_at;
  get diagnostics v_count = row_count;

  -- Mark prop quotes stale if they dropped off the published props file.
  update private.prop_quotes pq
  set is_stale = true
  where not pq.is_stale
    and not exists (
      select 1
      from jsonb_each(v_props->'games') g
      cross join lateral jsonb_each(case when jsonb_typeof(g.value) = 'object' then g.value else '{}'::jsonb end) pl
      cross join lateral jsonb_each(case when jsonb_typeof(pl.value->'stats') = 'object' then pl.value->'stats' else '{}'::jsonb end) st
      cross join lateral jsonb_array_elements(private.json_array(st.value->'books')) bk
      where g.key = pq.game_id
        and pl.key = pq.player_name
        and lower(trim(st.key)) = pq.stat_key
        and private.book_key(bk->>'book') = pq.book_key
    );

  return v_count;
end;
$$;
revoke all on function private.store_prop_quotes(jsonb) from public, anon, authenticated;

-- 6) Store player prop final stats from published prop_results.json
create or replace function private.store_prop_results(v_pr jsonb)
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_count integer := 0;
begin
  if v_pr is null or jsonb_typeof(v_pr->'games') <> 'object' then
    return 0;
  end if;

  with src as (
    select
      g.key as game_id,
      f.key as player_name,
      (jsonb_typeof(f.value) = 'string' and lower(f.value #>> '{}') = 'dnp') as is_dnp,
      case when jsonb_typeof(f.value) = 'object' then f.value else '{}'::jsonb end as stats
    from jsonb_each(v_pr->'games') g
    join public.games pg on pg.game_id = g.key
    cross join lateral jsonb_each(case when jsonb_typeof(g.value->'final') = 'object' then g.value->'final' else '{}'::jsonb end) f
    where nullif(trim(f.key), '') is not null
  )
  insert into private.prop_results (game_id, player_name, is_dnp, stats, updated_at)
  select game_id, player_name, is_dnp, stats, now()
  from src
  on conflict (game_id, player_name) do update
    set is_dnp = excluded.is_dnp,
        stats = excluded.stats,
        updated_at = now();
  get diagnostics v_count = row_count;
  return v_count;
end;
$$;
revoke all on function private.store_prop_results(jsonb) from public, anon, authenticated;

-- 7) Lock pending parlays when a prop leg's own book quote moves
create or replace function private.lock_changed_prop_quotes()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update public.parlays pa set line_locked_at = clock_timestamp()
  where pa.status = 'pending' and pa.line_locked_at is null
    and exists (
      select 1 from public.parlay_legs l
      where l.parlay_id = pa.id
        and l.market = 'prop'
        and l.game_id = new.game_id
        and l.player_name = new.player_name
        and l.stat_key = new.stat_key
        and l.side = new.side
        and private.book_key(l.book) = new.book_key
    );
  return new;
end;
$$;
revoke all on function private.lock_changed_prop_quotes() from public, anon, authenticated;
drop trigger if exists lock_changed_prop_quotes on private.prop_quotes;
create trigger lock_changed_prop_quotes after update of line, price on private.prop_quotes
for each row
when (old.price is distinct from new.price or old.line is distinct from new.line)
execute function private.lock_changed_prop_quotes();

-- 8) Extend live sync_russdex_from_github() additively (preserving store_market_refs, store_book_quotes, update_contests)
CREATE OR REPLACE FUNCTION private.sync_russdex_from_github()
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO ''
AS $function$
declare
  v_url text := 'https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/dashboard.json';
  v_status integer;
  v_content text;
  v_dash jsonb;
  v_applied jsonb;
  v_games integer := 0;
  v_quotes integer := 0;
  v_results integer := 0;
  v_graded integer := 0;
  v_run_id bigint;
  v_now timestamptz := now();
  v_p_status integer;
  v_p_content text;
begin
  if not pg_try_advisory_xact_lock(20261228, 26) then
    return jsonb_build_object('ok', false, 'status', 'already_running');
  end if;

  insert into private.sync_runs (started_at, status) values (v_now, 'running') returning id into v_run_id;

  select status, content into v_status, v_content
  from extensions.http_get(v_url);

  if v_status is distinct from 200 or v_content is null then
    update public.quotes set is_stale = true
    where not is_stale and updated_at < v_now - interval '90 minutes';
    update private.sync_runs set finished_at = now(), status = 'error', error = 'HTTP ' || coalesce(v_status::text, 'null') where id = v_run_id;
    return jsonb_build_object('ok', false, 'status', v_status);
  end if;

  v_dash := v_content::jsonb;
  v_applied := private.apply_russdex_dashboard(v_dash);
  begin
    perform private.store_book_quotes(v_dash);
  exception when others then
    raise warning 'store_book_quotes failed: %', sqlerrm;
  end;
  begin
    select status, content into v_p_status, v_p_content
    from extensions.http_get('https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/props.json');
    if v_p_status = 200 and v_p_content is not null then
      perform private.store_prop_quotes(v_p_content::jsonb);
    end if;
  exception when others then
    raise warning 'store_prop_quotes failed: %', sqlerrm;
  end;
  begin
    -- The results file is large; download it only when a started game has a pending prop leg.
    if exists (
      select 1
      from public.parlay_legs pl
      join public.parlays pp on pp.id = pl.parlay_id
      join public.games pg on pg.game_id = pl.game_id
      where pl.market = 'prop' and pl.status = 'pending'
        and pp.status = 'pending' and pg.start_utc <= now()
    ) then
      select status, content into v_p_status, v_p_content
      from extensions.http_get('https://raw.githubusercontent.com/russthebus417/sports-projections-model/model-data/prop_results.json');
      if v_p_status = 200 and v_p_content is not null then
        perform private.store_prop_results(v_p_content::jsonb);
      end if;
    end if;
  exception when others then
    raise warning 'store_prop_results failed: %', sqlerrm;
  end;
  begin      -- extras for profiles: trouble here must never stop odds and grading
    perform private.store_market_refs(v_dash);
  exception when others then
    raise warning 'Russdex market snapshot failed: %', sqlerrm;
  end;
  v_games := (v_applied->>'games_upserted')::integer;
  v_quotes := (v_applied->>'quotes_upserted')::integer;
  v_results := (v_applied->>'results_upserted')::integer;

  -- Grade stored results first, then look for results of any remaining pending picks.
  v_graded := private.grade_pending_picks();
  v_results := v_results + private.sync_missing_russdex_results();
  v_graded := v_graded + private.grade_pending_picks();

  begin      -- the free games: trouble here must never stop odds and grading
    perform private.update_contests();
  exception when others then
    raise warning 'Russdex games update failed: %', sqlerrm;
  end;

  -- Prune old sync logs
  delete from private.sync_runs
  where id not in (select id from private.sync_runs order by id desc limit 200);

  update private.sync_runs
    set finished_at = now(),
        status = 'ok',
        games_upserted = v_games,
        quotes_upserted = v_quotes,
        results_upserted = v_results,
        picks_graded = v_graded
  where id = v_run_id;

  return jsonb_build_object(
    'ok', true,
    'games_upserted', v_games,
    'quotes_upserted', v_quotes,
    'results_upserted', v_results,
    'picks_graded', v_graded
  );
exception when others then
  update private.sync_runs set finished_at = now(), status = 'error', error = sqlerrm where id = v_run_id;
  raise;
end;
$function$;
revoke all on function private.sync_russdex_from_github() from public, anon, authenticated;

-- 10) Free correlation-adjusted estimates for same-game parlays.
-- Odds are calculated only from server-stored legs. The coefficients used at
-- posting are saved with the parlay so settlement uses the same assumptions.
alter table public.parlays add column if not exists sgp_pricing jsonb;

create or replace function private.sgp_defaults()
returns jsonb language sql immutable set search_path = ''
as $$ select '{"version":1,"hold":0.03,"correlations":{"nba_same_pts_reb":0.186,"nba_same_pts_ast":0.111,"nba_same_pts_fg3m":0.62,"nba_same_reb_ast":0.141,"nba_same_reb_fg3m":0.067,"nba_same_ast_fg3m":0.061,"same_other":0.299,"nba_teammates":0.007,"nba_assist_score":0.066,"nba_opponents":0.008,"nfl_qb_receiver":0.215,"nfl_teammates":0.009,"nfl_opponents":0.023,"nhl_same_player":0.239,"nhl_teammates":0.035,"nhl_opponents":0.0,"other_teammates":0.05,"other_opponents":0.03,"prop_total":0.152,"prop_total_secondary":0.09,"prop_team":0.172,"prop_opponent_team":-0.139,"result_total":0.03}}'::jsonb $$;

create or replace function private.sgp_inverse_normal(p_input double precision)
returns double precision language plpgsql immutable set search_path = ''
as $$
declare
 p double precision := greatest(0.000000001, least(0.999999999, p_input));
 q double precision; z double precision; c double precision; r double precision;
begin
 if p < 0.02425 or p > 1 - 0.02425 then
   q := sqrt(-2 * ln(case when p < 0.5 then p else 1-p end));
   z := (((((-0.007784894002430293 * q - 0.3223964580411365) * q - 2.400758277161838) * q - 2.549732539343734) * q + 4.374664141464968) * q + 2.938163982698783) /
        ((((0.007784695709041462 * q + 0.3224671290700398) * q + 2.445134137142996) * q + 3.754408661907416) * q + 1);
   return case when p < 0.5 then z else -z end;
 end if;
 c := p - 0.5; r := c*c;
 return (((((-39.69683028665376 * r + 220.9460984245205) * r - 275.9285104469687) * r + 138.3577518672690) * r - 30.66479806614716) * r + 2.506628277459239) * c /
        (((((-54.47609879822406 * r + 161.5858368580409) * r - 155.6989798598866) * r + 66.80131188771972) * r - 13.28068155288572) * r + 1);
end $$;

create or replace function private.sgp_team_key(v text)
returns text language sql immutable set search_path = ''
as $$
  select coalesce(('{"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH","PHO":"PHX","BRK":"BKN","LAR":"LA","LAK":"LA","NJD":"NJ","SJS":"SJ","TBL":"TB","MON":"MTL","VEG":"VGK","CLB":"CBJ","JAC":"JAX","CWS":"CHW","OAK":"ATH","AZ":"ARI","KCR":"KC","SDP":"SD","SFG":"SF","TBR":"TB"}'::jsonb)->>upper(trim(v)), upper(trim(coalesce(v,''))))
$$;
revoke all on function private.sgp_team_key(text) from public, anon, authenticated;

create or replace function private.sgp_correlation(a_in jsonb, b_in jsonb, p_table jsonb)
returns double precision language plpgsql immutable set search_path = ''
as $$
declare
 a jsonb := a_in; b jsonb := b_in;
 sp text; k text := ''; sa text; sb text; ta text; tb text;
 same_team boolean; sign_value integer := 1;
begin
 if a->>'game_id' is distinct from b->>'game_id' then return 0; end if;
 if coalesce(a->>'market','') <> 'prop' and b->>'market' = 'prop' then a := b_in; b := a_in; end if;
 sp := lower(coalesce(nullif(a->>'sport',''),nullif(b->>'sport',''),split_part(a->>'game_id',':',1)));
 if a->>'market' = 'prop' and b->>'market' = 'prop' then
   sa := lower(coalesce(a->>'stat_key','')); sb := lower(coalesce(b->>'stat_key',''));
   ta := private.sgp_team_key(a->>'player_team'); tb := private.sgp_team_key(b->>'player_team');
   if lower(trim(coalesce(a->>'player_name',''))) = lower(trim(coalesce(b->>'player_name',''))) then
     if sp = 'nba' and p_table ? ('nba_same_' || sa || '_' || sb) then k := 'nba_same_' || sa || '_' || sb;
     elsif sp = 'nba' and p_table ? ('nba_same_' || sb || '_' || sa) then k := 'nba_same_' || sb || '_' || sa;
     elsif sp = 'nhl' then k := 'nhl_same_player';
     else k := 'same_other';
     end if;
   elsif ta = '' or tb = '' then return 0;
   else
     same_team := ta = tb;
     if sp = 'nba' then
       if same_team and ((sa='ast' and sb in ('pts','fg3m','pra')) or (sb='ast' and sa in ('pts','fg3m','pra'))) then k := 'nba_assist_score';
       elsif same_team then k := 'nba_teammates'; else k := 'nba_opponents'; end if;
     elsif sp = 'nfl' then
       if same_team and ((left(sa,5)='pass_' and sb in ('rec','rec_yds')) or (left(sb,5)='pass_' and sa in ('rec','rec_yds'))) then k := 'nfl_qb_receiver';
       elsif same_team then k := 'nfl_teammates'; else k := 'nfl_opponents'; end if;
     elsif sp = 'nhl' then
       if same_team then k := 'nhl_teammates'; else k := 'nhl_opponents'; end if;
     else
       if same_team then k := 'other_teammates'; else k := 'other_opponents'; end if;
     end if;
   end if;
 elsif a->>'market' = 'prop' then
   sa := lower(coalesce(a->>'stat_key','')); ta := private.sgp_team_key(a->>'player_team');
   if b->>'market' = 'total' then
     if sa in ('reb','ast','hast','blk','blocks','stl') then k := 'prop_total_secondary'; else k := 'prop_total'; end if;
   elsif b->>'side' = 'DRAW' or ta = '' then return 0;
   elsif ta = private.sgp_team_key(b->>'side') then k := 'prop_team';
   else k := 'prop_opponent_team';
   end if;
 else
   if (a->>'market' = 'total') <> (b->>'market' = 'total') then k := 'result_total';
   else return 0;
   end if;
 end if;
 if (a->>'market' in ('prop','total') and lower(a->>'side')='under') then sign_value := -sign_value; end if;
 if (b->>'market' in ('prop','total') and lower(b->>'side')='under') then sign_value := -sign_value; end if;
 return greatest(-0.95,least(0.95,coalesce((p_table->>k)::double precision,0)*sign_value));
end $$;

create or replace function private.sgp_price(p_legs jsonb, p_config jsonb)
returns numeric language plpgsql immutable set search_path = ''
as $$
declare
 g record; n integer; i integer; j integer;
 a jsonb; b jsonb; legs jsonb;
 plain numeric := 1; factor double precision := 1; logs double precision;
 rho double precision; p double precision; q double precision;
 x double precision; y double precision; step double precision; t double precision;
 density double precision; total double precision; joint double precision; ratio double precision;
 z integer; shared boolean := false;
begin
 if p_legs is null or jsonb_array_length(p_legs)=0 then return null; end if;
 for a in select value from jsonb_array_elements(p_legs) loop
   plain := plain * (a->>'decimal_odds')::numeric;
 end loop;
 for g in
   select value->>'game_id' as gid, jsonb_agg(value order by ord) as items, count(*)::integer as cnt
   from jsonb_array_elements(p_legs) with ordinality as e(value,ord)
   group by value->>'game_id'
 loop
   n := g.cnt; legs := g.items; logs := 0;
   if n > 1 then
     shared := true;
     for i in 0..n-2 loop
       for j in i+1..n-1 loop
         a := legs->i; b := legs->j;
         rho := private.sgp_correlation(a,b,p_config->'correlations');
         if rho <> 0 then
           p := greatest(0.000001,least(0.999999,1.0 / (a->>'decimal_odds')::double precision));
           q := greatest(0.000001,least(0.999999,1.0 / (b->>'decimal_odds')::double precision));
           x := private.sgp_inverse_normal(p); y := private.sgp_inverse_normal(q);
           step := rho/16; total := 0;
           for z in 0..16 loop
             t := z*step;
             density := exp(-(x*x-2*t*x*y+y*y)/(2*(1-t*t))) / (2*pi()*sqrt(1-t*t));
             total := total + density * case when z=0 or z=16 then 1 when z%2=1 then 4 else 2 end;
           end loop;
           joint := p*q + total*step/3;
           joint := greatest(greatest(0,p+q-1),least(least(p,q),joint));
           ratio := greatest(0.000001,joint/(p*q));
           logs := logs + ln(greatest(1,ratio));
         end if;
       end loop;
     end loop;
     factor := factor * exp(logs*2/n);
   end if;
 end loop;
 if not shared then return round(plain,6); end if;
 return round(greatest(1.000001,least(plain,plain/factor::numeric*(1-(p_config->>'hold')::numeric))),6);
end $$;

revoke all on function private.sgp_defaults() from public, anon, authenticated;
revoke all on function private.sgp_inverse_normal(double precision) from public, anon, authenticated;
revoke all on function private.sgp_correlation(jsonb,jsonb,jsonb) from public, anon, authenticated;
revoke all on function private.sgp_price(jsonb,jsonb) from public, anon, authenticated;

-- 9) Extend post_parlay to support prop legs and optional p_name (backward-compatible with 3-arg calls)
drop function if exists public.post_parlay(jsonb, numeric, text);
create or replace function public.post_parlay(
  p_legs jsonb,
  p_units numeric default 1,
  p_note text default '',
  p_name text default null
)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_profile public.profiles%rowtype;
  v_note text := trim(coalesce(p_note, ''));
  v_name text := nullif(trim(coalesce(p_name, '')), '');
  v_units numeric := coalesce(p_units, 1);
  v_today_start timestamptz := date_trunc('day', now() at time zone 'America/New_York') at time zone 'America/New_York';
  v_today_count integer := 0;
  v_leg_count integer := 0;
  v_leg jsonb;
  v_idx smallint := 0;
  v_game_id text;
  v_market text;
  v_side text;
  v_player text;
  v_stat text;
  v_player_team text;
  v_disp_price integer;
  v_disp_line numeric;
  v_disp_book text;
  v_game public.games%rowtype;
  v_quote public.quotes%rowtype;
  v_bq private.book_quotes%rowtype;
  v_pq private.prop_quotes%rowtype;
  v_price integer;
  v_line numeric;
  v_book text;
  v_stale boolean;
  v_updated timestamptz;
  v_dec numeric;
  v_combined_dec numeric := 1.0;
  v_combined_price integer;
  v_seen_legs jsonb := '[]'::jsonb;
  v_prev jsonb;
  v_books text[] := '{}';
  v_book_label text;
  v_parlay_id uuid;
  v_legs_out jsonb := '[]'::jsonb;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select * into v_profile from public.profiles where user_id = v_uid;
  if not found then
    raise exception 'PROFILE_REQUIRED: Choose a username before posting.';
  end if;
  if v_profile.is_banned then
    raise exception 'BANNED: This account cannot post.';
  end if;

  if v_units is null or v_units < 0.01 or v_units > 5 or v_units <> trunc(v_units, 2) then
    raise exception 'INVALID_UNITS: Units must be between 0.01 and 5 (up to 2 decimals).';
  end if;
  v_units := round(v_units, 2);

  if char_length(v_note) > 280 then
    raise exception 'NOTE_TOO_LONG: Notes must be 280 characters or fewer.';
  end if;
  if v_note ~* '(https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})' then
    raise exception 'NOTE_NO_LINKS: Links and email addresses are not allowed in notes.';
  end if;
  if v_note <> '' and exists (
    select 1 from private.reserved_usernames r
    where r.reason = 'offensive'
      and lower(v_note) ~ ('\m' || r.username_lower || 's?\M')
  ) then
    raise exception 'NOTE_BLOCKED: Please keep notes clean.';
  end if;

  if v_name is not null then
    if char_length(v_name) > 80 then
      v_name := left(v_name, 80);
    end if;
    if v_name ~* '(https?://|www\.|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,})' then
      raise exception 'NAME_NO_LINKS: Links are not allowed in parlay names.';
    end if;
    if exists (
      select 1 from private.reserved_usernames r
      where r.reason = 'offensive'
        and lower(v_name) ~ ('\m' || r.username_lower || 's?\M')
    ) then
      raise exception 'NAME_BLOCKED: Please keep parlay names clean.';
    end if;
  end if;

  if p_legs is null or jsonb_typeof(p_legs) <> 'array' then
    raise exception 'INVALID_LEGS: Provide 2 to 8 parlay legs.';
  end if;
  v_leg_count := jsonb_array_length(p_legs);
  if v_leg_count < 2 or v_leg_count > 8 then
    raise exception 'INVALID_LEG_COUNT: A parlay must have between 2 and 8 legs.';
  end if;

  -- Same 20/day anti-abuse cap across single picks and parlays (including deleted)
  select
    (select count(*) from public.picks where user_id = v_uid and created_at >= v_today_start)
    + (select count(*) from private.deleted_picks where user_id = v_uid and posted_at >= v_today_start)
    + (select count(*) from public.parlays where user_id = v_uid and created_at >= v_today_start)
    + (select count(*) from private.deleted_parlays where user_id = v_uid and posted_at >= v_today_start)
  into v_today_count;
  if v_today_count >= 20 then
    raise exception 'DAILY_CAP: You have reached the 20-pick daily limit.';
  end if;

  -- First pass: validate every leg server-side against public.games and server-side quotes
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := trim(coalesce(v_leg->>'side', ''));
    v_player := nullif(trim(coalesce(v_leg->>'player_name', v_leg->>'player', '')), '');
    v_stat := nullif(lower(trim(coalesce(v_leg->>'stat_key', v_leg->>'stat', ''))), '');
    v_disp_price := case when nullif(trim(coalesce(v_leg->>'displayed_price', '')), '') is not null
      then (v_leg->>'displayed_price')::integer else null end;
    v_disp_line := case when nullif(trim(coalesce(v_leg->>'displayed_line', '')), '') is not null
      then (v_leg->>'displayed_line')::numeric else null end;
    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');

    if v_game_id = '' or v_market not in ('moneyline', 'spread', 'total', 'prop') then
      raise exception 'INVALID_LEG: Leg % has an unsupported market or missing game.', v_idx;
    end if;

    for v_prev in select value from jsonb_array_elements(v_seen_legs) loop
      if v_prev->>'game_id' = v_game_id then
        if v_market = 'prop' or v_prev->>'market' = 'prop' then
          if v_market = v_prev->>'market'
             and lower(coalesce(v_prev->>'player', '')) = lower(coalesce(v_player, ''))
           and (v_prev->>'stat' = v_stat
                or (v_prev->>'stat' = 'pra' and v_stat in ('pts','reb','ast'))
                or (v_stat = 'pra' and v_prev->>'stat' in ('pts','reb','ast'))) then
            raise exception 'CONFLICTING_LEGS: Duplicate or opposing picks for the same player stat are not allowed.';
          end if;
        elsif v_market = v_prev->>'market' then
          raise exception 'CONFLICTING_LEGS: Duplicate or opposing picks in the same market are not allowed.';
        elsif v_market in ('moneyline', 'spread') and v_prev->>'market' in ('moneyline', 'spread') then
          raise exception 'CONFLICTING_LEGS: Opposing moneyline and spread picks are not allowed.';
        end if;
      end if;
    end loop;
    v_seen_legs := v_seen_legs || jsonb_build_array(jsonb_build_object(
      'game_id', v_game_id, 'market', v_market,
      'side', case when v_market in ('total', 'prop') then lower(v_side) else v_side end,
      'player', v_player, 'stat', v_stat
    ));

    select * into v_game from public.games where game_id = v_game_id;
    if not found then
      raise exception 'GAME_NOT_FOUND: One of the selected games is no longer on the board.';
    end if;
    if lower(coalesce(v_game.status, '')) not in ('scheduled', 'status_scheduled') or v_game.start_utc <= now() then
      raise exception 'GAME_STARTED: All parlay legs must be on games that have not started.';
    end if;

    v_price := null; v_line := null; v_book := null; v_stale := null; v_updated := null;

    if v_market = 'prop' then
      v_side := lower(v_side);
      if v_player is null or v_stat is null or v_side not in ('over', 'under') then
        raise exception 'INVALID_LEG: Prop leg % is missing player, stat, or side.', v_idx;
      end if;
      if v_disp_book is not null then
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
          and book_key = private.book_key(v_disp_book);
        if not found then
          raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
        end if;
      else
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
        order by is_stale asc, updated_at desc limit 1;
        if not found then
          raise exception 'NO_QUOTE: No active prop price is available for % %.', v_player, v_stat;
        end if;
      end if;
      v_price := v_pq.price; v_line := v_pq.line; v_book := v_pq.book; v_stale := v_pq.is_stale; v_updated := v_pq.updated_at;
    else
      if v_market = 'total' then
        v_side := lower(v_side);
        if v_side not in ('over', 'under') then
          raise exception 'INVALID_SIDE: Total side must be over or under.';
        end if;
      elsif v_market = 'moneyline' then
        if v_side not in (v_game.away_abbr, v_game.home_abbr)
           and not (v_game.sport = 'soccer' and v_side = 'DRAW') then
          raise exception 'INVALID_SIDE: Side must be a team in this game.';
        end if;
      else
        if v_side not in (v_game.away_abbr, v_game.home_abbr) then
          raise exception 'INVALID_SIDE: Spread side must be a team in this game.';
        end if;
      end if;

      if v_disp_book is not null then
        select * into v_bq from private.book_quotes
        where game_id = v_game_id and market = v_market and side = v_side
          and book_key = private.book_key(v_disp_book);
        if found then
          v_price := v_bq.price; v_line := v_bq.line; v_book := v_bq.book; v_stale := v_bq.is_stale; v_updated := v_bq.updated_at;
        else
          select * into v_quote from public.quotes
          where game_id = v_game_id and market = v_market and side = v_side;
          if found and private.book_key(v_quote.book) = private.book_key(v_disp_book) then
            v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book; v_stale := v_quote.is_stale; v_updated := v_quote.updated_at;
          else
            raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
          end if;
        end if;
      else
        select * into v_quote from public.quotes
        where game_id = v_game_id and market = v_market and side = v_side;
        if not found then
          raise exception 'NO_QUOTE: No active price is available for % %.', v_game.away_abbr || '@' || v_game.home_abbr, v_side;
        end if;
        v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book; v_stale := v_quote.is_stale; v_updated := v_quote.updated_at;
      end if;
    end if;

    if v_stale or v_updated < now() - interval '90 minutes' then
      raise exception 'STALE_QUOTE: Prices are temporarily out of date for a leg. Try again after the next refresh.';
    end if;

    if v_disp_price is null
       or v_disp_price is distinct from v_price
       or (v_market in ('spread', 'total', 'prop') and (v_disp_line is null or v_disp_line is distinct from v_line)) then
      raise exception 'PRICE_CHANGED|%|%|%|%|%',
        v_game_id, coalesce(v_line::text, ''), v_price::text, v_book, v_idx;
    end if;

    v_dec := private.american_to_decimal(v_price);
    if v_dec is null or v_dec <= 1.0 then
      raise exception 'INVALID_QUOTE: Server price is invalid for %.', v_game_id;
    end if;
    v_combined_dec := v_combined_dec * v_dec;
    if not (v_book = any(v_books)) then
      v_books := array_append(v_books, v_book);
    end if;
  end loop;

  v_combined_dec := round(v_combined_dec, 6);
  v_combined_price := private.decimal_to_american(v_combined_dec);
  if v_combined_price is null then
    raise exception 'INVALID_ODDS: Could not compute combined odds.';
  end if;
  v_book_label := case when array_length(v_books, 1) = 1 then v_books[1] else 'Mixed' end;

  insert into public.parlays (
    user_id, units, combined_decimal, combined_price, book, note, name, leg_count
  ) values (
    v_uid, v_units, v_combined_dec, v_combined_price, v_book_label, v_note, v_name, v_leg_count
  ) returning id into v_parlay_id;

  -- Second pass: insert validated legs using server quotes only
  v_idx := 0;
  for v_leg in select value from jsonb_array_elements(p_legs) loop
    v_idx := v_idx + 1;
    v_game_id := trim(coalesce(v_leg->>'game_id', ''));
    v_market := lower(trim(coalesce(v_leg->>'market', '')));
    v_side := case when v_market in ('total', 'prop') then lower(trim(coalesce(v_leg->>'side', ''))) else trim(coalesce(v_leg->>'side', '')) end;
    v_player := nullif(trim(coalesce(v_leg->>'player_name', v_leg->>'player', '')), '');
    v_stat := nullif(lower(trim(coalesce(v_leg->>'stat_key', v_leg->>'stat', ''))), '');
    v_player_team := null;
    v_disp_book := nullif(trim(coalesce(v_leg->>'displayed_book', '')), '');

    select * into v_game from public.games where game_id = v_game_id;
    v_price := null; v_line := null; v_book := null;

    if v_market = 'prop' then
      if v_disp_book is not null then
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
          and book_key = private.book_key(v_disp_book);
      else
        select * into v_pq from private.prop_quotes
        where game_id = v_game_id and player_name = v_player and stat_key = v_stat and side = v_side
        order by is_stale asc, updated_at desc limit 1;
      end if;
      v_price := v_pq.price; v_line := v_pq.line; v_book := v_pq.book; v_player_team := v_pq.player_team;
    else
      if v_disp_book is not null then
        select * into v_bq from private.book_quotes
        where game_id = v_game_id and market = v_market and side = v_side
          and book_key = private.book_key(v_disp_book);
        if found then
          v_price := v_bq.price; v_line := v_bq.line; v_book := v_bq.book;
        end if;
      end if;
      if v_price is null then
        select * into v_quote from public.quotes where game_id = v_game_id and market = v_market and side = v_side;
        if v_disp_book is not null and (not found or private.book_key(v_quote.book) <> private.book_key(v_disp_book)) then
          raise exception 'BOOK_UNAVAILABLE|%|%', v_game_id, v_disp_book;
        end if;
        v_price := v_quote.price; v_line := v_quote.line; v_book := v_quote.book;
      end if;
    end if;

    v_dec := private.american_to_decimal(v_price);

    insert into public.parlay_legs (
      parlay_id, leg_order, game_id, sport, market, side, line, price, decimal_odds, book,
      rx_side, rx_line, player_name, player_team, stat_key
    ) values (
      v_parlay_id, v_idx, v_game_id, v_game.sport, v_market, v_side,
      case when v_market = 'moneyline' then null else v_line end,
      v_price, v_dec, v_book,
      null, null,
      case when v_market = 'prop' then v_player else null end,
      case when v_market = 'prop' then v_player_team else null end,
      case when v_market = 'prop' then v_stat else null end
    );

    v_legs_out := v_legs_out || jsonb_build_object(
      'leg_order', v_idx,
      'game_id', v_game_id,
      'sport', v_game.sport,
      'away_abbr', v_game.away_abbr,
      'home_abbr', v_game.home_abbr,
      'start_utc', v_game.start_utc,
      'market', v_market,
      'side', v_side,
      'line', case when v_market = 'moneyline' then null else v_line end,
      'price', v_price,
      'decimal_odds', v_dec,
      'book', v_book,
      'player_name', case when v_market = 'prop' then v_player else null end,
      'player_team', case when v_market = 'prop' then v_player_team else null end,
      'stat_key', case when v_market = 'prop' then v_stat else null end,
      'status', 'pending'
    );
  end loop;

  if exists (
    select 1 from public.parlay_legs l where l.parlay_id = v_parlay_id
    group by l.game_id having count(*) > 1
  ) then
    select private.sgp_price(v_legs_out, private.sgp_defaults()) into v_combined_dec;
    v_combined_price := private.decimal_to_american(v_combined_dec);
    update public.parlays
       set combined_decimal = v_combined_dec,
           combined_price = v_combined_price,
           sgp_pricing = private.sgp_defaults()
     where id = v_parlay_id;
  end if;

  return jsonb_build_object(
    'id', v_parlay_id,
    'name', v_name,
    'units', v_units,
    'combined_decimal', v_combined_dec,
    'combined_price', v_combined_price,
    'book', v_book_label,
    'note', v_note,
    'status', 'pending',
    'leg_count', v_leg_count,
    'legs', v_legs_out
  );
end;
$$;
revoke all on function public.post_parlay(jsonb, numeric, text, text) from public, anon;
grant execute on function public.post_parlay(jsonb, numeric, text, text) to authenticated;

-- 10) Extend get_community_parlays to include parlay name and leg player/stat fields
create or replace function public.get_community_parlays(
  p_mode text default 'latest',
  p_limit integer default 20,
  p_before_created_at timestamptz default null,
  p_before_id uuid default null,
  p_username text default null
)
returns jsonb
language plpgsql
stable
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_lim integer := greatest(1, least(coalesce(p_limit, 20), 50));
  v_mode text := lower(coalesce(p_mode, 'latest'));
  v_user_target uuid := null;
  v_rows jsonb := '[]'::jsonb;
begin
  if v_mode = 'user' and nullif(trim(coalesce(p_username, '')), '') is not null then
    select pr.user_id into v_user_target
    from public.profiles pr
    where pr.username_lower = lower(trim(p_username)) and not pr.is_banned;
    if v_user_target is null then
      return '[]'::jsonb;
    end if;
  end if;

  if v_mode = 'following' and v_uid is null then
    return '[]'::jsonb;
  end if;

  with base as (
    select
      pa.id, pa.user_id, pa.units, pa.combined_decimal, pa.combined_price,
      pa.effective_decimal, pa.effective_price, pa.book, pa.note, pa.name,
      pa.status, pa.net_units, pa.leg_count, pa.line_locked_at, pa.graded_at, pa.created_at,
      case when pr.username_hidden then 'hidden_user' else pr.username end as username,
      pr.avatar_version,
      pr.badge
    from public.parlays pa
    join public.profiles pr on pr.user_id = pa.user_id
    where not pr.is_banned
      and (
        v_mode = 'latest'
        or (v_mode = 'user' and pa.user_id = v_user_target)
        or (v_mode = 'following' and (
          pa.user_id = v_uid
          or exists (
            select 1 from public.follows f
            where f.follower_id = v_uid and f.followed_id = pa.user_id
          )
        ))
      )
      and (
        p_before_created_at is null
        or (pa.created_at, pa.id) < (p_before_created_at, coalesce(p_before_id, 'ffffffff-ffff-ffff-ffff-ffffffffffff'::uuid))
      )
    order by pa.created_at desc, pa.id desc
    limit v_lim
  )
  select coalesce(jsonb_agg(
    jsonb_build_object(
      'id', b.id,
      'kind', 'parlay',
      'user_id', b.user_id,
      'username', b.username,
      'avatar_version', b.avatar_version,
      'badge', b.badge,
      'name', b.name,
      'units', b.units,
      'combined_decimal', b.combined_decimal,
      'combined_price', b.combined_price,
      'effective_decimal', b.effective_decimal,
      'effective_price', b.effective_price,
      'book', b.book,
      'note', b.note,
      'status', b.status,
      'net_units', b.net_units,
      'leg_count', b.leg_count,
      'line_locked_at', b.line_locked_at,
      'graded_at', b.graded_at,
      'created_at', b.created_at,
      'likes', (select count(*) from public.parlay_likes pl where pl.parlay_id = b.id),
      'liked_by_me', case when v_uid is null then false
        else exists (select 1 from public.parlay_likes pl where pl.parlay_id = b.id and pl.user_id = v_uid) end,
      'legs', coalesce((
        select jsonb_agg(
          jsonb_build_object(
            'id', l.id,
            'leg_order', l.leg_order,
            'game_id', l.game_id,
            'sport', l.sport,
            'away_abbr', g.away_abbr,
            'home_abbr', g.home_abbr,
            'start_utc', g.start_utc,
            'game_status', g.status,
            'away_score', gr.away_score,
            'home_score', gr.home_score,
            'market', l.market,
            'side', l.side,
            'line', l.line,
            'price', l.price,
            'decimal_odds', l.decimal_odds,
            'book', l.book,
            'player_name', l.player_name,
            'player_team', l.player_team,
            'stat_key', l.stat_key,
            'status', l.status
          ) order by l.leg_order
        )
        from public.parlay_legs l
        join public.games g on g.game_id = l.game_id
        left join public.game_results gr on gr.game_id = l.game_id
        where l.parlay_id = b.id
      ), '[]'::jsonb)
    ) order by b.created_at desc, b.id desc
  ), '[]'::jsonb)
  into v_rows
  from base b;

  return v_rows;
end;
$$;
revoke all on function public.get_community_parlays(text, integer, timestamptz, uuid, text) from public;
grant execute on function public.get_community_parlays(text, integer, timestamptz, uuid, text) to anon, authenticated;

-- 11) Update delete_parlay freshness check to support prop legs
create or replace function public.delete_parlay(p_parlay_id uuid)
returns boolean
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_uid uuid := auth.uid();
  v_parlay public.parlays%rowtype;
  v_leg record;
  v_quote public.quotes%rowtype;
  v_bq private.book_quotes%rowtype;
  v_pq private.prop_quotes%rowtype;
  v_fresh boolean;
begin
  if v_uid is null then
    raise exception 'AUTH_REQUIRED';
  end if;

  select * into v_parlay from public.parlays where id = p_parlay_id and user_id = v_uid;
  if not found then
    raise exception 'PARLAY_NOT_FOUND: That parlay is already gone.';
  end if;
  perform 1 from public.games g where g.game_id in (select l.game_id from public.parlay_legs l where l.parlay_id = p_parlay_id) order by g.game_id for share;
  perform 1 from public.quotes q where exists (select 1 from public.parlay_legs l where l.parlay_id = p_parlay_id and l.market <> 'prop' and l.game_id = q.game_id and l.market = q.market and l.side = q.side) order by q.game_id, q.market, q.side for share;
  select * into v_parlay from public.parlays where id = p_parlay_id and user_id = v_uid for update;
  if not found then
    raise exception 'PARLAY_NOT_FOUND: That parlay is already gone.';
  end if;
  if v_parlay.status <> 'pending' then
    raise exception 'GAME_STARTED: This parlay is already graded, so it stays on your record.';
  end if;
  if exists (
    select 1 from public.parlay_legs l join public.games g on g.game_id = l.game_id
    where l.parlay_id = v_parlay.id and (lower(coalesce(g.status, '')) not in ('scheduled', 'status_scheduled') or g.start_utc <= clock_timestamp())
  ) then
    raise exception 'GAME_STARTED: A leg has started, so the parlay stays on your record.';
  end if;
  if v_parlay.line_locked_at is not null then
    raise exception 'PICK_LOCKED: The line or odds changed after you posted. This parlay is locked and stays on your record.';
  end if;

  for v_leg in
    select l.game_id, l.market, l.side, l.book, l.player_name, l.stat_key, g.start_utc
    from public.parlay_legs l join public.games g on g.game_id = l.game_id
    where l.parlay_id = v_parlay.id
  loop
    v_fresh := false;
    if v_leg.market = 'prop' then
      select * into v_pq from private.prop_quotes
      where game_id = v_leg.game_id and player_name = v_leg.player_name and stat_key = v_leg.stat_key
        and side = v_leg.side and book_key = private.book_key(v_leg.book);
      if found then
        v_fresh := not v_pq.is_stale and v_pq.updated_at >= clock_timestamp() -
          (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end);
      end if;
    else
      select * into v_bq from private.book_quotes
      where game_id = v_leg.game_id and market = v_leg.market and side = v_leg.side
        and book_key = private.book_key(v_leg.book);
      if found then
        v_fresh := not v_bq.is_stale and v_bq.updated_at >= clock_timestamp() -
          (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end);
      else
        select * into v_quote from public.quotes
        where game_id = v_leg.game_id and market = v_leg.market and side = v_leg.side;
        v_fresh := found and private.book_key(v_quote.book) = private.book_key(v_leg.book) and not v_quote.is_stale and v_quote.updated_at >= clock_timestamp() -
          (case when v_leg.start_utc < clock_timestamp() + interval '3 hours' then interval '45 minutes' else interval '90 minutes' end);
      end if;
    end if;
    if not v_fresh then
      raise exception 'QUOTE_STALE: Current odds are unavailable. Try again after the next refresh.';
    end if;
  end loop;

  update public.reports r set target_type = 'profile', target_id = v_uid
  where r.status = 'open' and r.target_type = 'parlay' and r.target_id = v_parlay.id
    and not exists (select 1 from public.reports o where o.reporter_id = r.reporter_id and o.target_type = 'profile' and o.target_id = v_uid);
  delete from public.reports r
  where r.status = 'open' and r.target_type = 'parlay' and r.target_id = v_parlay.id;

  insert into private.deleted_parlays (parlay_id, user_id, posted_at)
  values (v_parlay.id, v_parlay.user_id, v_parlay.created_at)
  on conflict do nothing;
  delete from private.deleted_parlays d where d.user_id = v_uid and d.posted_at < now() - interval '3 days';

  delete from public.parlays where id = v_parlay.id;
  return true;
end;
$$;
revoke all on function public.delete_parlay(uuid) from public, anon;
grant execute on function public.delete_parlay(uuid) to authenticated;

-- 12) Extend grade_pending_parlays() to grade prop legs (actuals, DNP -> void, push, and 48h missing-result void)
create or replace function private.grade_pending_parlays()
returns integer
language plpgsql
security definer
set search_path = ''
as $$
declare
  v_graded integer := 0;
begin
  with calc as (
    select
      l.id,
      case
        when gr.is_void or g.status in ('canceled', 'postponed') then 'void'
        when l.market = 'prop' then
          case
            when pr.is_dnp then 'void'
            when pr.game_id is not null and (pr.stats ? l.stat_key)
                 and (pr.stats->>l.stat_key) ~ '^-?[0-9]+(\.[0-9]+)?$' then
              case
                when (pr.stats->>l.stat_key)::numeric = l.line then 'push'
                when l.side = 'over' then
                  case when (pr.stats->>l.stat_key)::numeric > l.line then 'won' else 'lost' end
                when l.side = 'under' then
                  case when (pr.stats->>l.stat_key)::numeric < l.line then 'won' else 'lost' end
                else null
              end
            -- model/props.py writes a final box score only once, after ESPN marks the game final.
            -- If that populated box score omits the player, the player has no stats to grade.
            when pr.game_id is null and g.start_utc <= now() and exists (
              select 1 from private.prop_results final_pr
              where final_pr.game_id = l.game_id and not final_pr.is_dnp
                and final_pr.stats <> '{}'::jsonb
            ) then 'void'
            when g.start_utc < now() - interval '48 hours' then 'void'
            else null
          end
        when gr.away_score is null or gr.home_score is null then null
        when l.market = 'moneyline' then
          case
            when l.side = 'DRAW' then
              case when gr.away_score = gr.home_score then 'won' else 'lost' end
            when l.side = g.away_abbr then
              case
                when gr.away_score > gr.home_score then 'won'
                when gr.away_score = gr.home_score then
                  case when l.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            when l.side = g.home_abbr then
              case
                when gr.home_score > gr.away_score then 'won'
                when gr.away_score = gr.home_score then
                  case when l.sport = 'soccer' then 'lost' else 'push' end
                else 'lost'
              end
            else null
          end
        when l.market = 'total' and l.line is not null then
          case
            when (gr.away_score + gr.home_score)::numeric = l.line then 'push'
            when l.side = 'over' then
              case when (gr.away_score + gr.home_score)::numeric > l.line then 'won' else 'lost' end
            when l.side = 'under' then
              case when (gr.away_score + gr.home_score)::numeric < l.line then 'won' else 'lost' end
            else null
          end
        when l.market = 'spread' and l.line is not null then
          case
            when l.side = g.away_abbr then
              case
                when (gr.away_score::numeric + l.line - gr.home_score::numeric) > 0 then 'won'
                when (gr.away_score::numeric + l.line - gr.home_score::numeric) < 0 then 'lost'
                else 'push'
              end
            when l.side = g.home_abbr then
              case
                when (gr.home_score::numeric + l.line - gr.away_score::numeric) > 0 then 'won'
                when (gr.home_score::numeric + l.line - gr.away_score::numeric) < 0 then 'lost'
                else 'push'
              end
            else null
          end
        else null
      end as new_status
    from public.parlay_legs l
    join public.games g on g.game_id = l.game_id
    left join public.game_results gr on gr.game_id = l.game_id
    left join private.prop_results pr on l.market = 'prop' and pr.game_id = l.game_id and pr.player_name = l.player_name
    where l.status = 'pending'
      and (
        gr.game_id is not null
        or (l.market = 'prop' and exists (select 1 from private.prop_results any_pr where any_pr.game_id = l.game_id))
        or g.status in ('canceled', 'postponed')
        or pr.game_id is not null
        or (l.market = 'prop' and g.start_utc < now() - interval '48 hours')
      )
  )
  update public.parlay_legs l
  set status = c.new_status, graded_at = now()
  from calc c
  where l.id = c.id and c.new_status is not null;

  with agg as (
    select
      pa.id,
      pa.units,
      count(*) filter (where l.status = 'lost') as n_lost,
      count(*) filter (where l.status = 'pending') as n_pending,
      count(*) filter (where l.status = 'won') as n_won,
      count(*) filter (where l.status = 'push') as n_push,
      count(*) filter (where l.status = 'void') as n_void,
      case when exists (
             select 1 from public.parlay_legs original_legs
             where original_legs.parlay_id = pa.id
             group by original_legs.game_id having count(*) > 1
           )
           and count(*) filter (where l.status = 'won') > 0
        then private.sgp_price(
          jsonb_agg(to_jsonb(l) order by l.leg_order) filter (where l.status = 'won'),
          coalesce((select saved.sgp_pricing from public.parlays saved where saved.id=pa.id), private.sgp_defaults())
        )
        else round(exp(sum(ln(l.decimal_odds)) filter (where l.status = 'won')), 6)
      end as won_dec
    from public.parlays pa
    join public.parlay_legs l on l.parlay_id = pa.id
    where pa.status = 'pending'
    group by pa.id, pa.units
  )
  update public.parlays pa
  set
    status = case
      when a.n_lost > 0 then 'lost'
      when a.n_pending > 0 then 'pending'
      when a.n_won = 0 then case when a.n_push > 0 then 'push' else 'void' end
      else 'won'
    end,
    effective_decimal = case
      when a.n_lost > 0 then pa.combined_decimal
      when a.n_pending > 0 then null
      when a.n_won = 0 then 1.000000
      else a.won_dec
    end,
    effective_price = case
      when a.n_lost > 0 then pa.combined_price
      when a.n_pending > 0 then null
      when a.n_won = 0 then null
      else private.decimal_to_american(a.won_dec)
    end,
    net_units = case
      when a.n_lost > 0 then -round(a.units, 4)
      when a.n_pending > 0 then null
      when a.n_won = 0 then 0.0000
      else round(a.units * (a.won_dec - 1.0), 4)
    end,
    graded_at = case
      when a.n_lost > 0 or a.n_pending = 0 then now()
      else null
    end
  from agg a
  where pa.id = a.id
    and (a.n_lost > 0 or a.n_pending = 0);

  get diagnostics v_graded = row_count;
  return v_graded;
end;
$$;
revoke all on function private.grade_pending_parlays() from public, anon, authenticated;

notify pgrst, 'reload schema';
