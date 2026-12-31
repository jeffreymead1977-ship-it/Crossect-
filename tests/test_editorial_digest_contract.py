import copy,importlib.util,json,sys,tempfile,unittest
from datetime import datetime,timedelta,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
spec=importlib.util.spec_from_file_location("editorial",ROOT/"scripts/editorial-digest.py")
ed=importlib.util.module_from_spec(spec);spec.loader.exec_module(ed)
class Contract(unittest.TestCase):
 def setUp(self):
  self.ref=datetime.now(timezone.utc)
  families=["BBC","ABC Australia","ABC News US","CBC","NPR","France 24","The Guardian","Al Jazeera","Fox News","CNA","TechCrunch","Philstar"]
  self.records={};self.stories=[]
  for n in range(15):
   entries=[]
   for j in range(3):
    fam=families[(3*n+j)%len(families)];ident=f"{n:02d}{j}"
    url="https://"+ed.DOMAINS[fam][0]+f"/news/event-{n}-{j}"
    self.records[ident]={"id":ident,"family":fam,"source":fam,"url":url,"title":f"Source report {n} version {j}","excerpt":f"Different independently sourced report {j} on event {n}","publishedAt":self.ref.isoformat(),"imageUrl":""}
    entries.append({"id":ident,"coverageRole":"core","eventEvidence":f"independently sourced report {j} on event {n}","eventConnection":"Reports the same underlying event.","reportingOrigin":ed.independent_family(fam),"preview":f"A concise independent report about important event {n}.","rating":{"alignment":"Unknown/Mixed","confidence":"low","reliability":"medium","alignmentBasis":"Limited evidence in the public excerpt","reliabilityBasis":"Attributed report; cannot independently verify full context"}})
   self.stories.append({"section":ed.SECTIONS[0] if n<9 else ed.SECTIONS[1] if n<13 else ed.SECTIONS[4],"headline":f"Neutral editorial coverage of event {n}","summary":"The reporting describes a significant development in the ongoing event. Independent outlets reported the development and gave their respective context.","event":f"event {n}","eventAnchors":[f"event {n}","report"],"articles":entries})
  self.payload={"feed_sha256":"example","regionalReview":{"Australia":"Four important Australian stories with independent reports.","Philippines":"No additional corroborated Philippine candidate in fixture.","topicConcentration":"All stories cover distinct events in this fixture."},"stories":self.stories}
 def build(self,p=None):
  return ed.build(p or self.payload,"example",self.ref,self.records)
 def test_valid_full_edition(self):
  digest,report=self.build();self.assertEqual(report["stories"],15);self.assertEqual(report["links"],45);self.assertEqual(report["sourceFamilies"],12)
  self.assertEqual(ed.verify_digest(digest,self.ref),report)
 def test_fails_single_source_and_invented_id(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"]=p["stories"][0]["articles"][:1]
  with self.assertRaises(ValueError):self.build(p)
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"][0]["id"]="invented"
  with self.assertRaises(ValueError):self.build(p)
 def test_fails_copied_headline(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["headline"]=self.records["000"]["title"]
  with self.assertRaises(ValueError):self.build(p)
 def test_fails_duplicate_source(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"][1]=p["stories"][0]["articles"][0]
  with self.assertRaises(ValueError):self.build(p)
 def test_fails_stale_article(self):
  self.records["000"]["publishedAt"]=(self.ref-timedelta(days=4)).isoformat()
  with self.assertRaises(ValueError):self.build()
 def test_fails_old_selection_and_edition_counts(self):
  p=copy.deepcopy(self.payload);p["feed_sha256"]="stale"
  with self.assertRaises(ValueError):self.build(p)
  p=copy.deepcopy(self.payload);p["stories"]=p["stories"][:12]
  with self.assertRaises(ValueError):self.build(p)
 def test_same_parent_publisher_counts_once(self):
  self.assertEqual(ed.independent_family("France 24"),ed.independent_family("RFI"))
 def test_core_and_context_are_different(self):
  p=copy.deepcopy(self.payload)
  for entry in p["stories"][0]["articles"][1:]:entry["coverageRole"]="context"
  with self.assertRaisesRegex(ValueError,"two independent core"):self.build(p)
 def test_background_source_does_not_corroborate_event(self):
  p=copy.deepcopy(self.payload)
  p["stories"][0]["eventAnchors"]=["Kashmir","avalanche"]
  for j in range(3):
   a=self.records[f"00{j}"]
   a["title"]="Heavy snowfall in Kashmir"
   a["excerpt"]="Heavy winter snowfall affects roads across Kashmir."
   p["stories"][0]["articles"][j]["eventEvidence"]="Heavy winter snowfall affects roads across Kashmir"
  with self.assertRaisesRegex(ValueError,"does not support both"):self.build(p)
 def test_duplicate_wire_reporting_rejected(self):
  p=copy.deepcopy(self.payload)
  for entry in p["stories"][0]["articles"][:2]:entry["reportingOrigin"]="Reuters"
  with self.assertRaisesRegex(ValueError,"Duplicate or missing reporting origin"):self.build(p)
 def test_abc_article_end_wire_credit_not_photo_or_generic_footer(self):
  share='<footer><div class="ShareUtility_container" data-component="ShareUtility">Share</div></footer>'
  genuine='<p>Last body paragraph.</p><p class="paragraph_paragraph___QITb"><strong>Reuters</strong></p></div>'+share
  self.assertEqual(ed.abc_end_credit(genuine),"Reuters")
  for other in ('<figure><figcaption>Reuters: Photo credit</figcaption></figure></div>'+share,
                '<p>Reuters said the president spoke.</p></div>'+share,
                '<p><strong>Reuters</strong></p></div><footer><div>Generic site copyright</div></footer>',
                '<p><strong>Reuters</strong></p><p>More original reporting.</p></div>'+share):
   self.assertIsNone(ed.abc_end_credit(other))
 def test_wire_citation_is_review_hint_not_whole_article_credit(self):
  article='<p>The pilot reported a threat, <a href="https://apnews.com/article/example">according</a> to the Associated Press.</p><p>The airline confirmed the outcome.</p>'
  self.assertEqual(ed.cited_wires(article),["Associated Press"])
  self.assertIsNone(ed.abc_end_credit(article))
  self.assertEqual(ed.cited_wires('<figure><figcaption>AP Photo</figcaption></figure><p>Reuters has a bureau here.</p>'),[])
 def test_shared_philstar_parent(self):
  self.assertEqual(ed.independent_family("Philstar"),ed.independent_family("BusinessWorld"))
 def test_real_regional_fixture_rejects_shared_parent(self):
  p=copy.deepcopy(self.payload)
  rows=[("Philstar","Trade deficit widens to $6.9 billion in November","The country recorded a wider trade deficit in November compared to a year ago."),
        ("BusinessWorld","Philippine trade deficit balloons in November","Higher imports contributed to the widening of the trade deficit in November.")]
  for j,(family,title,excerpt) in enumerate(rows):
   ident=f"00{j}";self.records[ident].update(family=family,source=family,url="https://"+ed.DOMAINS[family][0]+f"/business/{ident}",title=title,excerpt=excerpt)
   p["stories"][0]["articles"][j].update(eventEvidence="trade deficit in November",reportingOrigin=ed.independent_family(family))
  p["stories"][0].update(eventAnchors=["trade deficit","November"],headline="Philippines reports a wider November goods deficit",articles=p["stories"][0]["articles"][:2])
  with self.assertRaisesRegex(ValueError,"independent outlet families"):self.build(p)
 def test_gma_feed_english_fresh_unique_and_host_bound(self):
  base="https://www.gmanetwork.com/news/topstories/nation/12345/example/story/"
  def row(url,age=1):return {"source":"GMA News","url":url,"title":"Philippine authorities announce investigation","summary":"Fresh news report on the investigation.","pubDate":(self.ref-timedelta(hours=age)).isoformat()}
  rows=[row(base),row(base+"?utm_source=rss"),row(base.replace("gmanetwork.com","gmanetwork.com.fake.example")),row(base.replace("topstories/nation","balitambayan/balita")),row(base.replace("12345","12346"),50)]
  with tempfile.TemporaryDirectory() as d:
   feed=Path(d)/"feed.json";feed.write_text(json.dumps({"fetchedAt":self.ref.isoformat(),"items":rows}));_,_,records=ed.read_pool(feed)
  self.assertEqual(len(records),1);record=next(iter(records.values()));self.assertEqual(record["family"],"GMA News");self.assertTrue(record["fresh24h"])
  self.assertEqual(ed.independent_family("GMA News"),"GMA News");self.assertNotEqual(ed.independent_family("GMA News"),ed.independent_family("Philstar"))
 def test_gma_philstar_same_event_with_attributed_claim(self):
  p=copy.deepcopy(self.payload)
  rows=[("GMA News","PNP probes perjury, obstruction of justice in Basti Roque's death","Police say the investigation examines possible perjury and obstruction of justice.","Joviland Rita"),
        ("Philstar","Basti Roque death: PNP eyes perjury, obstruction raps","Police said possible perjury and obstruction of justice are under investigation.","Philstar staff")]
  for j,(family,title,excerpt,author) in enumerate(rows):
   ident=f"00{j}";self.records[ident].update(family=family,source=family,url="https://"+ed.DOMAINS[family][0]+f"/news/topstories/nation/{ident}",title=title,excerpt=excerpt,author=author)
   p["stories"][0]["articles"][j].update(eventEvidence="possible perjury and obstruction of justice",reportingOrigin=ed.independent_family(family),eventConnection="Separate report of the police investigation; the allegation itself is not independently proven.",preview="The outlet reports that police are examining suspected offences.")
  p["stories"][0].update(section=ed.SECTIONS[3],eventAnchors=["Basti Roque","perjury"],headline="Police investigate possible offences in Basti Roque case",summary="Police say they are investigating possible perjury and obstruction following the death of Basti Roque. The two outlets report the police account; the suspected offences have not been independently established.",articles=p["stories"][0]["articles"][:2])
  digest,report=self.build(p);self.assertEqual(report["links"],44)
  gma=next(l for sec in digest["sections"] for story in sec["stories"] for l in story["links"] if l["sourceFamily"]=="GMA News")
  self.assertEqual(gma["outlet"],"GMA News");self.assertEqual(gma["alignment"],"Unknown/Mixed")
  for entry in p["stories"][0]["articles"]:entry["reportingOrigin"]="Reuters"
  with self.assertRaisesRegex(ValueError,"Duplicate or missing reporting origin"):self.build(p)
 def test_prior_same_day_requires_new_core_and_explanation(self):
  old,_=self.build()
  p=copy.deepcopy(self.payload);p["priorEditionGeneratedAt"]=old["generatedAt"]
  with self.assertRaisesRegex(ValueError,"material development"):ed.build(p,"example",self.ref,self.records,old)
  for row in p["stories"]:row["materialDevelopment"]="New details reported in a subsequent edition."
  with self.assertRaisesRegex(ValueError,"newly published core"):ed.build(p,"example",self.ref,self.records,old)
 def test_rejects_invented_excerpt(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"][0]["eventEvidence"]="Absolutely invented source evidence"
  with self.assertRaisesRegex(ValueError,"short exact phrase"):self.build(p)
 def test_fails_invalid_article_rating(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"][0]["rating"]["alignment"]="Official"
  with self.assertRaises(ValueError):self.build(p)
 def test_fails_ineligible_host(self):
  self.records["000"]["url"]="https://unrelated.example/news"
  with self.assertRaises(ValueError):self.build()
if __name__=="__main__": unittest.main()
