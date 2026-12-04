import hashlib
import logging
import html
import json
import re
import time
import requests
from bs4 import BeautifulSoup
from urllib.parse import urlparse, urljoin, parse_qs, quote
from xml.etree import ElementTree as ET

log = logging.getLogger("scraper")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}

# ── HTTP with bounded retries ───────────────────────────────────────────────
# Retries connection errors, timeouts, and 5xx responses with exponential
# backoff. Returns the final Response — callers keep their own
# raise_for_status()/status-code semantics (4xx is NOT retried: a 404 board
# is gone, not flaky).
RETRY_ATTEMPTS = 3
RETRY_BACKOFF = 0.75    # seconds; doubles per attempt


def _request(method, url, session=None, **kwargs):
    caller = session or requests
    last_exc = None
    for attempt in range(RETRY_ATTEMPTS):
        try:
            resp = getattr(caller, method)(url, **kwargs)
            if resp.status_code >= 500 and attempt < RETRY_ATTEMPTS - 1:
                log.warning("HTTP %s from %s — retrying (%d/%d)",
                            resp.status_code, url, attempt + 1, RETRY_ATTEMPTS)
                time.sleep(RETRY_BACKOFF * (2 ** attempt))
                continue
            return resp
        except requests.RequestException as exc:
            last_exc = exc
            if attempt < RETRY_ATTEMPTS - 1:
                log.warning("Request error on %s (%s) — retrying (%d/%d)",
                            url, exc, attempt + 1, RETRY_ATTEMPTS)
                time.sleep(RETRY_BACKOFF * (2 ** attempt))
    raise last_exc


def _get(url, **kwargs):
    return _request("get", url, **kwargs)


def _post(url, **kwargs):
    return _request("post", url, **kwargs)


def detect_platform(url):
    if "greenhouse.io" in url:
        return "greenhouse"
    elif "lever.co" in url:
        return "lever"
    elif "ashbyhq.com" in url:
        return "ashby"
    elif "teamtailor.com" in url:
        return "teamtailor"
    elif ".icims.com" in url:
        return "icims"
    elif "hadrian.co" in url:
        return "hadrian"
    elif "myworkdayjobs.com" in url:
        return "workday"
    elif "linkedin.com" in url:
        return "linkedin"
    elif "workable.com" in url:
        return "workable"
    elif "rippling.com" in url:
        return "rippling"
    elif "careers-page.com" in url:
        return "manatal"
    elif "brassring.com" in url:
        return "brassring"
    elif "jobs.gem.com" in url:
        return "gem"
    elif "app.dover.com" in url:
        return "dover"
    elif any(h in url for h in ("lockheedmartinjobs.com", "jobs.boeing.com",
                                "careers.l3harris.com", "phenompeople.com")):
        return "phenom"
    return "generic"


_ESCAPED_TAG = re.compile(r"&lt;/?[a-zA-Z]")


def html_to_text(markup):
    """Visible text of an HTML fragment. Some boards (Greenhouse's job API)
    send the body entity-escaped, so a single parse would leave the tags in
    the text; unescape those first."""
    if not markup:
        return ""
    if _ESCAPED_TAG.search(markup):
        markup = html.unescape(markup)
    return BeautifulSoup(markup, "html.parser").get_text(separator=" ", strip=True)


_BR_QUESTION = re.compile(r'"QuestionName":"([^"]+)","AnswerValue":"((?:[^"\\]|\\.)*)"')


def brassring_detail_fields(page_html):
    """{question name (lowercase): answer html} from a BrassRing job-detail page.
    The page embeds its fields as HTML-escaped JSON; the qualifications, pay
    range, travel and clearance only exist here, not in the search API."""
    text = html.unescape(page_html or "")
    fields = {}
    for name, raw in _BR_QUESTION.findall(text):
        try:
            value = json.loads(f'"{raw}"')
        except ValueError:
            value = raw
        fields.setdefault(name.strip().lower(), value)
    return fields


def brassring_description(list_description, fields):
    """Duties from the search API plus the detail page's requirements block."""
    parts = [html_to_text(list_description or "")]
    quals = html_to_text(fields.get("job qualifications") or "")
    if quals:
        parts.append("Job Qualifications:\n" + quals)
    lo, hi = (fields.get("pay range low") or "").strip(), (fields.get("pay range high") or "").strip()
    if lo and hi:
        parts.append(f"The salary range for this role is: ${lo} - ${hi}")
    for label, key in (("Travel required", "travel percentage required"),
                       ("Clearance required", "clearance required?"),
                       ("Clearance level", "clearance level"),
                       ("Workstyle", "workstyle")):
        value = html_to_text(fields.get(key) or "").strip()
        if value:
            parts.append(f"{label}: {value}")
    return "\n\n".join(p for p in parts if p)


