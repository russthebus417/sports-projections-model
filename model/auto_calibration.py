"""Guarded weekly recalibration of immutable, prospective game forecasts.

This is a research forecast layer. It never changes the simulator, raw snapshot,
discrepancy selection, paper positions, or historical grades. A correction is
published only if a chronologically later, untouched-by-fitting holdout improves
both proper scoring rules with a day-cluster uncertainty gate. Every published
correction is saved before kickoff and can be graded prospectively.
"""
from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from statistics import mean

SPORTS = ("nfl", "nba", "nhl", "mlb")
MARKETS = ("moneyline", "spread", "total")
MIN_TRAIN = 100
MIN_TEST = 60
MIN_TEST_DAYS = 12
MAX_LOOKBACK_DAYS = 730
POLICY = "weekly-logit-v1"


def utc(value):
    if not value:
        return None
    try:
        d = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError, TypeError, OverflowError):
        return None


def clip(p):
    return max(.001, min(.999, float(p)))


def calibrate(p, slope=1.0, offset=0.0):
    if slope == 1.0 and offset == 0.0:
        return float(p)
    p = clip(p)
    return min(.999, max(.001, 1 / (1 + math.exp(-(slope * math.log(p / (1-p)) + offset)))))


def losses(p, y):
    q = clip(p)
    return (float(p)-y)**2, -(y*math.log(q)+(1-y)*math.log1p(-q))


def scores(rows, slope=1., offset=0.):
    if not rows:
        return {"n": 0, "brier": None, "log_loss": None}
    ls = [losses(calibrate(r["p"], slope, offset), r["y"]) for r in rows]
    return {"n": len(ls), "brier": round(mean(x[0] for x in ls), 6),
            "log_loss": round(mean(x[1] for x in ls), 6)}


def fit(rows):
    # Small, bounded grid; regularization shrinks toward no adjustment.
    # The validation set is NEVER passed here.
    def objective(pair):
        a, b = pair
        return mean(losses(calibrate(r["p"], a, b), r["y"])[1] for r in rows) + .008*((a-1)**2+b*b)
    pairs = [(a,b) for a in (.6,.75,.9,1.,1.1,1.25) for b in (-.25,-.125,0.,.125,.25)]
    return min(pairs, key=lambda pair: (objective(pair), abs(pair[0]-1)+abs(pair[1])))


def daily_lower_bound(rows, a, b):
    """Approximate 95% lower confidence bound for paired Brier improvement,
    using calendar-day clusters to avoid treating same-day games as independent."""
    ds = defaultdict(list)
    for r in rows:
        ds[r["start"].date()].append(losses(r["p"],r["y"])[0]-losses(calibrate(r["p"],a,b),r["y"])[0])
    n, k = len(rows),len(ds)
    if k < MIN_TEST_DAYS:
        return None
    gain = sum(sum(v) for v in ds.values())/n
    var = k/(k-1)*sum((sum(v)-len(v)*gain)**2 for v in ds.values())/n**2
    # Conservative t approximation for the minimum 12 clusters.
    return gain-2.3*math.sqrt(var)


def assess(rows):
    """Use earlier games to fit, later games to test; don't split a game day.
    Outcomes must have been graded before the first validation forecast."""
    rows = sorted(rows,key=lambda r:(r["start"],r["event"]))
    result = {"status":"collecting", "n":len(rows), "train_n":0, "test_n":0}
    if len(rows) < MIN_TRAIN + MIN_TEST:
        return result
    split = rows[int(len(rows)*.6)]["start"].date()
    test = [r for r in rows if r["start"].date() >= split]
    first_capture = min(r["capture"] for r in test)
    train = [r for r in rows if r["start"].date()<split and r["graded"] < first_capture]
    result.update(train_n=len(train),test_n=len(test),validation_start=split.isoformat())
    if len(train)<MIN_TRAIN or len(test)<MIN_TEST or len({r["start"].date() for r in test})<MIN_TEST_DAYS:
        return result
    if len({r["y"] for r in train})<2 or len({r["y"] for r in test})<2:
        return result
    a,b = fit(train)
    raw, adjusted = scores(test), scores(test,a,b)
    lower = daily_lower_bound(test,a,b)
    ok = (a,b)!=(1.,0.) and lower is not None and lower>0 and raw["brier"]-adjusted["brier"]>=.001 and raw["log_loss"]-adjusted["log_loss"]>=.001
    result.update(status="validated" if ok else "unchanged", slope=a, offset=b,
                  holdout_raw=raw, holdout_candidate=adjusted, brier_gain_lower95=round(lower,6) if lower is not None else None)
    return result


def table_present(con, name):
    return con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None


