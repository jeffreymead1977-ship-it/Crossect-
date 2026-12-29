"""Offline regression checks for the digest selector, without running publish."""
import ast
from collections import Counter
from datetime import datetime
from pathlib import Path
import re
import unittest
from urllib.parse import urlparse

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/create-test-digest.py"
TREE = ast.parse(SCRIPT.read_text())
NAMES = {"publication_time", "perspective_for_link", "story_outlets", "story_perspectives",
         "story_recency", "cluster_score", "is_commentary", "factual_news_rank",
         "select_balanced_stories", "headline_choice", "is_sports_item"}
BODY = [node for node in TREE.body
        if isinstance(node, ast.FunctionDef) and node.name in NAMES
        or isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "PERSPECTIVE_GROUPS" for t in node.targets)]
NS = dict(Counter=Counter, datetime=datetime, re=re, urlparse=urlparse)
exec(compile(ast.Module(body=BODY, type_ignores=[]), str(SCRIPT), "exec"), NS)

def story(label, bias, outlet=None, headline=None, reliability="medium"):
    return {"title": label, "links": [{"headline": headline or label, "source": outlet or label,
             "outlet": outlet or label, "sourceBias": bias, "bias": bias,
             "sourceReliability": reliability, "url": "https://example.org/" + label,
             "publishedAt": "2026-12-29T02:00:00+00:00"}]}

class EditorialBalance(unittest.TestCase):
    def test_symmetric_overrepresented_feed(self):
        for dominant, other in [("Right", "Left"), ("Left", "Right")]:
            candidates=[story("dominant"+str(i), dominant) for i in range(20)]
            candidates.extend(story("other"+str(i), other) for i in range(4))
            candidates.extend(story("center"+str(i), "Center") for i in range(4))
            selected=NS["select_balanced_stories"](candidates, 6)
            counts=Counter(next(iter(NS["story_perspectives"](s))) for s in selected)
            self.assertEqual(counts, {"left": 2, "center": 2, "right": 2})
    def test_genuine_mixed_story_before_single_source(self):
        mixed=story("mixed", "Center")
        mixed["links"]+=story("left","Left")["links"]+story("right","Right")["links"]
        self.assertEqual(NS["select_balanced_stories"]([story("single","Center"),mixed],1), [mixed])
    def test_no_fabricated_perspective(self):
        pool=[story("only"+str(i),"Center") for i in range(4)]
        self.assertTrue(all(NS["story_perspectives"](s)=={"center"} for s in NS["select_balanced_stories"](pool,3)))
    def test_source_rating_independent_of_article_rating(self):
        link=story("report","Center")["links"][0]
        link["bias"]="Right"
        self.assertEqual(NS["perspective_for_link"](link), "center")
    def test_headline_uses_reporting_not_loaded_partisan_quote(self):
        left=story("left", "Left", headline="Radical attack stuns the world")["links"][0]
        center=story("center", "Center", headline="Minister announces policy change")["links"][0]
        right=story("right", "Right", headline="Outrage as woke radicals slam policy")["links"][0]
        self.assertEqual(NS["headline_choice"]([left, right, center])[0], center["headline"])
        self.assertEqual(NS["headline_choice"]([right])[0], "right: "+right["headline"])
    def test_bad_dates_rejected(self):
        self.assertIsNone(NS["publication_time"]({"pubDate":"invalid"}))
        self.assertIsNone(NS["publication_time"]({"pubDate":"2026-12-29"}))
    def test_sport_slug_not_partisan_priority(self):
        self.assertTrue(NS["is_sports_item"]({"title":"Rising star Gibson just getting started","url":"https://www.abc.net.au/news/tahlia-gibson-tennis-ranking"}))

if __name__=="__main__":
    unittest.main()