def fetch_description(job):
    """Fetch full description for a single job. Needed for platforms (Greenhouse, Rippling)
    whose list APIs don't include the description body."""
    try:
        if job.get("_platform") == "greenhouse":
            slug = job.get("_slug", "")
            url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs/{job['id']}"
            r = _get(url, timeout=10, headers=HEADERS)
            r.raise_for_status()
            text = html_to_text(r.json().get("content", ""))
            return text
        if job.get("_platform") == "brassring" and job.get("url"):
            r = _get(job["url"], timeout=30, headers=HEADERS)
            r.raise_for_status()
            fields = brassring_detail_fields(r.text)
            if fields.get("job qualifications"):
                return brassring_description(job.get("description", ""), fields)
            return job.get("description", "")
        if job.get("_platform") == "rippling":
            slug = job.get("_slug", "")
            url = f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs/{job['id']}"
            r = _get(url, timeout=10, headers=HEADERS)
            r.raise_for_status()
            data = r.json()
            # Rippling returns description as either:
            #   - a string (HTML), or
            #   - a dict {"company": "<html>", "role": "<html>"} — concat both
            raw = data.get("description") or data.get("descriptionHtml") or ""
            if isinstance(raw, dict):
                raw = "\n".join(str(v) for v in raw.values() if v)
            return html_to_text(raw)
        if job.get("_platform") == "gem":
            # Gem detail query: boardId is the board slug, extId is the job id.
            slug = job.get("_slug", "")
            q = ("query D($boardId: String!, $extId: String!) { "
                 "oatsExternalJobPosting(boardId: $boardId, extId: $extId) "
                 "{ descriptionHtml } }")
            r = _post(
                "https://jobs.gem.com/api/public/graphql",
                json={"query": q, "variables": {"boardId": slug, "extId": job["id"]}},
                timeout=15,
                headers={**HEADERS, "Content-Type": "application/json",
                         "Referer": f"https://jobs.gem.com/{slug}"},
            )
            r.raise_for_status()
            posting = (r.json().get("data") or {}).get("oatsExternalJobPosting") or {}
            return html_to_text(posting.get("descriptionHtml", ""))
        if job.get("_platform") == "dover":
            r = _get(f"https://app.dover.com/api/v1/jobs/{job['id']}/get_job_description",
                     timeout=15, headers=HEADERS)
            r.raise_for_status()
            d = r.json()
            return html_to_text(d.get("user_provided_description")
                                or d.get("user_facing_description") or "")
    except Exception as exc:
        log.warning(f"  fetch_description failed for {job.get('id')}: {exc}")
    return job.get("description", "")


def scrape_greenhouse(url):
    company = urlparse(url).path.strip("/").split("/")[0]
    # 60s: giant boards (Anduril ~2.2MB / 2200 jobs) intermittently exceed 15s
    # at the daily 14:00 UTC peak — captured as ReadTimeout in company_runs
    # (runs 135/137/142/143). Small boards return fast regardless.
    data = _get(
        f"https://boards-api.greenhouse.io/v1/boards/{company}/jobs", timeout=60
    ).json()
    return [
        {
            "id": str(job["id"]),
            "title": job.get("title", ""),
            "url": job.get("absolute_url", ""),
            "location": job.get("location", {}).get("name", ""),
            "description": "",   # fetched individually after filtering
            "_platform": "greenhouse",
            "_slug": company,
        }
        for job in data.get("jobs", [])
    ]


def scrape_lever(url):
    company = urlparse(url).path.strip("/").split("/")[0]
    data = _get(
        f"https://api.lever.co/v0/postings/{company}?mode=json", timeout=15
    ).json()
    results = []
    for job in data:
        # Prefer plain text; fall back to stripping the HTML description
        plain = job.get("descriptionPlain") or ""
        if not plain:
            plain = html_to_text(job.get("description", ""))
        # Also append any "lists" sections (role requirements, etc.)
        for section in job.get("lists", []):
            section_text = html_to_text(section.get("content", ""))
            if section_text:
                plain = f"{plain}\n{section.get('text', '')}\n{section_text}"
        results.append({
            "id": job.get("id", ""),
            "title": job.get("text", ""),
            "url": job.get("hostedUrl", ""),
            "location": job.get("categories", {}).get("location", ""),
            "description": plain.strip(),
            "_platform": "lever",
        })
    return results


def scrape_ashby(url):
    company = urlparse(url).path.strip("/").split("/")[0]
    data = _get(
        f"https://api.ashbyhq.com/posting-api/job-board/{company}", timeout=15
    ).json()
    jobs = data.get("jobs") or data.get("jobPostings") or []
    results = []
    for job in jobs:
        plain = job.get("descriptionPlain") or ""
        if not plain:
            plain = html_to_text(job.get("descriptionHtml") or job.get("description", ""))
        # Location field varies by board vintage: older boards use
        # `locationName`, newer ones `location` (+ `secondaryLocations`).
        loc = job.get("locationName") or job.get("location") or ""
        if isinstance(loc, dict):
            loc = loc.get("name") or ""
        parts = [loc] if loc else []
        for sec in (job.get("secondaryLocations") or []):
            s = (sec.get("location") or sec.get("locationName") or ""
                 if isinstance(sec, dict) else str(sec))
            if s and s not in parts:
                parts.append(s)
        if job.get("isRemote") and not any("remote" in p.lower() for p in parts):
            parts.append("Remote")
        results.append({
            "id": job.get("id", ""),
            "title": job.get("title", ""),
            "url": job.get("jobUrl")
                   or f"https://jobs.ashbyhq.com/{company}/{job.get('id', '')}",
            "location": ", ".join(parts),
            "description": plain.strip(),
            "_platform": "ashby",
        })
    return results


def scrape_teamtailor(url):
    """Teamtailor exposes a JSON Feed at <subdomain>.teamtailor.com/jobs.json"""
    base = url.rstrip("/").split("/jobs")[0]
    data = _get(f"{base}/jobs.json", timeout=15, headers=HEADERS).json()
    items = data.get("items") or data.get("posts") or (data if isinstance(data, list) else [])
    jobs = []
    for it in items:
        content_html = it.get("content_html") or it.get("body") or ""
        plain = BeautifulSoup(content_html, "html.parser").get_text(" ", strip=True) if content_html else ""
        # Location may be in tags or summary
        loc = ""
        if it.get("tags"):
            loc = ", ".join(it["tags"])
        jobs.append({
            "id": str(it.get("id", "")),
            "title": it.get("title", ""),
            "url": it.get("url", ""),
            "location": loc,
            "description": plain[:5000],
            "_platform": "teamtailor",
        })
    return jobs