def eligible_rows(con, cutoff):
    """Require exact stored reference-side probabilities, clean snapshots,
    real completed results, and strict pre-start timestamps. Don't reconstruct
    legacy probabilities or reuse predictions from a different parameter version."""
    needed = ("graded_predictions","prediction_snapshots","evaluated_markets","game_results")
    if not all(table_present(con,n) for n in needed):
        return {}
    sql = """SELECT p.sport,p.event_id,p.model_version,p.market,p.p_model,p.outcome,p.graded_at,
                    p.line,p.side,s.captured_at,r.start_utc,e.parameter_revision,r.home_score,r.away_score,
                    e.market_independent_prob,e.reference_line,e.captured_at AS evaluated_at
             FROM graded_predictions p
             JOIN prediction_snapshots s ON p.snapshot_id=s.snapshot_id AND p.sport=s.sport AND p.event_id=s.event_id AND p.model_version=s.model_version
             JOIN game_results r ON p.sport=r.sport AND p.event_id=r.event_id
             JOIN evaluated_markets e ON p.snapshot_id=e.snapshot_id AND p.market=e.market AND p.side=e.side AND p.model_version=e.model_version
             WHERE p.result IN ('win','loss') AND r.result_state='final'
                   AND r.home_score IS NOT NULL AND r.away_score IS NOT NULL
                   AND e.data_quality_status='clean' AND e.parameter_revision IS NOT NULL"""
    unique = {}
    cur = con.execute(sql)
    fields = [x[0] for x in cur.description]
    for row in cur:
        r = dict(zip(fields,row))
        if r["sport"] not in SPORTS or r["market"] not in MARKETS:
            continue
        cap,start,graded,ecap = (utc(r[k]) for k in ("captured_at","start_utc","graded_at","evaluated_at"))
        if not (cap and start and graded and ecap and cutoff-timedelta(days=MAX_LOOKBACK_DAYS)<=start and cap<start and ecap<start and start<graded<cutoff):
            continue
        p, q, y = r["p_model"],r["market_independent_prob"],r["outcome"]
        if not (isinstance(p,(int,float)) and isinstance(q,(int,float)) and math.isfinite(p) and math.isfinite(q) and 0<=p<=1 and abs(p-q)<1e-6 and y in (0,1)):
            continue
        if r["market"]!="moneyline" and (r["line"] is None or r["reference_line"] is None or abs(r["line"]-r["reference_line"])>1e-6):
            continue
        # Independently verify the graded reference outcome against the final score.
        h, a = r["home_score"], r["away_score"]
        if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (h,a)):
            continue
        diff = h-a if r["market"]=="moneyline" else h-a+r["line"] if r["market"]=="spread" else h+a-r["line"]
        if abs(diff)<1e-9 or int(diff>0)!=y:
            continue
        key=(r["sport"],r["model_version"],r["parameter_revision"],r["market"])
        ekey=(key,r["event_id"])
        val={"event":r["event_id"],"p":p,"y":y,"start":start,"capture":cap,"graded":graded}
        if ekey not in unique or cap>unique[ekey]["capture"]:
            unique[ekey]=val
    grouped=defaultdict(list)
    for (key,_),r in unique.items():
        grouped[key].append(r)
    return grouped


def week_cutoff(now):
    d=now.astimezone(timezone.utc)
    return (d-timedelta(days=d.weekday())).replace(hour=0,minute=0,second=0,microsecond=0)


def prepare_ledger(con):
    con.execute("""CREATE TABLE IF NOT EXISTS calibration_forecasts (
        snapshot_id TEXT NOT NULL, market TEXT NOT NULL, side TEXT NOT NULL,
        sport TEXT NOT NULL, event_id TEXT NOT NULL, model_version TEXT NOT NULL,
        parameter_revision TEXT NOT NULL, policy TEXT NOT NULL, cutoff TEXT NOT NULL,
        published_at TEXT NOT NULL, line REAL, raw REAL NOT NULL, adjusted REAL NOT NULL,
        PRIMARY KEY(snapshot_id,market,side,policy)
    )""")


