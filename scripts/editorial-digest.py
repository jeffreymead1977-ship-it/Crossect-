#!/usr/bin/env python3
"""Ground-News-style editor: read a fresh feed, validate a cited editorial slate,
and atomically publish the JSON candidate. No model calls or arbitrary URLs here."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import urllib.request
import urllib.error
from concurrent.futures import ThreadPoolExecutor
import tempfile
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from zoneinfo import ZoneInfo
from link_metadata import enrich_link_metadata

ROOT=Path(__file__).resolve().parents[1]
DIGESTS=ROOT/"docs/data/digests"
PERTH=ZoneInfo("Australia/Perth")
ALIGNMENTS={"Left","Lean Left","Center","Lean Right","Right","Unknown/Mixed","Company"}
LEVELS={"high","medium","low"}
SECTIONS=("World / US / Geopolitics","Australia","Business / Finance","Asia Pacific","Technology / Science / Aviation")
PUBLICATION_METHOD="crossect-ground-news-editorial-v2"
LEGACY_METHOD="crossect-ground-news-editorial-v1"
CORE_RE=re.compile(r"\b(?:nfl|nba|mlb|nhl|wwe|ufc|afl|rugby|soccer|tennis|wrestling|tag team|football|cricket|premier league)\b",re.I)
# These reliable free-to-read providers have current public RSS. Subscription
# articles and unsupported domains are not used just to manufacture balance.
FAMILY_RULES={
 "ABC Australia":"ABC Australia", "ABC Australia National":"ABC Australia", "SBS Australia":"SBS", "7NEWS":"7NEWS", "ABC News US":"ABC News US","ABC News US International":"ABC News US",
 "BBC World":"BBC", "Al Jazeera":"Al Jazeera", "Fox News":"Fox News",
 "New York Post":"New York Post", "Washington Examiner":"Washington Examiner",
 "Washington Times":"Washington Times", "Breitbart":"Breitbart","Daily Wire":"Daily Wire",
 "The Guardian Australia":"The Guardian","The Guardian World":"The Guardian",
 "The Guardian Business":"The Guardian","The Guardian Technology":"The Guardian",
 "NPR News":"NPR","NPR World":"NPR","France 24":"France 24","RFI English":"RFI",
 "CBC World":"CBC","Sky News World":"Sky News","CNA Latest":"CNA","Philstar":"Philstar", "Philstar Business":"Philstar", "Interaksyon":"Philstar", "BusinessWorld":"BusinessWorld",
 "GMA News":"GMA News", "Rappler World":"Rappler", "Rappler Latest":"Rappler", "Rappler Business":"Rappler","Philippine Daily Inquirer":"Philippine Daily Inquirer",
 "CNBC Top News":"CNBC","CNBC World News":"CNBC","TechCrunch":"TechCrunch",
 "The Verge":"The Verge","Ars Technica":"Ars Technica","The Drive":"The Drive",
 "ScienceDaily":"ScienceDaily","CNN Top Stories":"CNN"
}
DOMAINS={
 "ABC Australia":("abc.net.au",),"SBS":("sbs.com.au",),"7NEWS":("7news.com.au",),"ABC News US":("abcnews.go.com","abcnews.com"),
 "BBC":("bbc.com","bbc.co.uk"),"Al Jazeera":("aljazeera.com",),"Fox News":("foxnews.com",),
 "New York Post":("nypost.com",),"Washington Examiner":("washingtonexaminer.com",),
 "Washington Times":("washingtontimes.com",),"Breitbart":("breitbart.com",),"Daily Wire":("dailywire.com",),
 "The Guardian":("theguardian.com",),"NPR":("npr.org",),"France 24":("france24.com",),
 "RFI":("rfi.fr",),"CBC":("cbc.ca",),"Sky News":("news.sky.com",),"CNA":("channelnewsasia.com",),
 "GMA News":("gmanetwork.com",),"Philstar":("philstar.com",),"BusinessWorld":("bworldonline.com",),"Rappler":("rappler.com",),"Philippine Daily Inquirer":("inquirer.net",),
 "CNBC":("cnbc.com",),"TechCrunch":("techcrunch.com",),"The Verge":("theverge.com",),
 "Ars Technica":("arstechnica.com",),"The Drive":("thedrive.com",),"ScienceDaily":("sciencedaily.com",),
 "CNN":("cnn.com",)
}

def clean(value,limit=700):
 return re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",html.unescape(str(value or "")))).strip()[:limit]

def dt(value):
 try:
  d=datetime.fromisoformat(str(value).replace("Z","+00:00"))
  return d if d.tzinfo else None
 except (TypeError,ValueError): return None

def canonical(url):
 p=urlsplit(url)
 q=urlencode([(k,v) for k,v in parse_qsl(p.query,keep_blank_values=True) if not re.match(r"^(utm_|fbclid|gclid|mc_|at_)",k,re.I)])
 return urlunsplit(("https",(p.hostname or "").lower().removeprefix("www."),p.path.rstrip("/"),q,""))

def independent_family(family):
 if family in {"France 24","RFI"}: return "France Médias Monde"
 if family in {"Philstar","BusinessWorld"}: return "Philstar Media Group"
 return family

def host_matches(url,family):
 try:
  p=urlsplit(url)
  return p.scheme in ("http","https") and not p.username and not p.password and any(
    p.hostname==h or p.hostname.endswith("."+h) for h in DOMAINS.get(family,()))
 except (ValueError,TypeError,AttributeError): return False

def is_noise(title,url):
 slug=urlsplit(url).path
 return bool(CORE_RE.search(title) or re.search(r"[-/](?:sports?|tennis|wrestling|football|soccer|cricket|rugby|afl|nba|nfl|mlb|nhl|wwe|ufc)(?:[-/]|$)",slug,re.I)
  or re.search(r"/(?:opinion|commentisfree|editorials?|letters|shopping|deals|coupons)(?:/|$)",slug,re.I)
  or re.search(r"\b(?:promo code|best deals|horoscope|wordle|sports betting)\b",title,re.I))

def read_pool(feed,live=False):
 raw=feed.read_bytes(); data=json.loads(raw); ref=dt(data.get("fetchedAt"))
 if not ref: raise ValueError("Feed lacks a verified fetch timestamp")
 now=datetime.now(timezone.utc)
 if live and (not -timedelta(minutes=10)<=now-ref<=timedelta(hours=4) or ref.astimezone(PERTH).date()!=now.astimezone(PERTH).date()):
  raise ValueError("Feed is stale or not from today's edition")
 records={}; seen=set()
 for item in data.get("items",[]):
  family=FAMILY_RULES.get(item.get("source")); url=str(item.get("url") or ""); title=clean(item.get("title"),240); excerpt=clean(item.get("summary"),500); published=dt(item.get("pubDate"))
  if not family or not host_matches(url,family) or not title or not excerpt or not published or not -timedelta(minutes=15)<=ref-published<=timedelta(hours=48) or is_noise(title,url): continue
  # GMA general news RSS also carries Filipino-language Balitambayan.
  # The English editorial pool uses only its known English topstories section.
  if family=="GMA News" and not urlsplit(url).path.startswith("/news/topstories/"): continue
  norm=canonical(url)
  if norm in seen: continue
  seen.add(norm); ident=hashlib.sha256(norm.encode()).hexdigest()[:12]
  if ident in records: raise ValueError("Candidate ID collision")
  records[ident]={"id":ident,"family":family,"source":item["source"],"url":url,
    "title":title,"excerpt":excerpt,"publishedAt":published.isoformat(),
    "fresh24h":ref-published<=timedelta(hours=24),"author":clean(item.get("author"),160),"imageUrl":str(item.get("imageUrl") or "")}
 return hashlib.sha256(raw).hexdigest(),ref,records

def catalog(records):
 groups=defaultdict(list)
 for a in records.values(): groups[a["family"]].append(a)
 # Return only the newest 22 titles per family. Search still covers entire pool.
 return {fam:[{k:a[k] for k in ("id","title","fresh24h")} for a in sorted(arr,key=lambda a:a["publishedAt"],reverse=True)[:22]] for fam,arr in sorted(groups.items())}

def search_pool(records,words):
 terms=[w.lower() for w in words.split() if w];return [{k:a[k] for k in ("id","family","title","excerpt","fresh24h")} for a in records.values() if all(w in (a["title"]+" "+a["excerpt"]).lower() for w in terms)][:80]

def check_access(a):
    class SafeRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            if not host_matches(newurl,a["family"]):
                raise ValueError("Cross-publisher redirect")
            return super().redirect_request(req,fp,code,msg,headers,newurl)
    try:
        request=urllib.request.Request(a["url"],headers={"User-Agent":"Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"})
        with urllib.request.build_opener(SafeRedirect()).open(request,timeout=10) as resp:
            body=resp.read(1500000).decode("utf-8","replace")
            if not host_matches(resp.url,a["family"]): raise ValueError("Unexpected destination")
            if re.search(r'"isAccessibleForFree"\s*:\s*(?:false|"false")|<meta[^>]+(?:name|property)=["\'](?:article:paid|paywall)["\'][^>]+content=["\'](?:true|yes|paid)',body,re.I):
                return {"id":a["id"],"state":"paywall","reason":"Publisher metadata marks article as paid"}
            if resp.status!=200 or len(body)<1500:
                return {"id":a["id"],"state":"unverified","reason":"No readable anonymous page"}
            # Match a few nontrivial words from the real source headline in visible text,
            # without calling RSS snippets proof of full access.
            words={w.lower() for w in re.findall(r"[A-Za-z]{5,}",a["title"])}
            plain=clean(body,1000000).lower()
            if words and sum(w in plain for w in words)<min(2,len(words)):
                return {"id":a["id"],"state":"unverified","reason":"Headline not found in anonymous page"}
            if re.search(r"subscribe to continue reading|this article is for subscribers only|sign in to read the full article",plain,re.I):
                return {"id":a["id"],"state":"paywall","reason":"Explicit subscription gate"}
            authors=[]
            for tag in re.findall(r"<meta\b[^>]+>",body,re.I):
                key=re.search(r"(?:name|property)=[\"'](?:author|article:author)[\"']",tag,re.I)
                value=re.search(r"content=[\"']([^\"']+)[\"']",tag,re.I)
                if key and value:authors.append(value[1])
            # SBS gives the article's syndication credit in a dedicated
            # source paragraph (not its image credit). Also accept explicit
            # Article author metadata, never arbitrary body mentions.
            if a["family"]=="SBS":
                for tag in re.findall(r'<p\b[^>]*\b(?:id|data-testid)=["\']source["\'][^>]*>.*?</p>',body,re.I|re.S):
                    authors.append(clean(tag,200))
            for author in re.findall(r'"author"\s*:\s*\{[^{}]{0,300}?"name"\s*:\s*"([^"]+)"',body,re.I):
                authors.append(author)
            abc_wire=abc_end_credit(body) if a["family"]=="ABC Australia" else None
            if abc_wire: authors.append(abc_wire)
            author_wires={w for author in authors if (w:=wire_origin(author))}
            return {"id":a["id"],"state":"screened","reason":"Anonymous HTTP 200, headline evidence, no explicit paywall marker","bylineWire":next(iter(author_wires)) if len(author_wires)==1 else None,"citedWires":cited_wires(body)}
    except urllib.error.HTTPError as e:
        # France Médias Monde publicly provides its RFI and France 24 journalism
        # free of charge; its sites block automated fetching. Use their public
        # RSS evidence, and clearly distinguish this from article-level verification.
        if e.code==403 and a["family"] in {"France 24","RFI"}:
            return {"id":a["id"],"state":"public-feed","reason":"Free public-service publisher; article crawler blocked, public RSS used (page access unverified)"}
        return {"id":a["id"],"state":"unverified","reason":str(e)[:150]}
    except (OSError,ValueError,urllib.error.URLError) as e:
        return {"id":a["id"],"state":"unverified","reason":str(e)[:150]}

def screen_access(articles):
    with ThreadPoolExecutor(max_workers=12) as executor:
        return list(executor.map(check_access,articles))


WIRE_ORIGINS=("Reuters","Associated Press","Australian Associated Press","AFP")
def wire_origin(author):
 text=clean(author,200).lower()
 for pattern,wire in ((r"\breuters\b","Reuters"),(r"\baustralian associated press\b|\baap\b","Australian Associated Press"),(r"\bassociated press\b|^ap$","Associated Press"),(r"\bagence france-presse\b|\bafp\b","AFP")):
  if re.search(pattern,text): return wire
 return None

def abc_end_credit(body):
 # ABC News AU places a standalone wire credit in the last article paragraph
 # directly before the ShareUtility footer. Do not use picture captions,
 # in-body references or the site's generic copyright/footer text as bylines.
 pattern=r'<p\b[^>]*>\s*(?:<strong\b[^>]*>\s*)?(Reuters|Associated Press|Australian Associated Press|AAP|AFP|Agence France-Presse|AP)\s*(?:</strong>\s*)?</p>\s*(?:</div>\s*){1,4}<footer\b[^>]*>\s*<div\b[^>]*data-component=["\']ShareUtility["\']'
 origins={wire_origin(m.group(1)) for m in re.finditer(pattern,body,re.I)}
 return next(iter(origins)) if len(origins)==1 else None

def cited_wires(body):
 # A report can cite a wire for one claim while supplying original reporting
 # elsewhere. Return review hints, NOT a syndicated-byline verdict.
 pattern=r"\b(?:according to|as reported by|reported by|told)\s+(?:the\s+)?(Reuters|Associated Press|Australian Associated Press|Agence France-Presse|AAP|AFP|AP)\b"
 origins=set()
 for paragraph in re.findall(r'<p\b[^>]*>(.*?)</p>',body,re.I|re.S):
  for match in re.finditer(pattern,clean(paragraph,10000),re.I):
   origins.add(wire_origin(match.group(1)))
 return sorted(x for x in origins if x)

def tokens(value):
 return re.findall(r"[a-z0-9]+",clean(value,1000).lower())

def contains_phrase(text,phrase):
 p=tokens(phrase);t=tokens(text)
 return bool(p) and any(t[i:i+len(p)]==p for i in range(len(t)-len(p)+1))

def validate_core(story):
 anchors=story.get("eventAnchors",[])
 if not isinstance(anchors,list) or len(anchors)!=2 or any(not isinstance(a,str) or not 1<=len(tokens(a))<=4 or len(a)<3 for a in anchors) or set(tokens(anchors[0]))<=set(tokens(anchors[1])) or set(tokens(anchors[1]))<=set(tokens(anchors[0])):
  raise ValueError("Two distinct, specific event anchors required: "+story["title"])
 core=[l for l in story["links"] if l.get("coverageRole")=="core"]
 if len(core)<2 or len({independent_family(l["sourceFamily"]) for l in core})<2:
  raise ValueError("Need two independent core reports of the actual event: "+story["title"])
 origins=[l.get("reportingOrigin") for l in core]
 if not all(origins) or len(set(origins))!=len(origins):
  raise ValueError("Duplicate or missing reporting origin among core reports: "+story["title"])
 for l in story["links"]:
  if l.get("coverageRole") not in {"core","context"} or not l.get("eventEvidence") or not l.get("eventConnection"):
   raise ValueError("Missing per-link event evidence: "+l["headline"])
  if l["coverageRole"]=="core" and not any(contains_phrase(l["eventEvidence"],a) for a in anchors):
   raise ValueError("Core evidence lacks a specific event anchor: "+l["headline"])

def previous_published():
 # The remote-tracking branch represents the last successfully pushed edition,
 # not a new candidate overwriting the same dated working-tree file.
 try:
  raw=subprocess.check_output(["git","show","origin/main:docs/data/digests/today-expanded.json"],cwd=ROOT,stderr=subprocess.DEVNULL)
  return json.loads(raw)
 except (OSError,subprocess.CalledProcessError,ValueError): return None

def prior_catalog(prior):
 if not prior:return None
 return {"date":prior.get("date"),"generatedAt":prior.get("generatedAt"),"feedFetchedAt":prior.get("feedFetchedAt"),
         "stories":[{"event":s.get("eventKey"),"headline":s.get("title"),"summary":s.get("summary"),"links":[{"url":l.get("url"),"publishedAt":l.get("publishedAt")} for l in s.get("links",[])]}
          for sec in prior.get("sections",[]) for s in sec.get("stories",[])]}

def repeat_matches(story,prior):
 if not prior:return []
 urls={canonical(l["url"]) for l in story["links"]}
 w=set(tokens(story["title"]))
 results=[]
 for sec in prior.get("sections",[]):
  for old in sec.get("stories",[]):
   ow=set(tokens(old.get("title",""))); sim=len(w&ow)/max(1,len(w|ow))
   if story.get("eventKey")==old.get("eventKey") or urls&{canonical(l["url"]) for l in old.get("links",[])} or sim>=.45:
    results.append(old)
 return results

def verify_developments(digest,prior):
 if not prior:return
 if digest.get("priorEditionGeneratedAt")!=prior.get("generatedAt"):
  raise ValueError("Prior published edition changed; reload prior catalog before selecting")
 cutoff=dt(prior.get("feedFetchedAt")) or dt(prior.get("generatedAt"))
 if not cutoff:raise ValueError("Prior published digest lacks timestamp")
 for sec in digest["sections"]:
  for s in sec["stories"]:
   if not repeat_matches(s,prior):continue
   if len(clean(s.get("materialDevelopment"),250))<30:
    raise ValueError("Recurring event needs an explicit material development: "+s["title"])
   if not any(l.get("coverageRole")=="core" and dt(l.get("publishedAt")) and dt(l["publishedAt"])>cutoff for l in s["links"]):
    raise ValueError("Recurring event needs newly published core reporting after prior feed: "+s["title"])

def extract_summary_count(s):
 return len([x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])",s) if x.strip()])

def verify_digest(digest,ref,require_current=True):
 method=digest.get("editorialMethod")
 if method not in {PUBLICATION_METHOD,LEGACY_METHOD}: raise ValueError("Not a verified editorial digest")
 sections=digest.get("sections",[]); stories=[s for sec in sections for s in sec["stories"]]; links=[l for s in stories for l in s["links"]]
 counts={sec["name"]:len(sec["stories"]) for sec in sections}
 if not 15<=len(stories)<=18 or not 40<=len(links)<=55:
  raise ValueError(f"Expected 15–18 stories and 40–55 links, received {len(stories)} / {len(links)}")
 if any(n not in SECTIONS for n in counts) or len(counts)!=len(sections): raise ValueError("Unknown or duplicate section")
 if counts.get("Australia",0)>5 or counts.get("Australia",0)/len(stories)>.35 or counts.get("Asia Pacific",0)>3 or counts.get("World / US / Geopolitics",0)<max([v for k,v in counts.items() if k!="World / US / Geopolitics"] or [0]):
  raise ValueError(f"Unbalanced geographic mix: {counts}")
 if len({canonical(l["url"]) for l in links})!=len(links): raise ValueError("Duplicate article URL")
 events=[s.get("eventKey") for s in stories]
 if not all(events) or len(events)!=len(set(events)): raise ValueError("Missing or duplicated event")
 if digest.get("accessScreenedAt") and any(not l.get("accessCheck") for l in links): raise ValueError("Missing link access evidence")
 families=Counter(independent_family(l["sourceFamily"]) for l in links)
 if len(families)<10 or max(families.values())/len(links)>.30:
  raise ValueError(f"Insufficient source diversity: {dict(families)}")
 fresh=0
 for s in stories:
  if not s.get("title") or s.get("titleMethod")!=method or s.get("summaryMethod")!=method or len(s["title"])>150 or len(s.get("summary",""))<60 or not 2<=extract_summary_count(s["summary"])<=4:
   raise ValueError(f"Invalid neutral headline or 2–4 sentence summary: {s.get('title')}")
  sl=s["links"]
  if any(s["title"].lower()==l["headline"].lower() for l in sl): raise ValueError("Copied publisher title")
  if not 2<=len(sl)<=4 or len({independent_family(l["sourceFamily"]) for l in sl})!=len(sl): raise ValueError(f"Source grouping requires 2–4 independent outlet families: {s['title']}")
  if method==PUBLICATION_METHOD: validate_core(s)
  recent=0
  for l in sl:
   pub=dt(l.get("publishedAt"))
   if not pub or not -timedelta(minutes=15)<=ref-pub<=timedelta(hours=48): raise ValueError("Stale or missing article timestamp")
   if ref-pub<=timedelta(hours=24): recent+=1;fresh+=1
   if not host_matches(l["url"],l["sourceFamily"]): raise ValueError("Publisher domain mismatch")
   if l.get("bias") not in ALIGNMENTS or l.get("confidence") not in LEVELS or l.get("reliability") not in LEVELS or not l.get("alignmentBasis") or not l.get("reliabilityBasis"): raise ValueError("Missing article rating metadata")
  if not recent: raise ValueError(f"Story has no recent source: {s['title']}")
  if method==PUBLICATION_METHOD and not any(l.get("coverageRole")=="core" and ref-dt(l["publishedAt"])<=timedelta(hours=24) for l in sl):raise ValueError("No recent core reporting: "+s["title"])
 if fresh/len(links)<.70: raise ValueError(f"Too few last-24h links: {fresh}/{len(links)}")
 return {"stories":len(stories),"links":len(links),"fresh24h":fresh,"sourceFamilies":len(families),"largestFamily":families.most_common(1)[0],"sections":counts}

def build(payload,sha,ref,records,prior=None):
 if payload.get("feed_sha256")!=sha: raise ValueError("Feed changed; take a fresh catalog")
 if not isinstance(payload.get("stories"),list): raise ValueError("Missing stories")
 sections=defaultdict(list); events=set()
 for row in payload["stories"]:
  section, title, summary, event=row["section"],clean(row["headline"],151),str(row["summary"]).strip(),clean(row["event"],180).lower()
  if section not in SECTIONS or not event or event in events: raise ValueError("Invalid section or duplicate event")
  events.add(event); refs=row["articles"]; links=[];anchors=row.get("eventAnchors",[])
  if not 2<=len(refs)<=4: raise ValueError("Each story needs 2–4 sources")
  for entry in refs:
   ident=entry["id"]
   if ident not in records: raise ValueError(f"Invented or ineligible candidate {ident}")
   a=records[ident]
   role=entry.get("coverageRole"); evidence=clean(entry.get("eventEvidence"),160); connection=clean(entry.get("eventConnection"),200)
   if role not in {"core","context"} or not 3<=len(tokens(evidence))<=12 or not connection or not contains_phrase(a["title"]+" "+a["excerpt"],evidence):
    raise ValueError("Event evidence must be a short exact phrase in this source title/excerpt: "+ident)
   if role=="core" and (len(anchors)!=2 or not all(contains_phrase(a["title"]+" "+a["excerpt"],anchor) for anchor in anchors)):
    raise ValueError("Core report does not support both event anchors: "+ident)
   reported=entry.get("reportingOrigin")
   known=wire_origin(a.get("author","")) or wire_origin(a["excerpt"][:140])
   allowed={independent_family(a["family"]),*WIRE_ORIGINS}
   if reported not in allowed or (known and reported!=known):
    raise ValueError("Invalid or conflicting reporting origin: "+ident+" ("+str(known)+")")
   preview=clean(entry.get("preview"),221)
   if not 20<=len(preview)<=220 or preview.lower()==a["excerpt"].lower():
    raise ValueError(f"Write a concise paraphrased source preview for {ident}")
   note=entry.get("rating",{})
   # Per-article judgement, separate from source prior. No invented certainty.
   if note.get("alignment") not in ALIGNMENTS or note.get("confidence") not in LEVELS or note.get("reliability") not in LEVELS or not clean(note.get("alignmentBasis"),240) or not clean(note.get("reliabilityBasis"),240):
    raise ValueError(f"Missing or invalid rating for {ident}")
   link=enrich_link_metadata({"source":a["source"],"sourceFamily":a["family"],"outlet":"Interaksyon" if a["source"]=="Interaksyon" else a["family"],"url":a["url"],
                              "headline":a["title"],"excerpt":preview,"publishedAt":a["publishedAt"]})
   link.update(coverageRole=role,eventEvidence=evidence,eventConnection=connection,reportingOrigin=reported,bias=note["alignment"],alignment=note["alignment"],confidence=note["confidence"],
    reliability=note["reliability"],alignmentBasis=clean(note["alignmentBasis"],240),
    reliabilityBasis=clean(note["reliabilityBasis"],240),ratingMethod="editorial-article-evidence-v1")
   if a["imageUrl"].startswith(("https://","http://")):
    link["imageUrl"]=a["imageUrl"]; link["imageAlt"]=a["title"]
   links.append(link)
  # Reject direct copying of partisan source headline, regardless of political direction.
  if any(title.lower()==l["headline"].lower() for l in links): raise ValueError(f"Write a Crossect headline, not a copied outlet headline: {title}")
  sections[section].append({"title":title,"summary":summary,"links":links,"eventKey":event,"eventAnchors":anchors,"materialDevelopment":clean(row.get("materialDevelopment"),250),
                           "titleMethod":PUBLICATION_METHOD,"summaryMethod":PUBLICATION_METHOD})
 local=ref.astimezone(PERTH);day=local.date().isoformat()
 digest={"id":day+"-expanded","date":day,"title":"Daily Source Digest",
  "generatedAt":datetime.now(PERTH).isoformat(),"updatedAt":datetime.now(PERTH).isoformat(),
  "note":"Neutral editorial summaries; compare independently sourced coverage. Article ratings are estimates based on available reporting, not definitive judgments.",
  "editorialMethod":PUBLICATION_METHOD,"feedFetchedAt":ref.isoformat(),"feedSha256":sha,
  "priorEditionGeneratedAt":payload.get("priorEditionGeneratedAt"),"regionalReview":payload.get("regionalReview"),
  "sections":[{"name":name,"stories":sections[name]} for name in SECTIONS if sections[name]]}
 report=verify_digest(digest,ref)
 review=digest.get("regionalReview")
 if not isinstance(review,dict) or any(len(clean(review.get(k),400))<20 for k in ("Australia","Philippines","topicConcentration")):raise ValueError("Record a specific regional discovery and topic concentration review")
 if prior:verify_developments(digest,prior)
 return digest,report

def atomically_write(path,digest):
 path.parent.mkdir(parents=True,exist_ok=True)
 fd,tmp=tempfile.mkstemp(prefix=".editorial-",suffix=".json",dir=path.parent)
 try:
  with os.fdopen(fd,"w",encoding="utf-8") as f:
   json.dump(digest,f,ensure_ascii=False,indent=2);f.write("\n");f.flush();os.fsync(f.fileno())
  if json.loads(Path(tmp).read_text())!=digest: raise ValueError("Readback mismatch")
  os.replace(tmp,path)
 finally:
  if os.path.exists(tmp):os.unlink(tmp)

def main():
 ap=argparse.ArgumentParser();ap.add_argument("action",choices=["preflight","catalog","search","detail","access","apply","verify","prior","regional"])
 ap.add_argument("--feed",type=Path,default=ROOT/"docs/data/feeds/morning.json")
 ap.add_argument("--output",type=Path,default=DIGESTS/"today-expanded.json")
 ap.add_argument("--check-prior",action="store_true")
 ap.add_argument("--query",default="");ap.add_argument("--ids",nargs="*",default=[])
 args=ap.parse_args()
 if args.action=="prior":
  print(json.dumps(prior_catalog(previous_published()),ensure_ascii=False));return
 if args.action=="verify":
  d=json.loads(args.output.read_text());ref=dt(d.get("feedFetchedAt"))
  if not ref:raise ValueError("Missing source timestamp")
  result=verify_digest(d,ref)
  if args.check_prior:
   if d.get("editorialMethod")!=PUBLICATION_METHOD:raise ValueError("New publication requires current editorial schema")
   prior=previous_published()
   if not prior:raise ValueError("Cannot verify previous published edition")
   verify_developments(d,prior)
  print(json.dumps(result));return
 live=args.output.resolve()==(DIGESTS/"today-expanded.json").resolve() and args.action=="apply"
 sha,ref,records=read_pool(args.feed,live or args.action=="preflight")
 if args.action=="preflight":
  families={independent_family(a["family"]) for a in records.values()}
  if len(records)<40 or len(families)<10:raise ValueError("Insufficient fresh sources; retain previous verified edition")
  print(f"Fresh editorial candidates: {len(records)} from {len(families)} independent families; feed SHA256 {sha}")
  print('{"wakeAgent": true}');return
 if args.action=="catalog":
  print(json.dumps({"feed_sha256":sha,"fetched_at":ref.isoformat(),"candidates":len(records),"sources":catalog(records)},ensure_ascii=False));return
 if args.action=="regional":
  regions={"Australia":{"ABC Australia","SBS","7NEWS","The Guardian"},"Philippines":{"GMA News","Philstar","Rappler","BusinessWorld","Philippine Daily Inquirer","CNA"}}
  regional={}
  for region,families in regions.items():
   regional[region]={}
   for family in sorted(families):
    matching=[a for a in records.values() if a["family"]==family and (family not in {"The Guardian","CNA"} or a["source"]=="The Guardian Australia" or re.search(r"\bphilippin|manila|filipin",a["title"]+" "+a["excerpt"],re.I))]
    regional[region][family]=[{f:a[f] for f in ("id","family","title","excerpt","fresh24h")} for a in sorted(matching,key=lambda a:a["publishedAt"],reverse=True)[:20]]
  print(json.dumps(regional,ensure_ascii=False));return
 if args.action=="search": print(json.dumps(search_pool(records,args.query),ensure_ascii=False));return
 if args.action=="detail":print(json.dumps([records[i] for i in args.ids],ensure_ascii=False));return
 if args.action=="access":print(json.dumps(screen_access([records[i] for i in args.ids]),ensure_ascii=False));return
 import sys
 payload=json.load(sys.stdin);prior=previous_published() if live else None
 if live and not prior:raise ValueError("Cannot verify prior published edition; keep the live edition")
 digest,report=build(payload,sha,ref,records,prior)
 if live:
  selected=[records[entry["id"]] for story in payload["stories"] for entry in story["articles"]]
  access=screen_access(selected)
  rejected=[a for a in access if a["state"] not in {"screened","public-feed"}]
  if rejected: raise ValueError(f"Anonymous link access not verified; replace these candidates: {json.dumps(rejected)}")
  access_by_url={records[a["id"]]["url"]:a for a in access}
  for section in digest["sections"]:
   for story in section["stories"]:
    for link in story["links"]:
     screened=access_by_url[link["url"]]
     if screened.get("bylineWire") and screened["bylineWire"]!=link["reportingOrigin"]:
      raise ValueError("Article byline identifies "+screened["bylineWire"]+"; correct reporting origin or choose a different report: "+link["headline"])
     link["accessCheck"]=screened["reason"]
     if screened.get("bylineWire"):link["wireByline"]=screened["bylineWire"]
     if screened.get("citedWires"):link["citedWires"]=screened["citedWires"]
  digest["accessScreenedAt"]=datetime.now(PERTH).isoformat()
 # Validate against the genuine prior digest before replacing the current edition.
 with tempfile.TemporaryDirectory() as tmp:
  candidate=Path(tmp)/"candidate.json";candidate.write_text(json.dumps(digest))
  subprocess.run(["node",str(ROOT/"scripts/validate-digest-freshness.mjs"),str(candidate),str(DIGESTS)],check=True)
 if hashlib.sha256(args.feed.read_bytes()).hexdigest()!=sha:raise ValueError("Feed changed before write")
 atomically_write(args.output,digest)
 print(json.dumps({"verified":True,"output":str(args.output),**report},ensure_ascii=False))

if __name__=="__main__":
 try:main()
 except (ValueError,KeyError,TypeError,OSError,subprocess.CalledProcessError) as e:
  raise SystemExit(f"Editorial validation failed: {e}")