def _parse_html_jobs(html, base_url):
    """Extract job-like entries from rendered HTML."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()

    jobs, seen = [], set()
    candidates = soup.find_all(
        ["li", "div", "article", "tr"],
        class_=re.compile(r"job|position|opening|career|role|posting", re.I),
    )
    if not candidates:
        candidates = soup.find_all("a", href=True)

    for elem in candidates[:200]:
        if elem.name == "a":
            title, href = elem.get_text(strip=True), elem["href"]
        else:
            h = elem.find(["h1", "h2", "h3", "h4", "h5"])
            a = elem.find("a", href=True)
            title = (h or a or elem).get_text(strip=True)[:120]
            href = a["href"] if a else ""

        if not title or title in seen or len(title) < 4:
            continue
        seen.add(title)
        if href and not href.startswith("http"):
            href = urljoin(base_url, href)
        jobs.append({"id": href or title, "title": title, "url": href,
                     "location": "", "description": "", "_platform": "generic"})
    return jobs


def scrape_generic(url):
    resp = _get(url, timeout=15, headers=HEADERS)
    resp.raise_for_status()
    return _parse_html_jobs(resp.text, url)


def _icims_extract_jobs(frame_text, slug, seen_ids):
    """Parse job blocks out of an iCIMS frame's rendered text."""
    # Each job block looks like:
    #   Job Locations\n<location>\nTitle\n<title>\n<description>\nCategory <cat> ID <id>
    pattern = re.compile(
        r'Job Locations\s*\n([^\n]+)\s*\nTitle\s*\n([^\n]+)(?:\s*\n.*?)?\s*Category\s+([^\n]+?)\s+ID\s+(\S+)',
        re.DOTALL,
    )
    out = []
    for loc, title, _cat, jid in pattern.findall(frame_text):
        jid = jid.strip()
        if jid in seen_ids:
            continue
        seen_ids.add(jid)
        out.append({
            "id": jid,
            "title": title.strip(),
            "url": f"https://careers-{slug}.icims.com/jobs/{jid}/job" if slug else "",
            "location": loc.strip(),
            "description": "",
            "_platform": "icims",
        })
    return out


def _scrape_icims_rss(url):
    """Try to pull iCIMS jobs via the RSS feed (fast, no browser).
    Returns a list on success, or None if RSS is unavailable/broken
    (caller should fall back to Playwright)."""
    parsed = urlparse(url)
    host = parsed.netloc
    m = re.match(r'careers-([^.]+)\.icims\.com', host)
    slug = m.group(1) if m else ""

    rss_url = f"https://{host}/jobs/search?ss=1&hireType=0&format=rss"
    try:
        resp = _get(rss_url, timeout=15, headers=HEADERS)
        resp.raise_for_status()
        ct = resp.headers.get("Content-Type", "")
        if "xml" not in ct and not resp.text.lstrip().startswith("<"):
            raise ValueError(f"Not XML (Content-Type: {ct!r})")
    except Exception as exc:
        log.warning(f"  iCIMS RSS unavailable ({exc}), trying Playwright")
        return None

    try:
        root = ET.fromstring(resp.content)
    except ET.ParseError as exc:
        log.warning(f"  iCIMS RSS parse error: {exc}")
        return None

    jobs, seen = [], set()
    for item in root.iter("item"):
        title = (item.findtext("title") or "").strip()
        link  = (item.findtext("link")  or "").strip()
        desc  = (item.findtext("description") or "")
        if not title:
            continue
        m_id = re.search(r"/jobs/(\d+)/", link)
        jid = m_id.group(1) if m_id else link
        if jid in seen:
            continue
        seen.add(jid)
        loc = ""
        m_loc = re.search(r"(?:Location|Job Location)[:\s]+([^<\n]+)", desc, re.I)
        if m_loc:
            loc = m_loc.group(1).strip()
        jobs.append({
            "id": jid,
            "title": title,
            "url": link or f"https://careers-{slug}.icims.com/jobs/{jid}/job",
            "location": loc,
            "description": html_to_text(desc),
            "_platform": "icims",
        })

    log.info(f"  iCIMS RSS: {len(jobs)} jobs")
    return jobs


