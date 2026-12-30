import unittest
from datetime import datetime, timedelta, timezone

import teammate_watch as W


class Watch(unittest.TestCase):
    def test_changes_and_finals(self):
        t = datetime(2026,12,30,12,tzinfo=timezone.utc)
        stamp = lambda m: (t+timedelta(minutes=m)).isoformat()
        key = "nba:11"
        state = {}
        def tick(news, prices, status, proj, lineup=False):
            card = {"snapshot_captured_at":stamp(news),"start_utc":stamp(90),
                    "home":{"abbr":"NO"},"away":{"abbr":"BOS"},
                    "injury_report":[{"team":"NO","player":"Starter","status":status}],
                    "lineups":{"NO":{"confirmed":lineup,"starters":[{"name":"Backup"}]}}}
            player = lambda team: {"team":team,"stats":{"pts":{"line":15.5,"proj":proj,"books":[{"over":-110}]}}}
            board = {"generated_at":stamp(prices),"game_info":{key:{"home":"NOP","away":"BOS"}},
                     "games":{key:{"Starter":player("NOP"),"Backup":player("NOP"),"Other":player("BOS")}}}
            W.update(state,key,card,board,None)
        tick(0,1,"Questionable",14)
        tick(10,1,"Out",14)
        tick(10,12,"Out",17)
        tick(15,18,"Out",17,True)
        tick(17,90,"Out",19,True)
        self.assertEqual(len(state["observations"]),3)
        self.assertEqual(len(state["players"]["Backup"]),2)
        self.assertEqual(len(state["events"]),3)
        e = state["events"][1]
        self.assertEqual((e["before"],e["after"]), (0,1))
        self.assertEqual(e["changes"][0]["teammates"],["Backup"])
        self.assertIn("starters", state["events"][2]["changes"][0])
        W.update(state,key,None,{},{"Backup":{"pts":22}})
        self.assertEqual(state["final"]["Backup"]["pts"],22)


if __name__ == "__main__":
    unittest.main()
