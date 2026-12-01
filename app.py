#!/usr/bin/env python3
"""Find episode links on a series page and hand the videos to MeTube.

Standard library only. Run with: python /app/app.py
"""

import html as htmlmod
import json
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

METUBE = os.environ.get("METUBE_URL", "http://metube:8081").rstrip("/")
PORT = int(os.environ.get("PORT", "3000"))
MAX_PAGES = int(os.environ.get("MAX_PAGES", "12"))
WORKERS = max(1, min(8, int(os.environ.get("FETCH_WORKERS", "4"))))
STATE_DIR = os.environ.get("STATE_DIR", "/app/state")
STATE_FILE = os.path.join(STATE_DIR, "seen.json")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/154.0 Safari/537.36"

HREF_RE = re.compile(r"<a\b[^>]*?href\s*=\s*([\"'])(.*?)\1", re.I | re.S)
IFRAME_RE = re.compile(r"<iframe\b[^>]*?src\s*=\s*([\"'])(.*?)\1", re.I | re.S)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
EP_RE = re.compile(
    r"/online/(?P<show>[^/]+)/(?P<season>\d+)_evad/(?P<ep>\d+)_resz/?(?:[?#]|$)", re.I
)
SEASON_RE = re.compile(r"/online/(?P<show>[^/]+)/(?P<season>\d+)_evad/?(?:[?#]|$)", re.I)
PAGE_RE = re.compile(
    r"/online/(?P<show>[^/]+)/(?:(?P<season>\d+)_evad/)?(?P<page>\d+)_oldal/?(?:[?#]|$)",
    re.I,
)
EMBED_ANY_RE = re.compile(r"(?:videa(?:kid)?|embed\.indavideo)\.hu/[^\"'\s<>]+", re.I)
INDA_ID_RE = re.compile(r"indavideo\.hu/player/video/([^/?#]+)", re.I)
SEARCH_ITEM_RE = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.I | re.S)
ATTR_HREF_RE = re.compile(r"href\s*=\s*([\"'])(.*?)\1", re.I | re.S)
ATTR_TITLE_RE = re.compile(r"\btitle\s*=\s*([\"'])(.*?)\1", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")

_lock = threading.Lock()


def log(msg):
    print(f"[series-fetcher] {msg}", flush=True)


def fetch(url, timeout=20, encoding=None):
    req = urllib.request.Request(
        url,
        headers={"User-Agent": UA, "Accept-Language": "hu-HU,hu;q=0.9,en;q=0.8"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read(3_000_000)
        final = resp.geturl()
        charset = resp.headers.get_content_charset()
    encoding = encoding or charset
    if not encoding:
        match = re.search(rb"charset=[\"']?([\w-]+)", raw[:4096], re.I)
        encoding = match.group(1).decode("ascii", "ignore") if match else "utf-8"
    try:
        text = raw.decode(encoding)
    except (LookupError, UnicodeDecodeError):
        text = raw.decode("utf-8", "replace")
    return text, final


def normalize(value, base):
    value = htmlmod.unescape(value or "").strip()
    if value.startswith("//"):
        value = "https:" + value
    return urllib.parse.urljoin(base, value)


def videa_id(url):
    if not url:
        return None
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if host != "videa.hu" and not host.endswith(".videa.hu") and host != "videakid.hu":
        return None
    qs = urllib.parse.parse_qs(parsed.query)
    if qs.get("v"):
        return qs["v"][0]
    match = re.search(r"/player/v/([^/?#]+)", parsed.path)
    if match:
        return match.group(1)
    match = re.search(r"/videok/.*?-([A-Za-z0-9]+)$", parsed.path)
    return match.group(1) if match else None


def source_info(url):
    """Return a stable key and canonical download URL for a supported embed."""
    vid = videa_id(url)
    if vid:
        return vid, f"https://videa.hu/player?v={vid}"
    match = INDA_ID_RE.search(url)
    if match:
        key = "inda:" + match.group(1)
        return key, f"https://embed.indavideo.hu/player/video/{match.group(1)}/"
    return None, None


def extract_sources(body, page_url):
    candidates = [normalize(match[1], page_url) for match in IFRAME_RE.findall(body)]
    candidates.extend(normalize(src, page_url) for src in EMBED_ANY_RE.findall(body))
    found = []
    for url in candidates:
        key, canonical = source_info(url)
        if key and canonical and key not in [item[0] for item in found]:
            found.append((key, canonical))
    return found


def clean_title(body, season, episode):
    match = TITLE_RE.search(body)
    title = htmlmod.unescape(match.group(1)).strip() if match else ""
    title = re.sub(r"\s*\|\s*jobbmintatv\.pro.*$", "", title, flags=re.I)
    title = re.sub(r"\s+", " ", title).strip()
    return title or f"S{season}E{episode:02d}"


def strip_accents(value):
    """Távoli város -> Tavoli varos (the site search only matches ASCII)."""
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def compare_key(value):
    key = strip_accents(value).lower()
    key = re.sub(r"[\W_]+", " ", key, flags=re.U)
    return re.sub(r"\s+", " ", key).strip()


def split_title_season(query):
    """Accept 'Távoli város 99', 'Távoli város 99. évad' or 'S99'."""
    text = re.sub(r"\s+", " ", (query or "").strip())
    patterns = (
        r"\bs\s*(\d{1,3})\s*$",
        r"\b(\d{1,3})\s*\.?\s*(?:évad|evad)\s*$",
        r"\s+(\d{1,3})\s*$",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.I)
        if match:
            return text[: match.start()].strip(), str(int(match.group(1)))
    return text, ""


def score_match(query, label, slug=""):
    wanted = compare_key(query)
    title = compare_key(label)
    path = compare_key(slug)
    if not wanted:
        return 0
    if wanted == title or wanted == path:
        return 100
    if wanted in title or wanted in path:
        return 75
    tokens = [token for token in wanted.split() if len(token) > 2]
    if not tokens:
        return 0
    hits = sum(1 for token in tokens if token in title or token in path)
    return int(70 * hits / len(tokens))


def link_text(fragment):
    text = htmlmod.unescape(TAG_RE.sub(" ", fragment or ""))
    return re.sub(r"\s+", " ", text).strip()


def find_season_links(show_url):
    """Map season numbers to season pages found on a series page."""
    try:
        body, final = fetch(show_url, timeout=15)
    except Exception as exc:
        return {}, str(exc)
    parsed = urllib.parse.urlparse(final)
    match = re.search(r"/online/([^/]+)", parsed.path)
    show = match.group(1).lower() if match else None
    found = {}
    for href_match in HREF_RE.findall(body):
        target = normalize(href_match[1], final)
        season_match = SEASON_RE.search(target)
        if not season_match:
            continue
        if show and season_match.group("show").lower() != show:
            continue
        found.setdefault(int(season_match.group("season")), target)
    return found, None


def search_jobbmintatv(title, season=None):
    query = strip_accents(title).strip()
    if not query:
        return [], None
    url = "https://jobbmintatv.pro/ajax.php?keres=" + urllib.parse.quote(query)
    try:
        body, final = fetch(url, timeout=15, encoding="cp1250")
    except Exception as exc:
        return [], f"jobbmintatv.pro keresés: {exc}"

    candidates = {}
    for attrs, inner in SEARCH_ITEM_RE.findall(body):
        href_match = ATTR_HREF_RE.search(attrs)
        if not href_match:
            continue
        target = normalize(href_match[2], final)
        path = urllib.parse.urlparse(target).path
        if "/online/" not in path:
            continue
        slug_match = re.search(r"/online/([^/]+)", path)
        slug = slug_match.group(1) if slug_match else ""
        label = link_text(inner)
        title_match = ATTR_TITLE_RE.search(attrs)
        if title_match:
            label = label or htmlmod.unescape(title_match[2]).strip()
        score = score_match(title, label, slug)
        if score < 20:
            continue
        key = target.rstrip("/").lower()
        candidates[key] = {
            "kind": "show",
            "title": label or slug.replace("_", " "),
            "url": target,
            "slug": slug,
            "score": score,
            "seasons": [],
            "season_url": None,
        }

    ordered = sorted(candidates.values(), key=lambda item: (-item["score"], item["title"]))[:8]
    warnings = []
    for candidate in ordered:
        seasons, error = find_season_links(candidate["url"])
        if error:
            warnings.append(f"{candidate['title']}: {error}")
            continue
        candidate["seasons"] = sorted(seasons)
        if season and int(season) in seasons:
            candidate["season_url"] = seasons[int(season)]
    return ordered, warnings


def search_videa(title):
    url = "https://videa.hu/kereses/" + urllib.parse.quote(title)
    try:
        body, final = fetch(url, timeout=20)
    except Exception as exc:
        return [], f"videa.hu keresés: {exc}"

    candidates = {}
    for attrs, inner in SEARCH_ITEM_RE.findall(body):
        href_match = ATTR_HREF_RE.search(attrs)
        if not href_match:
            continue
        target = normalize(href_match[2], final)
        video_id = videa_id(target)
        if not video_id:
            continue
        label = link_text(inner)
        title_match = ATTR_TITLE_RE.search(attrs)
        if title_match:
            label = label or htmlmod.unescape(title_match[2]).strip()
        score = score_match(title, label, "")
        if score < 20:
            continue
        candidates[video_id] = {
            "kind": "video",
            "title": label or f"Videa {video_id}",
            "url": f"https://videa.hu/player?v={video_id}",
            "video_id": video_id,
            "score": score,
            "seasons": [],
            "season_url": None,
        }
    ordered = sorted(candidates.values(), key=lambda item: (-item["score"], item["title"]))[:8]
    return ordered, []


def search_candidates(title, season=None):
    query, extracted = split_title_season(title)
    season = str(season).strip() if season else extracted
    if len(query) < 3:
        raise ValueError("Adj meg legalább 3 karakteres címet")

    found, warnings = search_jobbmintatv(query, season)
    source = "jobbmintatv.pro"
    if not found:
        found, fallback_warnings = search_videa(query)
        warnings.extend(fallback_warnings)
        source = "videa.hu (tartalék)" if found else source
    for candidate in found:
        candidate["season"] = season

    log(f"title search: '{query}' évad={season or '-'} → {len(found)} jelölt ({source})")
    return {
        "query": query,
        "season": season,
        "source": source,
        "count": len(found),
        "candidates": found,
        "warnings": warnings[:10],
    }


def scan(url, season_filter=None):
    start = normalize(url, url)
    parsed = urllib.parse.urlparse(start)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError("Csak http(s) URL megengedett")

    show_match = re.search(r"/online/([^/]+)", parsed.path)
    show = show_match.group(1).lower() if show_match else None
    season_match = re.search(r"/(\d+)_evad", parsed.path)
    wanted = int(season_filter) if season_filter else (
        int(season_match.group(1)) if season_match else None
    )

    pending = [start]
    seen_pages = set()
    episode_pages = {}
    warnings = []

    while pending and len(seen_pages) < MAX_PAGES:
        page = pending.pop(0)
        if page in seen_pages:
            continue
        seen_pages.add(page)
        try:
            body, final = fetch(page)
        except Exception as exc:
            warnings.append(f"{page}: {exc}")
            continue

        for href_match in HREF_RE.findall(body):
            target = normalize(href_match[1], final)
            ep_match = EP_RE.search(target)
            if ep_match:
                if show and ep_match.group("show").lower() != show:
                    continue
                season = int(ep_match.group("season"))
                if wanted and season != wanted:
                    continue
                episode_pages[target] = (season, int(ep_match.group("ep")))
                continue

            page_match = PAGE_RE.search(target)
            if page_match:
                if show and page_match.group("show").lower() != show:
                    continue
                page_season = page_match.group("season")
                if wanted and page_season and int(page_season) != wanted:
                    continue
                if target not in seen_pages and target not in pending:
                    pending.append(target)
                continue

            season_match_link = SEASON_RE.search(target)
            if season_match_link:
                if show and season_match_link.group("show").lower() != show:
                    continue
                if wanted and int(season_match_link.group("season")) != wanted:
                    continue
                if target not in seen_pages and target not in pending:
                    pending.append(target)

    def resolve(item):
        page_url, (season, episode) = item
        try:
            body, _ = fetch(page_url)
        except Exception as exc:
            return None, f"{page_url}: {exc}"
        sources = extract_sources(body, page_url)
        if not sources:
            return None, f"{page_url}: nem található támogatott lejátszó"
        key, canonical = sources[0]
        return {
            "id": key,
            "season": season,
            "episode": episode,
            "label": f"S{season}E{episode:02d}",
            "title": clean_title(body, season, episode),
            "page": page_url,
            "url": canonical,
        }, None

    episodes = []
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        futures = [pool.submit(resolve, item) for item in episode_pages.items()]
        for future in as_completed(futures):
            result, error = future.result()
            if result:
                episodes.append(result)
            elif error:
                warnings.append(error)

    by_id = {}
    for episode in episodes:
        by_id.setdefault(episode["id"], episode)
    ordered = sorted(by_id.values(), key=lambda e: (e["season"], e["episode"]))
    log(f"scan: {len(ordered)} epizód, {len(warnings)} figyelmeztetés ({start})")
    return {
        "url": start,
        "season": wanted,
        "pages_scanned": len(seen_pages),
        "count": len(ordered),
        "episodes": ordered,
        "warnings": warnings[:30],
    }


def load_seen():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as handle:
            return set(json.load(handle).get("ids", []))
    except (OSError, ValueError):
        return set()


def save_seen(ids):
    os.makedirs(STATE_DIR, exist_ok=True)
    temp = STATE_FILE + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump({"ids": sorted(ids)}, handle)
    os.replace(temp, STATE_FILE)


def metube_history_ids():
    with urllib.request.urlopen(METUBE + "/history", timeout=10) as resp:
        history = json.load(resp)
    ids = set()
    for key in ("done", "queue", "pending"):
        for item in history.get(key, []):
            source_key, _ = source_info(item.get("url"))
            if source_key:
                ids.add(source_key)
    return ids


def queue(episodes, folder="", prefix=""):
    try:
        known = metube_history_ids()
    except Exception as exc:
        return {"error": f"Nem érhető el a metube /history: {exc}"}

    with _lock:
        seen = load_seen()
        results = []
        for episode in episodes:
            vid = episode.get("id")
            if not vid:
                results.append({"label": episode.get("label"), "status": "error", "detail": "nincs videó ID"})
                continue
            if vid in known or vid in seen:
                results.append({"label": episode.get("label"), "status": "skipped", "detail": "már kész vagy sorban áll"})
                continue
            payload = {"url": episode["url"]}
            if folder.strip():
                payload["folder"] = folder.strip().strip("/")
            if prefix.strip():
                payload["custom_name_prefix"] = prefix.strip()
            request = urllib.request.Request(
                METUBE + "/add",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(request, timeout=15) as resp:
                    resp.read()
                seen.add(vid)
                results.append({"label": episode.get("label"), "status": "queued", "url": episode["url"]})
            except Exception as exc:
                results.append({"label": episode.get("label"), "status": "error", "detail": str(exc)})
            time.sleep(0.25)
        save_seen(seen)

    counts = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    log(f"queue: {counts}")
    return {"results": results, "summary": counts}


PAGE_HTML = """<!doctype html>
<html lang="hu"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sorozatfelderítő → MeTube</title>
<style>
:root{color-scheme:dark;font-family:system-ui,-apple-system,Segoe UI,sans-serif}
body{max-width:960px;margin:0 auto;padding:24px;background:#12151b;color:#e7e9ee}
h1{font-size:1.5rem;margin:0 0 4px} p{color:#9aa3b2}
label{display:block;margin:12px 0 4px;font-size:.9rem;color:#b9c1cf}
input{width:100%;box-sizing:border-box;padding:10px 12px;border:1px solid #333b48;border-radius:8px;background:#1b2029;color:#fff}
button{padding:10px 16px;border:0;border-radius:8px;background:#3b82f6;color:#fff;font-weight:600;cursor:pointer;margin:16px 8px 0 0}
button:disabled{opacity:.5;cursor:not-allowed} button.alt{background:#374151}
table{width:100%;border-collapse:collapse;margin-top:18px;font-size:.9rem}
th,td{text-align:left;padding:7px 8px;border-bottom:1px solid #2a303a}
th{color:#9aa3b2} .tag{font-family:monospace;color:#7dd3fc}
#log{white-space:pre-wrap;background:#0c0f14;border:1px solid #2a303a;border-radius:8px;padding:12px;margin-top:18px;font-size:.85rem;max-height:260px;overflow:auto}
.ok{color:#4ade80}.skip{color:#fbbf24}.err{color:#f87171}
.search-box{border:1px solid #2a303a;border-radius:8px;padding:12px;margin-top:16px;background:#161a21}
.candidate{display:flex;gap:10px;align-items:center;padding:9px 10px;margin-top:6px;background:#1b2029;border:1px solid #333b48;border-radius:8px;cursor:pointer}
.candidate:hover{border-color:#3b82f6} .candidate .name{flex:1} .candidate .meta{color:#9aa3b2;font-size:.8rem}
.badge{font-size:.75rem;color:#7dd3fc;border:1px solid #2a303a;border-radius:999px;padding:1px 7px;white-space:nowrap}
</style></head><body>
<h1>Sorozatfelderítő → MeTube</h1>
<p>Egy sorozat- vagy évadoldal URL-jéből kiszedi az epizódokat, és a támogatott lejátszókat beteszi a MeTube sorába.</p>
<div class="search-box">
<label>Cím alapján keresés (pl. „Távoli város 99. évad")</label>
<input id="titleQuery" placeholder="Távoli város 99. évad">
<button id="titleSearchBtn" class="alt">Keresés cím alapján</button>
<div id="candidates"></div>
</div>
<label>Sorozat / évad URL</label>
<input id="url" placeholder="https://jobbmintatv.pro/online/Tavoli_varos/99_evad/">
<label>Évad száma (opcionális, pl. 99)</label><input id="season" placeholder="mindegyik">
<label>Célmappa a MeTube-ban (opcionális)</label><input id="folder" placeholder="Tavoli_varos/99_evad">
<label>Fájlnév-előtag (opcionális)</label><input id="prefix" placeholder="">
<div><button id="scanBtn">Epizódok keresése</button><button id="toggleBtn" class="alt" disabled>Összes kijelölése</button><button id="queueBtn" class="alt" disabled>Küldés a MeTube-nak</button></div>
<table id="table" hidden><thead><tr><th></th><th>Epizód</th><th>Cím</th><th>Videa ID</th></tr></thead><tbody></tbody></table>
<div id="log"></div>
<script>
let found=[];
const out=(t)=>{const l=document.getElementById('log');l.textContent+=t+'\\n';l.scrollTop=l.scrollHeight};
const value=(id)=>document.getElementById(id).value.trim();
const esc=(s)=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const render=(eps)=>{
  found=eps||[];
  const tbody=document.querySelector('#table tbody'); tbody.innerHTML='';
  found.forEach((e,i)=>{const tr=document.createElement('tr');
    tr.innerHTML=`<td><input type="checkbox" checked data-i="${i}"></td><td>${esc(e.label)}</td><td>${esc(e.title)}</td><td class="tag">${esc(e.id)}</td>`;
    tbody.appendChild(tr)});
  document.getElementById('table').hidden=found.length===0;
  document.getElementById('queueBtn').disabled=found.length===0;
  const toggleBtn=document.getElementById('toggleBtn');
  toggleBtn.disabled=found.length===0;
  toggleBtn.textContent=found.length?'Kijelölés megszüntetése':'Összes kijelölése';
};
document.getElementById('titleSearchBtn').onclick=async()=>{
  const btn=this; btn.disabled=true;
  const box=document.getElementById('candidates'); box.innerHTML='';
  out('Címkeresés folyamatban...');
  try{
    const r=await fetch('/api/search',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({title:value('titleQuery'),season:value('season')})});
    const d=await r.json(); if(!r.ok) throw new Error(d.error||r.statusText);
    out(`${d.count} jelölt (${d.source})${d.season?' – évad: '+d.season:''}`);
    (d.warnings||[]).forEach(w=>out('⚠ '+w));
    d.candidates.forEach(c=>{
      const div=document.createElement('div'); div.className='candidate';
      const info=c.kind==='video'?'közvetlen videó':(c.seasons.length?'Évadok: '+c.seasons.slice(0,12).join(', '):'sorozatoldal');
      div.innerHTML=`<span class="badge">${c.kind==='video'?'videa':'jobbmintatv'}</span><span class="name">${esc(c.title)}</span><span class="meta">${esc(info)}</span>`;
      div.onclick=()=>chooseCandidate(c);
      box.appendChild(div);
    });
  }catch(e){out('Hiba: '+e.message)} finally{btn.disabled=false}
};
const chooseCandidate=(c)=>{
  if(c.kind==='video'){
    render([{id:c.video_id,season:0,episode:0,label:'Videa',title:c.title,page:c.url,url:c.url}]);
    out('Kiválasztva: '+c.title+' — közvetlen videó az előnézetben.');
    return;
  }
  document.getElementById('url').value=c.season_url||c.url;
  document.getElementById('season').value=c.season_url?c.season:'';
  out('Kiválasztva: '+c.title+' → felderítés indítása.');
  document.getElementById('scanBtn').click();
};
document.getElementById('scanBtn').onclick=async()=>{
  const btn=this; btn.disabled=true; document.getElementById('log').textContent=''; found=[];
  out('Keresés folyamatban...');
  try{
    const r=await fetch('/api/scan',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({url:value('url'),season:value('season')})});
    const d=await r.json();
    if(!r.ok) throw new Error(d.error||r.statusText);
    found=d.episodes||[];
    out(`${d.count} epizód találva, ${d.pages_scanned} oldal átvizsgálva.`);
    (d.warnings||[]).forEach(w=>out('⚠ '+w));
    render(found);
  }catch(e){out('Hiba: '+e.message)} finally{btn.disabled=false}
};
const boxes=()=>[...document.querySelectorAll('#table tbody input[type=checkbox]')];
const syncToggle=()=>{const b=boxes(); document.getElementById('toggleBtn').textContent=(b.length&&b.every(x=>x.checked))?'Kijelölés megszüntetése':'Összes kijelölése'};
document.getElementById('toggleBtn').onclick=()=>{
  const b=boxes(); const selectAll=!b.every(x=>x.checked);
  b.forEach(x=>x.checked=selectAll); syncToggle();
};
document.querySelector('#table tbody').addEventListener('change',(e)=>{if(e.target.matches('input[type=checkbox]')) syncToggle()});
document.getElementById('queueBtn').onclick=async()=>{
  const chosen=[...document.querySelectorAll('#table tbody input:checked')].map(x=>found[+x.dataset.i]);
  if(!chosen.length){out('Nincs kijelölt epizód.');return}
  this.disabled=true; out(`${chosen.length} epizód küldése...`);
  try{
    const r=await fetch('/api/queue',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({episodes:chosen,folder:value('folder'),prefix:value('prefix')})});
    const d=await r.json(); if(!r.ok) throw new Error(d.error||r.statusText);
    (d.results||[]).forEach(x=>out(`${x.status.toUpperCase()} ${x.label||''} ${x.detail||''}`));
    out('Összegzés: '+JSON.stringify(d.summary));
  }catch(e){out('Hiba: '+e.message)} finally{this.disabled=false}
};
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, body):
        raw = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def body_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/health":
            self.send_json(200, {"status": "ok"})
        elif path == "/":
            self.send_html(PAGE_HTML)
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        try:
            payload = self.body_json()
            if path == "/api/scan":
                self.send_json(200, scan(payload.get("url", ""), payload.get("season")))
            elif path == "/api/search":
                self.send_json(200, search_candidates(payload.get("title", ""), payload.get("season")))
            elif path == "/api/queue":
                self.send_json(200, queue(payload.get("episodes", []), payload.get("folder", ""), payload.get("prefix", "")))
            else:
                self.send_json(404, {"error": "not found"})
        except Exception as exc:
            log(f"request error on {path}: {exc}")
            self.send_json(400, {"error": str(exc)})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    os.makedirs(STATE_DIR, exist_ok=True)
    log(f"listening on 0.0.0.0:{PORT}, metube={METUBE}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