def _scrape_icims_playwright(url):
    """iCIMS career portals. Loads via parent page (which renders an in_iframe=1 frame),
    then walks pagination via the Next button.

    Safeguards: 90-second wall-clock cap, 15-page iteration cap, stuck-pagination
    detection so a broken board can't lock up the scraper."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.error("  ERROR: Playwright not installed.")
        return []

    host = urlparse(url).netloc
    m = re.match(r"careers-([^.]+)\.icims\.com", host)
    slug = m.group(1) if m else ""

    MAX_DURATION = 90       # seconds — kill the scrape if it runs longer
    MAX_PAGES = 15          # ~25 jobs per page × 15 = 375 jobs, plenty for any company

    jobs, seen_ids = [], set()
    last_seen_page = 0
    start = time.monotonic()

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        # Aggressive defaults so no single operation hangs the thread
        page.set_default_timeout(15000)
        page.set_default_navigation_timeout(30000)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_timeout(6000)

            def get_iframe_text():
                for f in page.frames:
                    if "in_iframe=1" in f.url:
                        return f.evaluate("document.body.innerText")
                return page.inner_text("body")

            for page_num in range(1, MAX_PAGES + 1):
                if time.monotonic() - start > MAX_DURATION:
                    log.warning(f"  iCIMS: hit {MAX_DURATION}s wall-clock cap at page {page_num} "
                                f"({len(jobs)} jobs collected)")
                    break

                jobs_before = len(jobs)
                try:
                    text = get_iframe_text()
                except Exception as exc:
                    log.warning(f"  iCIMS: frame read failed ({exc}) — stopping")
                    break

                new_jobs = _icims_extract_jobs(text, slug, seen_ids)
                jobs.extend(new_jobs)

                m_page = re.search(r"Page\s+(\d+)\s+of\s+(\d+)", text)
                if not m_page:
                    break
                current, total = int(m_page.group(1)), int(m_page.group(2))
                if current >= total:
                    break

                # Stuck-pagination guard: page number didn't advance AND no new jobs found
                if current == last_seen_page and len(jobs) == jobs_before:
                    log.warning(f"  iCIMS: pagination stuck at page {current} — stopping")
                    break
                last_seen_page = current

                # Click "Next" link inside the iframe
                iframe = None
                for f in page.frames:
                    if "in_iframe=1" in f.url:
                        iframe = f
                        break
                if not iframe:
                    break
                try:
                    iframe.click("a:has-text('Next')", timeout=5000)
                    page.wait_for_timeout(3500)
                except Exception:
                    break
        finally:
            browser.close()
    return jobs


def scrape_icims(url):
    """iCIMS: try RSS feed first (fast), fall back to Playwright if unavailable."""
    result = _scrape_icims_rss(url)
    if result is not None:
        return result
    return _scrape_icims_playwright(url)


def scrape_hadrian(url):
    """Hadrian's careers page (hadrian.co) — Next.js + Sanity CMS.
    Must click 'SHOW ALL 156 POSITIONS' to reveal the role list.

    Hard 60-second wall-clock cap so a hung page can't lock the scraper."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.error("  ERROR: Playwright not installed.")
        return []

    MAX_DURATION = 60
    start = time.monotonic()

    def out_of_time():
        return time.monotonic() - start > MAX_DURATION

    text = ""
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_default_timeout(10000)
        page.set_default_navigation_timeout(25000)
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=25000)
            page.wait_for_timeout(4000)
            if out_of_time():
                log.info("  Hadrian: timed out before clicking SHOW ALL")
                browser.close()
                return []
            # Click "SHOW ALL ... POSITIONS" to expand the list
            try:
                page.click("text=/SHOW ALL.+POSITIONS/i", timeout=6000)
                page.wait_for_timeout(2500)
            except Exception:
                pass
            # Scroll to load any virtualized rows (bail early if we run out of time)
            for _ in range(6):
                if out_of_time():
                    break
                try:
                    page.evaluate("window.scrollBy(0, 1500)")
                except Exception:
                    break
                page.wait_for_timeout(400)
            if not out_of_time():
                try:
                    text = page.inner_text("body", timeout=10000)
                except Exception as exc:
                    log.warning(f"  Hadrian: inner_text failed ({exc})")
            else:
                log.info(f"  Hadrian: hit {MAX_DURATION}s wall-clock cap")
        except Exception as exc:
            log.warning(f"  Hadrian load error: {exc}")
        finally:
            browser.close()

    if not text:
        return []

    # Each role block is: DEPARTMENT \n LOCATION \n Title \n APPLY
    # Trim everything before the first APPLY (filter UI noise above it)
    first_apply = text.find("APPLY")
    if first_apply < 0:
        return []
    body = text[:text.rfind("APPLY") + 5]

    # Departments and locations that appear as section markers
    DEPTS = {"BUSINESS", "FACTORY OPERATIONS", "CAPABILTIES", "CAPABILITIES",
             "AUTOMATION & ENABLEMENT", "GROWTH AND PROGRAMS",
             "INTERNAL OPERATIONS", "PRODUCTION OPERATIONS", "AUTOMATION AND SOFTWARE"}
    LOCS  = {"LOS ANGELES, CA", "MESA, AZ", "WASHINGTON D.C.", "WASHINGTON, D.C."}

    lines = [l.strip() for l in body.splitlines() if l.strip()]
    jobs = []
    i = 0
    while i < len(lines) - 2:
        if lines[i] in DEPTS and lines[i+1] in LOCS:
            # Title is everything between LOCATION and the next APPLY
            j = i + 2
            title_parts = []
            while j < len(lines) and lines[j] != "APPLY":
                title_parts.append(lines[j])
                j += 1
            title = " ".join(title_parts).strip()
            if title and len(title) > 3:
                jobs.append({
                    "id": f"hadrian_{re.sub(r'[^a-z0-9]+', '_', title.lower())[:60]}",
                    "title": title,
                    "url": "https://www.hadrian.co/careers#open-roles",
                    "location": lines[i+1],
                    "description": lines[i],   # use department as searchable "description"
                    "_platform": "hadrian",
                })
            i = j + 1
        else:
            i += 1

    # De-dupe
    seen = set()
    out = []
    for j in jobs:
        key = (j["title"], j["location"])
        if key not in seen:
            seen.add(key)
            out.append(j)
    return out


