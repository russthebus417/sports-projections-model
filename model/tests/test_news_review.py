import copy
from datetime import datetime, timezone, timedelta
import unittest
from xml.sax.saxutils import escape
from news_review import eligible, gaps, parse_rss, run, evidence, bing_query, query, targeted_queries, movement_signals

NOW=datetime(2026,12,28,9,tzinfo=timezone.utc)

def game(event="1", sport="ncaaf"):
    return {"sport":sport,"event_id":event,"status":"STATUS_SCHEDULED",
            "start_utc":"2026-12-28T19:00:00+00:00","snapshot_captured_at":"2026-12-28T08:55:00+00:00",
            "away":{"name":"Army Black Knights","short":"Army","abbr":"ARMY"},
            "home":{"name":"Virginia Tech Hokies","short":"Virginia Tech","abbr":"VT"},
            "proj":{"margin_home":-.72,"total":52.23,"home_win_prob":.4822},
            "markets":[{"market":"total","consensus":{"line":43.5}},
              {"market":"moneyline","model":{"prob_a":.5178,"prob_b":.4822},
               "consensus":{"fair_prob_a":.6257,"fair_prob_b":.3743}}]}

def item(title, source="Reporter", pub="Sun, 27 Dec 2026 20:00:00 GMT", link="https://news.google.com/rss/articles/1"):
    return f'<item><title>{escape(title+" - "+source)}</title><source>{source}</source><pubDate>{pub}</pubDate><link>{escape(link)}</link></item>'

def feed(*items):return ("<rss><channel>"+"".join(items)+"</channel></rss>").encode()

