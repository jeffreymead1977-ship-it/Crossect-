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
    entries.append({"id":ident,"preview":f"A concise independent report about important event {n}.","rating":{"alignment":"Unknown/Mixed","confidence":"low","reliability":"medium","alignmentBasis":"Limited evidence in the public excerpt","reliabilityBasis":"Attributed report; cannot independently verify full context"}})
   self.stories.append({"section":ed.SECTIONS[0] if n<9 else ed.SECTIONS[1] if n<13 else ed.SECTIONS[4],"headline":f"Neutral editorial coverage of event {n}","summary":"The reporting describes a significant development in the ongoing event. Independent outlets reported the development and gave their respective context.","event":f"event {n}","articles":entries})
  self.payload={"feed_sha256":"example","stories":self.stories}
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
 def test_fails_invalid_article_rating(self):
  p=copy.deepcopy(self.payload);p["stories"][0]["articles"][0]["rating"]["alignment"]="Official"
  with self.assertRaises(ValueError):self.build(p)
 def test_fails_ineligible_host(self):
  self.records["000"]["url"]="https://unrelated.example/news"
  with self.assertRaises(ValueError):self.build()
if __name__=="__main__": unittest.main()