def scrape_javascript(url, wait_selector=None, wait_ms=4000):
    """For sites that render jobs via JavaScript (Workday, modern career portals).
    Uses Playwright + headless Chromium to render the page before parsing."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log.error("  ERROR: Playwright not installed. Run:")
        log.info("    python -m pip install playwright")
        log.info("    python -m playwright install chromium")
        return []

    html = ""
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(user_agent=HEADERS["User-Agent"])
            page = ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                if wait_selector:
                    page.wait_for_selector(wait_selector, timeout=15000)
                else:
                    page.wait_for_load_state("networkidle", timeout=15000)
                page.wait_for_timeout(wait_ms)
                html = page.content()
            except Exception as exc:
                log.warning(f"  Playwright nav error: {exc}")
            finally:
                ctx.close()
                browser.close()
    except Exception as exc:
        log.warning(f"  Playwright startup error: {exc}")
        return []

    return _parse_html_jobs(html, url) if html else []


# ── Workday ───────────────────────────────────────────────────────────────

def scrape_workday(url, search_terms=None):
    """Workday ATS — uses the undocumented-but-stable CXS JSON API.
    Accepts URLs like:
      https://{tenant}.wd1.myworkdayjobs.com/en-US/{CareerSite}
      https://{tenant}.wd5.myworkdayjobs.com/{CareerSite}

    search_terms: optional list of query strings. Big boards (defense primes
    post thousands of reqs) overflow the default ~600-job window, so when terms
    are supplied we query each one and de-dupe by id — surfacing relevant roles
    no matter where they sit in the full list. Small boards pass None and behave
    exactly as before.
    """
    parsed = urlparse(url)
    host = parsed.netloc
    m = re.match(r'([^.]+)\.(wd\d+)\.myworkdayjobs\.com', host)
    if not m:
        log.warning(f"  Workday: unrecognised host {host!r}")
        return []
    tenant, instance = m.group(1), m.group(2)

    # Career site path — strip optional locale prefix (en-US/, en-GB/, …)
    site = parsed.path.strip("/")
    site = re.sub(r'^[a-z]{2,3}-[A-Z]{2,3}/', '', site)
    if not site:
        site = "External"

    api = (f"https://{tenant}.{instance}.myworkdayjobs.com"
           f"/wday/cxs/{tenant}/{site}/jobs")

    def _fetch(search_text, max_pages):
        out, offset, limit = [], 0, 20
        for _page in range(max_pages):
            try:
                r = _post(
                    api,
                    json={"appliedFacets": {}, "limit": limit,
                          "offset": offset, "searchText": search_text},
                    headers={**HEADERS,
                             "Accept": "application/json",
                             "Content-Type": "application/json"},
                    timeout=20,
                )
                r.raise_for_status()
                data = r.json()
            except Exception as exc:
                log.warning(f"  Workday: error at offset {offset}: {exc}")
                break
            postings = data.get("jobPostings", [])
            if not postings:
                break
            for job in postings:
                ext = job.get("externalPath", "")
                # Stable req ID: Workday appends _R12345 to the URL slug
                jid = (job.get("jobPostingId")
                       or (ext.rsplit("_", 1)[-1] if "_" in ext else ext))
                out.append({
                    "id": jid or ext,
                    "title": job.get("title", ""),
                    "url": (f"https://{tenant}.{instance}.myworkdayjobs.com{ext}"
                            if ext else ""),
                    "location": job.get("locationsText", ""),
                    "description": "",
                    "_platform": "workday",
                    # Namespace = tenant; keeps req-ids from colliding across
                    # companies. Must match the id_ns migration in database.py.
                    "_ns": tenant,
                })
            total = data.get("total", 0)
            offset += len(postings)
            if offset >= total:
                break
            time.sleep(0.3)
        return out

    seen, jobs = set(), []
    if search_terms:
        # Targeted keyword search for large boards; de-dupe, bounded overall.
        for term in search_terms:
            for j in _fetch(term, max_pages=8):     # ≤160 per term
                if j["id"] and j["id"] not in seen:
                    seen.add(j["id"])
                    jobs.append(j)
            if len(jobs) >= 1500:
                break
    else:
        for j in _fetch("", max_pages=30):          # 30 × 20 = up to 600 jobs
            if j["id"] and j["id"] not in seen:
                seen.add(j["id"])
                jobs.append(j)

    log.info(f"  Workday: {len(jobs)} jobs")
    return jobs


# ── BrassRing (IBM / Kenexa) ────────────────────────────────────────────────

def brassring_title(q):
    """BrassRing's `jobtitle` is the pay grade ("Program Manager III"); the
    posting's real name sits in a custom field (formtext8 on General Atomics'
    board). Use the posting name and keep the grade for context."""
    grade = html.unescape((q.get("jobtitle") or "").strip())
    posting = html.unescape((q.get("formtext8") or "").strip())
    if not posting or posting.lower() == grade.lower():
        return grade or posting
    if grade and grade.lower() not in posting.lower():
        return f"{posting} ({grade})"
    return posting


def scrape_brassring(url, search_terms=None):
    """BrassRing ATS (sjobs.brassring.com) via the TGnewUI AJAX search API.

    Per-job fields live in a `Questions` list: jobtitle, formtext5 (city),
    formtext4 (state), reqid. Like Workday, large boards are searched by keyword
    and de-duped so relevant roles surface regardless of board size.
    URL form: https://sjobs.brassring.com/TGnewUI/Search/Home/Home?partnerid=NN&siteid=NN
    """
    qs = parse_qs(urlparse(url).query)
    partner = (qs.get("partnerid") or qs.get("partnerId") or [""])[0]
    site = (qs.get("siteid") or qs.get("siteId") or [""])[0]
    if not partner or not site:
        log.warning(f"  BrassRing: missing partnerid/siteid in {url!r}")
        return []

    base = "https://sjobs.brassring.com"
    home = f"{base}/TGnewUI/Search/Home/Home?partnerid={partner}&siteid={site}"
    api = f"{base}/TGnewUI/Search/Ajax/ProcessSortAndShowMoreJobs"

    sess = requests.Session()
    sess.headers.update({**HEADERS,
                         "Accept": "application/json, text/plain, */*",
                         "Referer": home})
    try:
        _get(home, session=sess, timeout=20)      # warm up session cookies
    except Exception as exc:
        log.warning(f"  BrassRing: session warmup failed: {exc}")

    def _qmap(job):
        out = {}
        for item in (job.get("Questions") or []):
            if isinstance(item, dict) and item.get("QuestionName") is not None:
                out[item["QuestionName"]] = item.get("Value")
        return out

    # An empty keyword returns the whole board, 50 per page; a keyword search
    # is narrower so fewer pages are enough.
    full_board = not search_terms

    def _fetch(keyword, max_pages):
        rows = []
        for page in range(1, max_pages + 1):
            payload = {"partnerId": partner, "siteId": site, "keyword": keyword,
                       "location": "", "pageNumber": str(page), "currentPage": str(page)}
            try:
                r = _post(api, session=sess, json=payload, timeout=25)
                r.raise_for_status()
                data = r.json()
            except Exception as exc:
                log.warning(f"  BrassRing: error page {page}: {exc}")
                break
            jobs = (((data or {}).get("Jobs") or {}).get("Job")) or []
            if not jobs:
                break
            for job in jobs:
                q = _qmap(job)
                rid = q.get("reqid") or q.get("autoreq")
                if not rid:
                    m = re.search(r"jobid=(\d+)", job.get("Link", ""))
                    rid = m.group(1) if m else None
                if not rid:
                    continue
                loc = ", ".join(p for p in ((q.get("formtext5") or "").strip(),
                                            (q.get("formtext4") or "").strip()) if p)
                rows.append({
                    "id": str(rid),
                    "title": brassring_title(q),
                    "url": job.get("Link", "") or home,
                    "location": loc,
                    "description": (q.get("jobdescription") or "")[:5000],
                    "_platform": "brassring",
                    # Namespace = partner-site pair; must match database.py migration.
                    "_ns": f"{partner}-{site}",
                })
            if len(jobs) < 50:
                break
            time.sleep(0.3)
        return rows

    seen, out = set(), []
    for term in (search_terms or [""]):
        for j in _fetch(term, max_pages=30 if full_board else 8):
            if j["id"] not in seen:
                seen.add(j["id"])
                out.append(j)
        if len(out) >= 1500:
            break
    log.info(f"  BrassRing: {len(out)} jobs")
    return out


# ── Phenom People (Lockheed, Boeing, L3Harris, …) ───────────────────────────

def parse_phenom_html(html, host, ns=""):
    """Parse job cards out of a Phenom search-results page (module-level so
    fixture tests can exercise it without network). host = scheme://netloc;
    ns = platform namespace label for stable cross-company job keys."""
    s = BeautifulSoup(html, "html.parser")
    rows = []
    for a in s.find_all("a", href=True):
        href = a["href"]
        if "/job/" not in href:
            continue
        title = a.get_text(" ", strip=True)
        if not title:
            continue
        loc = ""
        card = a.find_parent(["li", "div"])
        if card:
            for el in card.find_all(["span", "div", "p"]):
                if "location" in " ".join(el.get("class") or []).lower():
                    loc = el.get_text(" ", strip=True)
                    break
        if not loc:
            parts = [p for p in href.split("/") if p]
            if "job" in parts and parts.index("job") + 1 < len(parts):
                loc = parts[parts.index("job") + 1].replace("-", " ")
        digits = re.findall(r"\d+", href)
        jid = max(digits, key=len) if digits else hashlib.sha1(href.encode()).hexdigest()[:12]
        rows.append({
            "id": jid,
            "title": title,
            "url": href if href.startswith("http") else host + href,
            "location": loc,
            "description": "",
            "_platform": "phenom",
            "_ns": ns,
        })
    return rows


def scrape_phenom(url, search_terms=None):
    """Phenom People career sites — server-rendered /search-jobs/{keyword} HTML.
    Parses job cards (link = title/url, location element or city slug), paginates
    via ?p=N, and searches each keyword for big boards (de-duped). Handles the
    optional locale prefix (L3Harris uses /en/).
    """
    from urllib.parse import quote
    parsed = urlparse(url)
    host = f"{parsed.scheme or 'https'}://{parsed.netloc}"
    # Namespace = registrable domain label (jobs.boeing.com -> "boeing").
    # MUST stay in sync with the id_ns migration in app/database.py.
    hparts = parsed.netloc.split(".")
    ns = hparts[-2] if len(hparts) >= 2 else parsed.netloc
    seg = [p for p in parsed.path.split("/") if p]
    prefix = f"/{seg[0]}" if (seg and len(seg[0]) == 2 and seg[0].isalpha()) else ""

    def _search(term):
        rows = []
        for page in range(1, 11):       # up to 10 pages per term
            u = f"{host}{prefix}/search-jobs"
            if term:
                u += f"/{quote(term)}"
            u += f"?p={page}"
            try:
                r = _get(u, headers=HEADERS, timeout=20)
                r.raise_for_status()
            except Exception as exc:
                log.warning(f"  Phenom: error page {page}: {exc}")
                break
            page_rows = parse_phenom_html(r.text, host, ns)
            if not page_rows:
                break
            rows += page_rows
            if len(page_rows) < 10:
                break
            time.sleep(0.3)
        return rows

    seen, out = set(), []
    for term in (search_terms or [""]):
        for j in _search(term):
            if j["id"] not in seen:
                seen.add(j["id"])
                out.append(j)
        if len(out) >= 1500:
            break
    log.info(f"  Phenom: {len(out)} jobs")
    return out


# ── Gem (jobs.gem.com) ──────────────────────────────────────────────────────

def scrape_gem(url):
    """Gem ATS job boards via the public GraphQL API.

    URL form: https://jobs.gem.com/{slug}. The board slug doubles as the
    GraphQL boardId. Descriptions come from fetch_description (detail query).
    """
    slug = urlparse(url).path.strip("/").split("/")[0]
    if not slug:
        log.info(f"  Gem: no board slug in {url!r}")
        return []
    q = ("query JobBoardList($boardId: String!) { "
         "oatsExternalJobPostings(boardId: $boardId) { jobPostings { "
         "extId title locations { name city isRemote } } } }")
    r = _post(
        "https://jobs.gem.com/api/public/graphql",
        json={"query": q, "variables": {"boardId": slug}},
        timeout=20,
        headers={**HEADERS, "Content-Type": "application/json",
                 "Referer": f"https://jobs.gem.com/{slug}"},
    )
    r.raise_for_status()
    postings = ((r.json().get("data") or {})
                .get("oatsExternalJobPostings") or {}).get("jobPostings") or []
    jobs = []
    for p in postings:
        if not p.get("extId"):
            continue
        loc_parts = []
        for l in (p.get("locations") or []):
            name = (l.get("city") or l.get("name") or "").strip()
            if l.get("isRemote"):
                name = (name + " (Remote)").strip() if name and name.lower() != "remote" else "Remote"
            if name and name not in loc_parts:
                loc_parts.append(name)
        jobs.append({
            "id": p["extId"],
            "title": (p.get("title") or "").strip(),
            "url": f"https://jobs.gem.com/{slug}/{p['extId']}",
            "location": ", ".join(loc_parts),
            "description": "",   # fetched individually via fetch_description
            "_platform": "gem",
            "_slug": slug,
        })
    log.info(f"  Gem: {len(jobs)} jobs")
    return jobs


# ── Dover (app.dover.com) ───────────────────────────────────────────────────

DOVER_API = "https://app.dover.com/api/v1"


def parse_dover_jobs(results, client_name):
    jobs = []
    for p in results:
        if not p.get("id") or not p.get("is_published", True) or p.get("is_sample"):
            continue
        locs = []
        for l in (p.get("locations") or []):
            name = (l.get("name") or (l.get("location_option") or {}).get("display_name") or "").strip()
            if name and name not in locs:
                locs.append(name)
        if p.get("workplace_type") == "REMOTE" and "Remote" not in locs:
            locs.append("Remote")
        jobs.append({
            "id": p["id"],
            "title": (p.get("title") or "").strip(),
            "url": f"https://app.dover.com/apply/{quote(client_name)}/{p['id']}",
            "location": ", ".join(locs),
            "description": "",   # fetched individually via fetch_description
            "_platform": "dover",
        })
    return jobs


def scrape_dover(url):
    """Dover careers pages via the public API.

    URL form: https://app.dover.com/jobs/{slug}. The slug resolves to the
    careers-page id, which keys the jobs list."""
    slug = urlparse(url).path.strip("/").split("/")[-1]
    page = _get(f"{DOVER_API}/careers-page-slug/{slug}", timeout=20, headers=HEADERS).json()
    results = []
    nxt = f"{DOVER_API}/careers-page/{page['id']}/jobs?limit=300&offset=0"
    while nxt and len(results) < 3000:
        data = _get(nxt, timeout=20, headers=HEADERS).json()
        results.extend(data.get("results") or [])
        nxt = data.get("next")
    jobs = parse_dover_jobs(results, page.get("name") or slug)
    log.info(f"  Dover: {len(jobs)} jobs")
    return jobs


# ── LinkedIn ──────────────────────────────────────────────────────────────

def _linkedin_company_id(slug):
    """Extract the numeric LinkedIn company ID from a company slug.
    LinkedIn embeds it in the company page HTML."""
    try:
        resp = _get(
            f"https://www.linkedin.com/company/{slug}/",
            headers={**HEADERS, "Accept-Language": "en-US,en;q=0.9"},
            timeout=10,
        )
        for pat in [
            r'"entityUrn":"urn:li:company:(\d+)"',
            r'"companyId":(\d+)',
            r'"id":(\d+),"universalName":"' + re.escape(slug),
        ]:
            m = re.search(pat, resp.text)
            if m:
                return m.group(1)
    except Exception:
        pass
    return ""


def scrape_linkedin(url):
    """LinkedIn company jobs — public guest API (no login required).

    WARNING: Violates LinkedIn ToS; may break without notice.
    For personal / research use only.

    Accepts:
      https://www.linkedin.com/company/{slug}/jobs/
      https://www.linkedin.com/jobs/search/?f_C={company_id}
    """
    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    company_id = (qs.get("f_C", [""])[0]).strip()

    if not company_id:
        m = re.match(r'/company/([^/]+)', parsed.path)
        if m:
            slug = m.group(1).strip("/")
            company_id = _linkedin_company_id(slug)

    if not company_id:
        log.warning(f"  LinkedIn: cannot determine company ID from {url}")
        return []

    jobs, seen, offset = [], set(), 0
    for _ in range(10):     # 10 requests × ~10 jobs = up to ~100 results
        try:
            resp = _get(
                "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search",
                params={
                    "keywords": "",
                    "location": "United States",
                    "f_C": company_id,
                    "start": offset,
                },
                headers={
                    **HEADERS,
                    "Accept": "text/html,application/xhtml+xml",
                    "Accept-Language": "en-US,en;q=0.9",
                    "Referer": "https://www.linkedin.com/",
                },
                timeout=15,
            )
        except Exception as exc:
            log.warning(f"  LinkedIn: request failed: {exc}")
            break

        if resp.status_code == 429:
            log.info("  LinkedIn: rate-limited — try again later")
            break
        if resp.status_code != 200 or not resp.text.strip():
            break

        soup = BeautifulSoup(resp.text, "html.parser")
        cards = soup.find_all("li")
        if not cards:
            break

        added = 0
        for card in cards:
            a = card.find("a", class_=re.compile(
                r"base-card__full-link|result-card__full-card-link"))
            title_el = card.find(
                ["h3", "h4"],
                class_=re.compile(r"base-search-card__title|result-card__title"))
            loc_el = card.find(
                "span",
                class_=re.compile(
                    r"job-search-card__location|job-result-card__location"))

            if not title_el:
                continue

            title    = title_el.get_text(strip=True)
            job_url  = a.get("href", "").split("?")[0] if a else ""
            location = loc_el.get_text(strip=True) if loc_el else ""

            m = re.search(r"/view/(\d+)/", job_url)
            jid = m.group(1) if m else job_url
            if not jid or jid in seen:
                continue
            seen.add(jid)
            added += 1

            jobs.append({
                "id": jid,
                "title": title,
                "url": job_url,
                "location": location,
                "description": "",
                "_platform": "linkedin",
            })

        if added == 0:
            break
        offset += len(cards)
        time.sleep(0.5)     # be polite

    log.info(f"  LinkedIn: {len(jobs)} jobs")
    return jobs


# ── Dispatcher ────────────────────────────────────────────────────────────

def scrape_workable(url):
    """Workable public widget API.
    URL format: https://apply.workable.com/{slug}/ → slug from first path segment."""
    slug = urlparse(url).path.strip("/").split("/")[0]
    data = _get(
        f"https://apply.workable.com/api/v1/widget/accounts/{slug}",
        timeout=15, headers=HEADERS,
    ).json()
    results = []
    for job in data.get("jobs", []):
        # Workable widget jobs have: shortcode, title, location {city, country, ...},
        # full_title, url. Description is typically NOT in the widget; we accept
        # whatever 'description' or 'full_description' fields show up.
        loc = job.get("location") or {}
        loc_parts = [loc.get(k, "") for k in ("city", "region", "country")]
        location = ", ".join(p for p in loc_parts if p)
        plain = (job.get("full_description") or job.get("description") or "").strip()
        if plain and "<" in plain:
            plain = html_to_text(plain)
        shortcode = job.get("shortcode") or job.get("id") or ""
        results.append({
            "id": str(shortcode),
            "title": job.get("title") or job.get("full_title", ""),
            "url": job.get("url") or f"https://apply.workable.com/{slug}/j/{shortcode}/",
            "location": location,
            "description": plain,
            "_platform": "workable",
            "_slug": slug,
        })
    return results