class NewsTest(unittest.TestCase):
    def test_targets_and_pregame_boundaries(self):
        g=game();self.assertTrue(eligible(g,NOW))
        self.assertEqual(set(gaps(g)),{"moneyline","total"})
        self.assertFalse(eligible({**g,"result":{"home_score":1}},NOW))
        self.assertFalse(eligible({**g,"carried_snapshot":True},NOW))
        self.assertFalse(eligible({**g,"snapshot_captured_at":"2026-12-28T10:00:00Z"},NOW))
        self.assertFalse(eligible(g,NOW+timedelta(hours=10)))
        clean=game();clean["proj"]["total"]=44;clean["markets"]=clean["markets"][:1]
        self.assertFalse(gaps(clean))
        clean["markets"][0]["consensus"]["stale"]=True
        self.assertFalse(gaps(clean))
    def test_soccer_scheduled_and_explicit_pre_state(self):
        g=game(sport="soccer")
        g["status"]="Scheduled"
        self.assertTrue(eligible(g,NOW))
        g.update(status="2:00 PM ET",game_state="pre")
        self.assertTrue(eligible(g,NOW))
        g["status"]="Postponed"
        self.assertFalse(eligible(g,NOW))
        g.update(status="Scheduled",game_state="post")
        self.assertFalse(eligible(g,NOW))

    def test_short_soccer_and_pro_matchup_queries(self):
        g=game(sport="soccer")
        g["away"]={"name":"Leeds United","short_name":"Leeds","abbr":"LEE"}
        g["home"]={"name":"Hull City","short_name":"Hull","abbr":"HUL"}
        self.assertEqual(bing_query(g),'"Leeds" "Hull" injuries suspensions')
        rows=parse_rss(feed(item("Hull City vs Leeds United: prediction, team news, lineups"),
                            item("Hull vs Leeds: new suspension"),
                            item("Hull predicted lineup vs Leeds","Club news"),
                            item("Hull vs Leeds best bets, team news"),
                            item("Leeds vs Arsenal predictions")),g,NOW)
        self.assertEqual(len(rows),3)
        self.assertIn("lineup",rows[0]["categories"])
        self.assertIn("availability",rows[1]["categories"])
        g=game(sport="nba")
        g["away"]={"name":"Golden State Warriors","abbr":"GS"}
        g["home"]={"name":"Phoenix Suns","abbr":"PHX"}
        self.assertEqual(bing_query(g),'"Warriors" "Suns" NBA injury news')
        self.assertIn('"Warriors" "Suns"',query(g))
        rows=parse_rss(feed(item("Warriors' Stephen Curry will miss game vs Suns"),
                            item("Warriors injury news vs Lakers"),
                            item("Phoenix Suns injury report")),g,NOW)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["teams"],["GS","PHX"])
        self.assertEqual(rows[1]["teams"],["PHX"])

    def test_headlines_are_recent_relevant_safe_and_unique(self):
        rows=parse_rss(feed(item("Virginia Tech ready for wind, rain vs. Army"),
            item("Virginia Tech ready for wind, rain vs. Army","Other"),
            item("Virginia Tech transfer portal departures for Military Bowl","School news"),
            item("Army vs Virginia Tech predictions and weather"),
            item("Alabama quarterback ruled out"),
            item("Army and Virginia Tech parade canceled"),
            item("Army quarterback ruled out",pub="Mon, 28 Dec 2026 20:00:00 GMT"),
            item("Army quarterback ruled out",pub="Mon, 14 Dec 2026 20:00:00 GMT"),
            item("Army quarterback ruled out",link="javascript:alert(1)")),game(),NOW)
        self.assertEqual(len(rows),2)
        self.assertEqual(rows[0]["categories"],["weather"])
        self.assertEqual(rows[0]["scope"],"matchup")
        self.assertEqual(rows[1]["scope"],"team")
        self.assertEqual(rows[1]["teams"],["VT"])
        self.assertRaises(ValueError,parse_rss,b"<!DOCTYPE x><rss/>",game(),NOW)
    def test_bing_namespaced_source_and_direct_publisher_link(self):
        raw=b'<rss xmlns:News="urn:news"><channel><item><title>Army vs Virginia Tech</title><description>Wind and rain are forecast</description><News:Source>Local report</News:Source><pubDate>Sun, 27 Dec 2026 20:00:00 GMT</pubDate><link>http://www.bing.com/news/apiclick.aspx?url=https%3A%2F%2Fexample.com%2Fstory</link></item></channel></rss>'
        rows=parse_rss(raw,game(),NOW)
        self.assertEqual(rows[0]["publisher"],"Local report")
        self.assertEqual(rows[0]["url"],"https://example.com/story")
        self.assertEqual(rows[0]["categories"],["weather"])

    def test_reporters_posts(self):
        from news_review import social_reports
        g=game(sport="nfl"); g["away"]={"name":"Miami Dolphins","short":"Dolphins","abbr":"MIA"}; g["home"]={"name":"New York Jets","short":"Jets","abbr":"NYJ"}
        row=lambda text,at="2026-12-28T03:00:00Z":(text,at,"https://bsky.app/profile/a/post/b","A Reporter on Bluesky")
        out=social_reports(g,NOW,[row("#Dolphins QB Some Name is ruled out\nwith a thumb injury. https://x.co/1"),row("The Dolphins had a nice bus ride"),row("Bills QB ruled out"),row("Jets QB ruled out","2026-12-20T03:00:00Z"),row("Jets QB ruled out","2026-12-28T12:00:00Z")])
        self.assertEqual([(x["title"],x["teams"]) for x in out],[("Dolphins QB Some Name is ruled out with a thumb injury.",["MIA"])])
    def test_failure_not_empty_success_retry_and_cache(self):
        g=game(); baseline=copy.deepcopy(g)
        d={"slate":[g]};calls=[]
        def fail(g,n):calls.append(1);raise RuntimeError("down")
        d,state=run(d,{},NOW,fetch=fail)
        self.assertEqual(g["news_review"]["status"],"unavailable")
        self.assertFalse(g["news_review"]["fresh"])
        self.assertEqual(len(calls),1)
        run(d,state,NOW+timedelta(minutes=2),fetch=fail)
        self.assertEqual(len(calls),1)
        def success(g,n):calls.append(1);return []
        d,state=run(d,state,NOW+timedelta(minutes=16),fetch=success)
        self.assertEqual(g["news_review"]["status"],"no_relevant_reports")
        self.assertTrue(g["news_review"]["fresh"])
        self.assertEqual({k:v for k,v in g.items() if k!="news_review"},baseline)
        self.assertEqual(len(calls),2)
        d,state=run(d,state,NOW+timedelta(minutes=25),fetch=fail)
        self.assertEqual(len(calls),2)
    def test_budget_fairness_and_reschedule(self):
        a,b=game("1"),game("2")
        d={"slate":[a,b]}
        d,state=run(d,{},NOW,fetch=lambda *_:[],budget=1)
        self.assertEqual(a["news_review"]["status"],"no_relevant_reports")
        self.assertEqual(b["news_review"]["status"],"queued")
        d,state=run(d,state,NOW+timedelta(minutes=1),fetch=lambda *_:[],budget=1)
        self.assertEqual(b["news_review"]["status"],"no_relevant_reports")
        a["start_utc"]="2026-12-28T20:00:00+00:00"
        d,state=run(d,state,NOW+timedelta(minutes=2),fetch=lambda *_:[],budget=0)
        self.assertEqual(a["news_review"]["status"],"queued")
    def test_large_move_triggers_even_when_model_agrees(self):
        g=game(); g["proj"]["total"]=43.5
        g["markets"]=g["markets"][:1]
        g["movement"]={"total_open":51.5,"total_now":43.5}
        self.assertFalse(gaps(g))
        d,state=run({"slate":[g]}, {}, NOW, fetch=lambda *_:[])
        n=g["news_review"]; self.assertEqual(n["status"],"no_relevant_reports")
        self.assertEqual(n["gap_markets"],[]); self.assertEqual(n["movement_cause"],"unconfirmed")
        self.assertEqual(n["movement"]["total"]["delta"],-8)
        self.assertEqual(g["proj"]["total"],43.5)
        g["markets"][0]["consensus"]["stale"]=True
        run(d,state,NOW,fetch=lambda *_:[]); self.assertNotIn("news_review",g)

    def test_moneyline_tracks_observation_even_without_disagreement(self):
        g=game(sport="ufc"); g["markets"]=g["markets"][1:]
        p=g["markets"][0]; p["model"]={"prob_a":.6257,"prob_b":.3743}
        d,state=run({"slate":[g]}, {}, NOW, fetch=lambda *_:[])
        self.assertNotIn("news_review",g)
        g["snapshot_captured_at"]=(NOW+timedelta(minutes=1)).isoformat()
        p["model"]={"prob_a":.5257,"prob_b":.4743}
        p["consensus"]={"fair_prob_a":.5257,"fair_prob_b":.4743}
        d,state=run(d,state,NOW+timedelta(minutes=2),fetch=lambda *_:[])
        self.assertEqual(g["news_review"]["movement"]["moneyline"]["baseline"],"first_observed")
        self.assertAlmostEqual(abs(g["news_review"]["movement"]["moneyline"]["delta"]),.1)
        self.assertEqual(g["news_review"]["gap_markets"],[])

    def test_separate_queries_include_roster_and_replacement_news(self):
        q=targeted_queries(game())
        self.assertEqual(len(q),3)
        self.assertIn('"Army"',q[1]); self.assertNotIn('"Virginia Tech"',q[1])
        self.assertIn('"Virginia Tech"',q[2]); self.assertIn("transfer portal",q[2])
        self.assertIn("depth chart",q[2])

    def test_investigation_matches_current_book_quote_and_never_adjusts(self):
        g=game(); g["markets"][0]["books"]=[{"book":"DraftKings","b":{"line":43.5}},{"book":"FanDuel","b":{"line":43.5}}]
        g["availability_adjustment"]={"baseline":{"total":54}}
        before=copy.deepcopy(g["proj"])
        board={"updated_at":NOW.isoformat(),"games":{"ncaaf:1":{"start_utc":g["start_utc"],"explanations":{"total":{"to":43.5,"market_notes":["Both books moved."],"reasons":[{"kind":"injury","text":"Player out near move."},{"kind":"steam","text":"Both moved together."}]}}}}}
        run({"slate":[g]}, {}, NOW,fetch=lambda *_:[],line_insights=board)
        row=g["news_review"]["investigation"]["total"]
        self.assertEqual(row["book_count"],2);self.assertEqual(row["agree_count"],2)
        self.assertEqual(row["remaining_gap"],8.73);self.assertEqual(row["before_gap"],10.5)
        self.assertEqual(row["timing_clues"],["Player out near move."])
        self.assertEqual(row["cause"],"unconfirmed");self.assertEqual(g["proj"],before)
        board["updated_at"]=(NOW-timedelta(hours=1)).isoformat()
        run({"slate":[g]}, {}, NOW,fetch=lambda *_:[],line_insights=board)
        self.assertEqual(g["news_review"]["investigation"]["total"]["timing_clues"],[])
        self.assertEqual(g["proj"],before)

    def test_verified_evidence_and_weather_are_separate(self):
        g=game()
        g["availability_adjustment"]={"baseline":{"margin_home":-.12,"total":52.23,"home_win_prob":.497},"tested":True}
        g["injury_report"]=[{"team":"VT","player":"Player One","status":"Out","source":"Two trackers"}]
        g["football_challenger"]={"weather":{"status":"outdoor","wind_speed_10m":22,"venue":"Stadium"},
            "variants":{"weather":{"total":{"baseline":52.23,"challenger":49.4,"delta":-2.83}}},"captured_at":NOW.isoformat()}
        e=evidence(g)
        self.assertAlmostEqual(e["availability"]["changes"]["margin_home"]["delta"],-.6)
        self.assertEqual(e["weather"]["test"]["total"]["challenger"],49.4)
        self.assertEqual(e["availability"]["reports"][0]["player"],"Player One")

if __name__=="__main__":unittest.main()
