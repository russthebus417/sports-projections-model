import unittest
from datetime import datetime, timedelta, timezone

import conference_reports as C

NOW = datetime(2026,12,30,13,tzinfo=timezone.utc)


def sample(**changes):
    return {"100": {"ReportType":"Initial", "publishDate":"2026-12-29", "postedTime":"19:00:00",
                    "conferenceTimeZone":"CT", "footer":{"date":"2026-12-30"},
                    "games":[{"teamName":"Southern California", "teamDisplayName":"USC",
                              "rows":[{"name":" #0 Alex One Jr.", "status":"Out"},
                                      {"name":" #3 Sam Two", "status":"Available"}]},
                             {"teamName":"Purdue", "rows":[{"name":"QB #13 Chris Doe", "status":"Doubtful"},
                                                          {"name":" #19 Ex Empty", "status":"Exempt"}]}], **changes}}


def game():
    return {"id":"8", "start":NOW+timedelta(hours=10), "away":{"short":"Purdue","abbr":"PUR"},
            "home":{"abbr":"USC","short":"USC"}}


class Reports(unittest.TestCase):
    def test_read_public_view_and_resolve(self):
        src = C.parse(sample(),"B10","ncaab",NOW)
        self.assertEqual(src[0]["published"],"2026-12-30T01:00:00+00:00")
        g = game()
        data = {"8":[{"team":"USC","player":"Sam Two","status":"Out"},
                     {"team":"USC","player":"Alex One","status":"Probable"},
                     {"team":"USC","player":"Other","status":"Questionable"}]}
        C.merge([g],data,src,"ncaab",NOW)
        self.assertEqual([(p["player"],p["status"]) for p in data["8"]],
                         [("Other","Questionable"),("Chris Doe","Doubtful"),("Alex One Jr.","Out")])
        self.assertEqual(data["8"][1]["position"],"QB")
        self.assertIn(("USC","samtwo"),g["_reported"])
        self.assertEqual(g["conference_report"]["label"],"Big Ten · Initial")

    def test_newer_out_beats_an_older_report(self):
        src = C.parse(sample(),"B10","ncaab",NOW)
        def left(date, **more):
            data = {"8":[{"team":"USC","player":"Sam Two","status":"Out","date":date,**more}]}
            C.merge([game()],data,src,"ncaab",NOW)
            return [p["status"] for p in data["8"] if p["player"]=="Sam Two"]
        newer = "2026-12-30T12:00:00+00:00"
        self.assertEqual(left(newer),["Out"])
        self.assertEqual(left("2026-12-28T12:00:00+00:00"),[])
        self.assertEqual(left(newer,source_checks=[{"checked_at":newer}]),[],"the time we looked is not news")

    def test_bad_data_and_no_match(self):
        for extra in [dict(ReportType="Report Pending"),dict(publishDate="2027-01-01"),
                      dict(publishDate="2026-12-20"),dict(games=[]),dict(conferenceTimeZone="?")]:
            self.assertEqual(C.parse(sample(**extra),"B10","ncaab",NOW),[])
        good = C.parse(sample(),"B10","ncaab",NOW)
        for g,src in [(game(),good*2),({**game(),"start":NOW+timedelta(days=1)},good),
                      ({**game(),"home":{"abbr":"UT"}},good),(game(),[])]:
            data = {}
            C.merge([g],data,src,"ncaab",NOW)
            self.assertEqual(data,{})

    def test_fallback_expires(self):
        def fetch(conf,sport):
            return sample() if conf=="B10" else {}
        def outage(*args):
            raise TimeoutError
        cache = {}
        self.assertEqual(len(C.refresh(cache,"ncaab",NOW,fetch)),1)
        self.assertEqual(len(C.refresh(cache,"ncaab",NOW+timedelta(minutes=10),outage)),1)
        self.assertFalse(C.refresh(cache,"ncaab",NOW+timedelta(minutes=31),outage))


if __name__=="__main__":
    unittest.main()