def scrape_rippling(url):
    """Rippling ATS public board API.
    URL format: https://ats.rippling.com/{slug}/jobs → slug from first path segment."""
    slug = urlparse(url).path.strip("/").split("/")[0]
    data = _get(
        f"https://api.rippling.com/platform/api/ats/v1/board/{slug}/jobs",
        timeout=15, headers=HEADERS,
    ).json()
    # Response is either a list or {items: [...]} / {jobs: [...]}
    if isinstance(data, dict):
        jobs = data.get("items") or data.get("jobs") or data.get("results") or []
    else:
        jobs = data
    results = []
    for job in jobs:
        # Job summary fields: uuid, name, department {label}, url, workLocation {label}
        wl = job.get("workLocation")
        if isinstance(wl, list):
            location = ", ".join(
                (w.get("label", "") if isinstance(w, dict) else str(w)) for w in wl
            )
        elif isinstance(wl, dict):
            location = wl.get("label", "")
        else:
            location = ""
        jid = job.get("uuid") or job.get("id") or ""
        results.append({
            "id": str(jid),
            "title": job.get("name") or job.get("title", ""),
            "url": job.get("url") or f"https://ats.rippling.com/{slug}/jobs/{jid}",
            "location": location,
            "description": "",   # fetched per-job in fetch_description
            "_platform": "rippling",
            "_slug": slug,
        })
    return results