def forward_scores(con, now):
    if not all(table_present(con,n) for n in ("calibration_forecasts","graded_predictions","game_results")):
        return []
    cur=con.execute("""SELECT c.sport,c.market,c.model_version,c.parameter_revision,c.event_id,c.raw,c.adjusted,p.outcome,c.published_at,r.start_utc,p.graded_at
        FROM calibration_forecasts c JOIN graded_predictions p
        ON c.snapshot_id=p.snapshot_id AND c.market=p.market AND c.side=p.side
        JOIN game_results r ON c.sport=r.sport AND c.event_id=r.event_id
        WHERE p.result IN ('win','loss') AND r.result_state='final'
        AND c.policy=? AND p.outcome IS NOT NULL AND ABS(c.raw-p.p_model)<0.000001
        AND ((c.line IS NULL AND p.line IS NULL) OR ABS(c.line-p.line)<0.000001)
        ORDER BY c.published_at DESC""",(POLICY,))
    groups=defaultdict(list)
    seen=set()
    for sp,m,mv,rev,event,raw,adj,y,pub,start,graded in cur:
        pu,st,gd=utc(pub),utc(start),utc(graded)
        key=(sp,mv,rev,m)
        if not (pu and st and gd and pu<st<gd<=now and y in (0,1)) or (key,event) in seen:
            continue
        seen.add((key,event));groups[key].append((losses(raw,y),losses(adj,y)))
    return [{"sport":k[0],"model_version":k[1],"parameter_revision":k[2],"market":k[3],"n":len(v),
             "raw_brier":round(mean(a[0] for a,b in v),6),"adjusted_brier":round(mean(b[0] for a,b in v),6),
             "raw_log_loss":round(mean(a[1] for a,b in v),6),"adjusted_log_loss":round(mean(b[1] for a,b in v),6)} for k,v in sorted(groups.items())]


def attach_report(con, dash, now=None):
    now=now or datetime.now(timezone.utc)
    cutoff=week_cutoff(now)
    groups=eligible_rows(con,cutoff)
    reports={k:assess(v) for k,v in groups.items()}
    observed=eligible_rows(con,now)
    for k in observed:
        reports.setdefault(k,{"status":"collecting","n":0,"train_n":0,"test_n":0})
    for k,r in reports.items():
        r["available_now"]=len(observed.get(k,[]))
    prepare_ledger(con)
    forward=forward_scores(con,now)
    for f in forward:
        key=(f["sport"],f["model_version"],f["parameter_revision"],f["market"])
        # A substantial deterioration in a reasonably sized forward sample
        # pauses even a previously validated candidate.
        if key in reports and reports[key]["status"]=="validated" and f["n"]>=MIN_TEST and (
            f["adjusted_brier"]-f["raw_brier"]>=.002 or f["adjusted_log_loss"]-f["raw_log_loss"]>=.002
        ):
            reports[key]["status"]="paused"
    published=0
    for card in dash.get("slate",[]):
        card.pop("calibrated_forecasts",None)
        sp,sid=card.get("sport"),card.get("snapshot_id")
        cap,start=utc(card.get("snapshot_captured_at")),utc(card.get("start_utc"))
        if sp not in SPORTS or not sid or not (cap and start and cutoff<=cap<=now<start) or card.get("carried_snapshot") or card.get("result"):
            continue
        if not table_present(con,"evaluated_markets"):
            continue
        cur=con.execute("""SELECT market,side,reference_line,market_independent_prob,model_version,parameter_revision,captured_at
            FROM evaluated_markets WHERE snapshot_id=? AND data_quality_status='clean'""",(sid,))
        for market,side,line,p,mv,rev,e_cap in cur:
            k=(sp,mv,rev,market)
            report=reports.get(k)
            if not report or report["status"]!="validated" or not (utc(e_cap) and utc(e_cap)<start) or not isinstance(p,(int,float)) or not math.isfinite(p) or not 0<=p<=1:
                continue
            q=calibrate(p,report["slope"],report["offset"])
            con.execute("""INSERT OR IGNORE INTO calibration_forecasts
                (snapshot_id,market,side,sport,event_id,model_version,parameter_revision,policy,cutoff,published_at,line,raw,adjusted)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",(sid,market,side,sp,card["event_id"],mv,rev,POLICY,cutoff.isoformat(),now.isoformat(),line,p,q))
            # Never rewrite the first published estimate for this immutable snapshot.
            recorded=con.execute("""SELECT raw,adjusted,line,cutoff FROM calibration_forecasts WHERE snapshot_id=? AND market=? AND side=? AND policy=?""",(sid,market,side,POLICY)).fetchone()
            card.setdefault("calibrated_forecasts",[]).append({"market":market,"side":side,"line":recorded[2],
                 "raw_probability":round(recorded[0],6),"adjusted_probability":round(recorded[1],6),"trained_through":recorded[3],"status":"validated_research"})
            published+=1
    dash["model_calibration"]={"policy":POLICY,"cutoff_utc":cutoff.isoformat(),"status":"research_only",
        "min_train":MIN_TRAIN,"min_holdout":MIN_TEST,"min_holdout_days":MIN_TEST_DAYS,
        "groups":[{"sport":k[0],"model_version":k[1],"parameter_revision":k[2],"market":k[3],**r} for k,r in sorted(reports.items())],
        "forward_results":forward_scores(con,now),"published_forecasts":published,
        "note":"Weekly calibration is tested on later, separately graded games. Only validated corrections are published alongside the raw forecast; no pick or historical grade is altered."}
    return dash["model_calibration"]