def scrape_manatal(url):
    """Manatal-hosted careers page (careers-page.com).
    URL format: https://www.careers-page.com/{client-slug}"""
    slug = urlparse(url).path.strip("/").split("/")[0]
    results = []
    next_url = f"https://api.manatal.com/open/v3/career-page/{slug}/jobs/"
    pages = 0
    while next_url and pages < 20:   # hard cap so a broken pagination can't loop forever
        r = _get(next_url, timeout=15, headers=HEADERS)
        r.raise_for_status()
        data = r.json()
        for job in data.get("results", []):
            loc_parts = [job.get(p) for p in ("city", "state", "country") if job.get(p)]
            jid = job.get("id") or job.get("hash") or ""
            results.append({
                "id": str(jid),
                "title": job.get("position_name", ""),
                "url": f"https://www.careers-page.com/{slug}/job/{job.get('hash', '')}",
                "location": job.get("location_display") or ", ".join(loc_parts),
                "description": html_to_text(job.get("description", "")),
                "_platform": "manatal",
                "_slug": slug,
            })
        next_url = data.get("next")
        pages += 1
    return results


def scrape_company(company):
    url = company["url"]
    platform = detect_platform(url)
    try:
        if platform == "greenhouse":
            return scrape_greenhouse(url)
        elif platform == "lever":
            return scrape_lever(url)
        elif platform == "ashby":
            return scrape_ashby(url)
        elif platform == "teamtailor":
            return scrape_teamtailor(url)
        elif platform == "icims":
            return scrape_icims(url)
        elif platform == "hadrian":
            return scrape_hadrian(url)
        elif platform == "workday":
            return scrape_workday(url, search_terms=company.get("search_terms"))
        elif platform == "brassring":
            return scrape_brassring(url, search_terms=company.get("search_terms"))
        elif platform == "phenom":
            return scrape_phenom(url, search_terms=company.get("search_terms"))
        elif platform == "gem":
            return scrape_gem(url)
        elif platform == "dover":
            return scrape_dover(url)
        elif platform == "linkedin":
            return scrape_linkedin(url)
        elif platform == "workable":
            return scrape_workable(url)
        elif platform == "rippling":
            return scrape_rippling(url)
        elif platform == "manatal":
            return scrape_manatal(url)
        elif company.get("requires_javascript"):
            return scrape_javascript(url, wait_selector=company.get("wait_selector"))
        else:
            return scrape_generic(url)
    except Exception as exc:
        # Log AND propagate: the runner records the exception text into
        # company_runs.error, which is durable evidence (Fly log retention is
        # too short to capture scheduled-run failures after the fact).
        log.error(f"  ERROR scraping {company['name']}: {exc}")
        raise
