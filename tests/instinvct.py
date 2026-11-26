#!/usr/bin/env python3
"""Remote security-engineering job finder. ONE file, Python 3.10+, no packages.

Sources: Greenhouse, Ashby, Lever, Workday public career-site APIs.
Read-only: never signs in, uploads a resume, or applies. (Workday's public
search is a POST query, same one its career site makes; nothing is submitted.)

Just run it:        python security_job_finder.py
Useful options:     --hours 48   --min-base 160000   --new-only
                    --include-audit   --sources ashby,lever   --lenient-remote
Edit employers:     python security_job_finder.py --init-config   (writes
                    employers.json), edit it, then run with --config employers.json
"""
import argparse
import csv
import datetime as dt
import html
import json
import math
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

UTC = dt.timezone.utc
SOURCES = ('ashby', 'greenhouse', 'lever', 'workday')
PAUSE = 0.5  # seconds between requests; be polite

# ---------------------------------------------------------------------------
# Built-in employer list. (company, board token). Wrong tokens just show up in
# source_errors.csv (usually a 404) and the run keeps going.
# ---------------------------------------------------------------------------
ASHBY = [
    ('Ashby', 'Ashby'), ('1Password', '1password'), ('Angi', 'angi'), ('Headway', 'headway'),
    ('ClickHouse', 'clickhouse'), ('Quora', 'quora'), ('Curri', 'curri'), ('Deepgram', 'deepgram'),
    ('Runpod', 'runpod'), ('Latacora', 'latacora'), ('Lumos', 'lumos'), ('Resend', 'resend'),
    ('Black Forest Labs', 'black-forest-labs'), ('SentiLink', 'sentilink'),
    ('Lumin Digital', 'lumin-digital'), ('Vanta', 'vanta'), ('Drata', 'drata'),
    ('LiveKit', 'livekit'), ('Baseten', 'baseten'), ('Perplexity', 'perplexity'),
    ('Supabase', 'supabase'), ('Vercel', 'vercel'), ('Notion', 'notion'), ('Replit', 'replit'),
    ('Docker', 'docker'), ('Zapier', 'zapier'), ('Deel', 'deel'), ('Sentry', 'sentry'),
    ('Cohere', 'cohere'), ('Harvey', 'harvey'), ('OpenAI', 'openai'), ('Modal', 'modal'),
    ('Crusoe', 'crusoe'), ('Ramp', 'ramp'), ('Rain', 'rain'), ('E2B', 'e2b'), ('Exa', 'exa'),
    ('Allium', 'allium'), ('Sardine', 'sardine'), ('Doppel', 'doppel'), ('Semgrep', 'semgrep'),
    ('Socket', 'socket'), ('AIOS', 'aios'), ('LiteLLM', 'litellm'),
]
GREENHOUSE = [
    ('Cloudflare', 'cloudflare'), ('Okta', 'okta'), ('Huntress', 'huntress'),
    ('Tenable', 'tenableinc'), ('Chainguard', 'chainguard'), ('Coinbase', 'coinbase'),
    ('Affirm', 'affirm'), ('Databricks', 'databricks'), ('Zscaler', 'zscaler'), ('Oura', 'oura'),
    ('Datadog', 'datadog'), ('PagerDuty', 'pagerduty'), ('MongoDB', 'mongodb'),
    ('Stripe', 'stripe'), ('Reddit', 'reddit'), ('Discord', 'discord'), ('Elastic', 'elastic'),
    ('Fivetran', 'fivetran'), ('Lyft', 'lyft'), ('Airbnb', 'airbnb'), ('Twilio', 'twilio'),
    ('Instacart', 'instacart'), ('Robinhood', 'robinhood'), ('Samsara', 'samsara'),
    ('LaunchDarkly', 'launchdarkly'), ('Liftoff', 'liftoff'), ('WeightWatchers', 'ww'),
    ('PrizePicks', 'prizepicks'), ('CoreWeave', 'coreweave'), ('Buildkite', 'buildkite'),
    ('Webflow', 'webflow'), ('Braze', 'braze'), ('Ripple', 'ripple'), ('Pinterest', 'pinterest'),
    ('GitLab', 'gitlab'), ('Dropbox', 'dropbox'), ('DoorDash', 'doordashusa'),
]
LEVER = [('Palantir', 'palantir'), ('Plaid', 'plaid'), ('Spotify', 'spotify')]
# (company, host, site) - host/site come from the careers-page URL:
# https://<host>/<locale>/<site>
WORKDAY = [
    ('NVIDIA', 'nvidia.wd5.myworkdayjobs.com', 'NVIDIAExternalCareerSite'),
    ('Adobe', 'adobe.wd5.myworkdayjobs.com', 'external_experienced'),
    ('Salesforce', 'salesforce.wd12.myworkdayjobs.com', 'External_Career_Site'),
    ('Workday', 'workday.wd5.myworkdayjobs.com', 'Workday'),
    ('Zoom', 'zoom.wd5.myworkdayjobs.com', 'Zoom'),
    ('Mastercard', 'mastercard.wd1.myworkdayjobs.com', 'CorporateCareers'),
    ('Capital One', 'capitalone.wd12.myworkdayjobs.com', 'Capital_One'),
    ('Dell', 'dell.wd1.myworkdayjobs.com', 'External'),
    ('Intel', 'intel.wd1.myworkdayjobs.com', 'External'),
    ('Autodesk', 'autodesk.wd1.myworkdayjobs.com', 'Ext'),
    ('Palo Alto Networks', 'paloaltonetworks.wd1.myworkdayjobs.com', 'External'),
]


def default_config():
    emp = [dict(company=c, source='ashby', board=b) for c, b in ASHBY]
    emp += [dict(company=c, source='greenhouse', board=b) for c, b in GREENHOUSE]
    emp += [dict(company=c, source='lever', board=b) for c, b in LEVER]
    emp += [dict(company=c, source='workday', host=h, site=s) for c, h, s in WORKDAY]
    return {'excluded_employers': ['CrowdStrike'], 'employers': emp}


# ---------------------------------------------------------------------------
# Filters. Security *engineering* only; ambiguous data goes to review.
# ---------------------------------------------------------------------------
SECURITY = re.compile(
    r'\b(security|cybersecurity|cyber|infosec|appsec|devsecops|threat|detection|'
    r'incident response|vulnerability|pentest|penetration|red team|grc|soc|iam|'
    r'identity and access)\b', re.I)
ENGINEER = re.compile(r'\b(engineer|engineering|devsecops|developer)\b', re.I)
EXCLUDED = re.compile(
    r'\b(staff|principal|manager|distinguished|director|head|chief|vp|'
    r'vice president|intern|internship)\b', re.I)
NON_TECH = re.compile(
    r'\b(physical|guard|officer|sales|account executive|marketing|recruiter|attorney|'
    r'securities|customer success|solutions engineer|support engineer|technical account|'
    r'presales|pre-sales)\b', re.I)
US = re.compile(
    r'\bunited states\b|\busa\b|\bu\.s\.(?!\w)|'
    r'\bremote[\s,\-–—(/]*(?:us|u\.s\.)(?!\w)|(?<!\w)(?:us|u\.s\.)[\s,\-–—)]*remote\b', re.I)
US_COUNTRIES = {'united states', 'usa', 'us', 'u.s.', 'u.s.a.', 'united states of america'}
GEO = re.compile(
    r'\b(eligible states|following states|approved states|reside in|residents of|'
    r'based in|must live|must be located|only in|excluding|except|not available in|'
    r'time zones?|timezones?|eastern time|pacific time|central time)\b', re.I)
OFFICE = re.compile(
    r'\b(hybrid|on[- ]site|in[- ]office|office attendance|days? (?:a|per|each) week|'
    r'relocat(?:e|ion))\b', re.I)
ANNUAL_RANGE = re.compile(
    r'(?P<a>\$\s*\d[\d,]*(?:\.\d+)?\s*[kK]?)\s*(?:-|–|—|to)\s*'
    r'(?P<b>\$?\s*\d[\d,]*(?:\.\d+)?\s*[kK]?)')

FIELDS = ['company', 'title', 'source', 'job_id', 'url', 'location', 'published_at_utc',
          'date_basis', 'salary_floor_usd', 'salary_ceiling_usd', 'salary_evidence',
          'screen_status', 'review_reasons', 'fit_status', 'retrieved_at_utc']


def title_ok(title):
    return bool(SECURITY.search(title) and ENGINEER.search(title)
                and not NON_TECH.search(title) and not EXCLUDED.search(title))


class Blocked(Exception):
    """Host returned 403/429. We stop hitting that host instead of working around it."""

    def __init__(self, msg, host):
        super().__init__(msg)
        self.host = host


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def text(value):
    value = html.unescape(html.unescape(str(value or '')))
    value = re.sub(r'<[^>]+>', ' ', value)
    return re.sub(r'\s+', ' ', value).strip()


def parse_date(value):
    if not value:
        return None
    try:
        d = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return d.astimezone(UTC) if d.tzinfo else None
    except (TypeError, ValueError):
        return None


def money(value):
    s = re.sub(r'[$,\s]', '', value)
    return float(s[:-1]) * 1000 if s.lower().endswith('k') else float(s)


def is_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def fetch_json(url, payload=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    headers = {'User-Agent': 'PublicSecurityJobFinder/3.0 (personal read-only job search)',
               'Accept': 'application/json'}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:  # no retries, no workarounds
        if e.code in (403, 429):
            raise Blocked(f'HTTP {e.code} from {url}', urllib.parse.urlparse(url).netloc) from e
        raise


def safe_cell(value):
    s = '' if value is None else str(value)
    return "'" + s if s.lstrip().startswith(('=', '+', '-', '@', '\t', '\r')) else s


def write_csv(path, rows, fields=FIELDS):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        for row in rows:
            w.writerow({k: safe_cell(row.get(k, '')) for k in fields})


# ---------------------------------------------------------------------------
# Salary: lowest tier wins; unverified numbers are flagged for a human.
# Returns (floor, ceiling, evidence, verified)
# ---------------------------------------------------------------------------
def salary(raw, body):
    comps = []
    c = raw.get('compensation') or {}
    comps.extend(c.get('summaryComponents') or [])
    for tier in c.get('compensationTiers') or []:
        comps.extend(tier.get('components') or [])
    ranges = [(x['minValue'], x['maxValue']) for x in comps
              if x.get('compensationType') == 'Salary' and x.get('currencyCode') == 'USD'
              and x.get('interval') == '1 YEAR' and is_num(x.get('minValue')) and is_num(x.get('maxValue'))]
    if ranges:
        return (min(a for a, _ in ranges), max(b for _, b in ranges),
                'Structured annual USD Salary (Ashby); lowest of all supplied tiers', True)

    sr = raw.get('salaryRange') or {}  # Lever
    if (sr.get('currency') == 'USD' and 'year' in str(sr.get('interval', '')).lower()
            and is_num(sr.get('min')) and is_num(sr.get('max'))):
        return sr['min'], sr['max'], 'Structured annual USD range (Lever)', True

    gh = []  # Greenhouse pay_input_ranges: cents; interval/base not stated
    for r in raw.get('pay_input_ranges') or []:
        if r.get('currency_type') == 'USD' and is_num(r.get('min_cents')) and is_num(r.get('max_cents')):
            a, b = r['min_cents'] / 100, r['max_cents'] / 100
            if 20000 <= a <= b <= 2000000:
                gh.append((a, b))
    if gh:
        return (min(a for a, _ in gh), max(b for _, b in gh),
                'Greenhouse pay range; interval and base-vs-total not stated, verify', False)

    found = []  # text: needs explicit base/annual context and a $ sign
    for m in ANNUAL_RANGE.finditer(body):
        ctx = body[max(0, m.start() - 95):min(len(body), m.end() + 95)]
        if not re.search(r'base (?:annual )?salary|annual base|base pay', ctx, re.I):
            continue
        if re.search(r'\b(hour|hourly|month|monthly|cad|canadian|aud|total compensation|'
                     r'including equity|inc equity|ote)\b', ctx, re.I):
            continue
        try:
            a, b = money(m['a']), money(m['b'])
        except ValueError:
            continue
        if 20000 <= a <= b <= 2000000:
            found.append((a, b, ctx))
    if found:
        return (min(x[0] for x in found), max(x[1] for x in found),
                'Text base-salary estimate, currency/geographic scope needs review: '
                + ' | '.join(x[2] for x in found), False)
    return None, None, 'No unambiguous annual USD base range parsed', False


# ---------------------------------------------------------------------------
# Normalizers: every source becomes the same row shape.
# ---------------------------------------------------------------------------
def normalize(source, company, j):
    if source == 'greenhouse':
        return dict(company=company, title=j.get('title', ''), source=source,
                    job_id=str(j.get('id', '')), url=j.get('absolute_url', ''),
                    location=(j.get('location') or {}).get('name', ''),
                    published_at_utc=j.get('first_published', ''), date_basis='first_published',
                    _body=text(j.get('content', '')), _raw=j, _workplace='', _country='')
    if source == 'lever':
        created = j.get('createdAt')
        iso = dt.datetime.fromtimestamp(created / 1000, UTC).isoformat() if is_num(created) else ''
        wp = {'remote': 'Remote', 'hybrid': 'Hybrid', 'on-site': 'OnSite'}.get(
            str(j.get('workplaceType', '')).lower(), '')
        country = 'United States' if str(j.get('country', '')).upper() == 'US' else (j.get('country') or '')
        body = text(j.get('descriptionPlain', '')) + ' ' + text(j.get('additionalPlain', ''))
        return dict(company=company, title=j.get('text', ''), source=source,
                    job_id=str(j.get('id', '')), url=j.get('hostedUrl', ''),
                    location=(j.get('categories') or {}).get('location', ''),
                    published_at_utc=iso, date_basis='first_published',
                    _body=body.strip(), _raw=j, _workplace=wp, _country=country)
    return dict(company=company, title=j.get('title', ''), source=source,  # ashby
                job_id=str(j.get('id', '')), url=j.get('jobUrl', ''),
                location=j.get('location', ''), published_at_utc=j.get('publishedAt', ''),
                date_basis='last_published_not_original',
                _body=text(j.get('descriptionPlain') or j.get('descriptionHtml', '')),
                _raw=j, _workplace=j.get('workplaceType', ''),
                _country=((j.get('address') or {}).get('postalAddress') or {}).get('addressCountry', ''))


def workday_age_days(posted_on):
    s = str(posted_on or '').lower()
    if 'today' in s:
        return 0
    if 'yesterday' in s:
        return 1
    m = re.search(r'(\d+)\+?\s*days?\s*ago', s)
    return int(m.group(1)) if m else None


def normalize_workday(company, host, site, posting, detail):
    info = (detail or {}).get('jobPostingInfo') or {}
    start = info.get('startDate') or ''
    published = start + 'T00:00:00+00:00' if re.fullmatch(r'\d{4}-\d{2}-\d{2}', start) else ''
    rt = str(info.get('remoteType') or '').lower()
    wp = 'Remote' if 'remote' in rt else 'Hybrid' if ('hybrid' in rt or 'flex' in rt) else \
        'OnSite' if ('site' in rt or 'office' in rt) else ''
    path = posting.get('externalPath', '')
    country = (info.get('country') or {}).get('descriptor', '') if isinstance(info.get('country'), dict) else ''
    loc = info.get('location') or posting.get('locationsText', '')
    extra = info.get('additionalLocations')
    if isinstance(extra, list) and extra:
        loc = loc + '; ' + '; '.join(str(x) for x in extra)
    return dict(company=company, title=info.get('title') or posting.get('title', ''), source='workday',
                job_id=str(info.get('jobReqId') or path.rsplit('_', 1)[-1]),
                url=info.get('externalUrl') or f'https://{host}/en-US/{site}{path}',
                location=loc, published_at_utc=published, date_basis='workday_start_date',
                _body=text(info.get('jobDescription', '')), _raw=info,
                _workplace=wp, _country=country)


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------
def classify(row, now, hours, floor, excluded_employers, home_state, lenient_remote):
    r = row.copy()
    title, body, loc = r['title'], r['_body'], r['location']
    reasons, reject = [], []
    if r['company'].casefold() in {x.casefold() for x in excluded_employers}:
        reject.append('Excluded employer')
    if EXCLUDED.search(title):
        reject.append('Excluded level/title')
    if not title_ok(title):
        reject.append('Not a supported security-engineering title')

    published = parse_date(r['published_at_utc'])
    cutoff = now - dt.timedelta(hours=hours)
    if r['date_basis'] == 'workday_start_date':  # day-granular date: compare by day
        cutoff = cutoff.replace(hour=0, minute=0, second=0, microsecond=0)
    if not published:
        reasons.append('Publication date missing/unparseable; updated_at is not used')
    elif published > now:
        reasons.append('Source timestamp is in the future')
    elif published < cutoff:
        reject.append('Outside posting window')
    if r['date_basis'] == 'workday_start_date':
        reasons.append('Workday start date is day-granular, not proof of original posting date')
    elif r['date_basis'] != 'first_published':
        reasons.append('Last-published timestamp cannot establish original posting age')
    r['published_at_utc'] = published.isoformat() if published else ''

    low, high, evidence, verified = salary(r['_raw'], body)
    r['salary_floor_usd'], r['salary_ceiling_usd'], r['salary_evidence'] = low, high, evidence
    if low is None:
        reasons.append('Annual USD base pay needs verification')
    elif low < floor:
        reject.append('Posted/parsed base floor below threshold')
    elif not verified:
        reasons.append('Pay needs currency, base and tier confirmation')

    # Solely remote: hybrid/on-site is rejected; remote must be explicit.
    wp = r.get('_workplace', '')
    if wp in ('Hybrid', 'OnSite') or re.search(r'\bhybrid\b', loc, re.I):
        reject.append('Employer workplace type is hybrid/on-site')
    elif not (wp == 'Remote' or re.search(r'\bremote\b', loc, re.I)):
        (reasons if lenient_remote else reject).append('Fully remote not explicit in location metadata')

    country_us = str(r.get('_country', '')).strip().casefold() in US_COUNTRIES
    if not US.search(loc) and not country_us:
        reasons.append('US hiring eligibility not explicit in metadata')
    if OFFICE.search(body):
        reasons.append('Possible office/relocation requirement: inspect full description')
    if GEO.search(body):
        reasons.append(f'Geographic/timezone restriction: confirm {home_state} eligibility')
    if r.get('_country') and not country_us and not US.search(loc):
        reject.append('Non-US primary listing without explicit US location')

    r['fit_status'] = 'NOT SCORED: manually compare core duties with truthful resume; require >=60%'
    closer = (f'Confirm {home_state} eligibility, original posting history, '
              'regular/senior IC scope and >=60% resume fit before applying')
    if reject:
        r['screen_status'] = 'REJECTED'
        r['review_reasons'] = '; '.join(dict.fromkeys(reject + reasons))
    else:
        r['screen_status'] = 'AUTOMATED SCREEN ONLY' if not reasons else 'NEEDS EVIDENCE'
        r['review_reasons'] = '; '.join(dict.fromkeys(reasons + [closer]))
    r['retrieved_at_utc'] = now.isoformat()
    return r


# ---------------------------------------------------------------------------
# Collection per source
# ---------------------------------------------------------------------------
def validate(config):
    if not isinstance(config, dict) or not isinstance(config.get('employers'), list):
        raise ValueError('Config must contain an employers list')
    for e in config['employers']:
        src = e.get('source')
        if src not in SOURCES or not e.get('company'):
            raise ValueError('Each employer needs company and source (' + '/'.join(SOURCES) + ')')
        if src == 'workday':
            if (not re.fullmatch(r'[A-Za-z0-9-]+\.wd\d+\.myworkdayjobs\.com', e.get('host', ''))
                    or not re.fullmatch(r'[A-Za-z0-9_-]+', e.get('site', ''))):
                raise ValueError('Workday employers need host (x.wdN.myworkdayjobs.com) and site')
        elif not re.fullmatch(r'[A-Za-z0-9_-]+', e.get('board', '')):
            raise ValueError('board token may only use letters, digits, underscore or hyphen')


def employer_key(e):
    return (e['source'], e['host'] + '/' + e['site']) if e['source'] == 'workday' else (e['source'], e['board'])


def employer_host(e):
    return {'greenhouse': 'boards-api.greenhouse.io', 'ashby': 'api.ashbyhq.com',
            'lever': 'api.lever.co'}.get(e['source']) or e.get('host', '')


def board_url(source, board):
    if source == 'greenhouse':
        return 'https://boards-api.greenhouse.io/v1/boards/' + board + '/jobs?content=true'
    if source == 'lever':
        return 'https://api.lever.co/v0/postings/' + board + '?mode=json'
    return 'https://api.ashbyhq.com/posting-api/job-board/' + board + '?includeCompensation=true'


def collect_standard(e, now, hours, errors):
    source, company, board = e['source'], e['company'], e['board']
    data = fetch_json(board_url(source, board))
    jobs = data if (source == 'lever' and isinstance(data, list)) else (
        data.get('jobs') if isinstance(data, dict) else None)
    if not isinstance(jobs, list):
        raise ValueError('Unexpected response: jobs array missing')
    window_start = now - dt.timedelta(hours=hours)
    rows = []
    for j in jobs:
        if j.get('isListed') is False:
            continue
        row = normalize(source, company, j)
        if not title_ok(row['title']):
            continue
        row['_key'] = f"{source}|{board}|{j.get('internal_job_id') or j.get('id') or row['url']}"
        pub = parse_date(row['published_at_utc'])
        if source == 'greenhouse' and pub and window_start <= pub <= now:
            time.sleep(PAUSE)  # structured pay only for a recent lead
            durl = ('https://boards-api.greenhouse.io/v1/boards/' + board + '/jobs/'
                    + urllib.parse.quote(str(j['id']), safe='') + '?pay_transparency=true')
            try:
                detail = fetch_json(durl)
                if detail.get('content'):
                    row['_body'] = text(detail['content'])
                row['_raw'] = dict(row['_raw'], pay_input_ranges=detail.get('pay_input_ranges'))
            except Blocked:
                raise
            except (OSError, ValueError) as ex:
                errors.append(dict(company=company, source=source, endpoint=durl, error=str(ex)))
        rows.append(row)
    return rows


def collect_workday(e, now, hours, errors):
    company, host, site = e['company'], e['host'], e['site']
    api = f"https://{host}/wday/cxs/{host.split('.')[0]}/{site}"
    max_days = math.ceil(hours / 24)
    rows, offset = [], 0
    for _page in range(5):  # up to 100 search hits per employer
        data = fetch_json(api + '/jobs', {'appliedFacets': {}, 'limit': 20, 'offset': offset,
                                          'searchText': 'security engineer'})
        postings = data.get('jobPostings') if isinstance(data, dict) else None
        if not isinstance(postings, list):
            raise ValueError('Unexpected response: jobPostings missing')
        for p in postings:
            if not title_ok(p.get('title', '')):
                continue
            days = workday_age_days(p.get('postedOn'))
            if days is not None and days > max_days:
                continue
            path = p.get('externalPath', '')
            time.sleep(PAUSE)
            detail = None
            try:
                detail = fetch_json(api + path)
            except Blocked:
                raise
            except (OSError, ValueError) as ex:
                errors.append(dict(company=company, source='workday', endpoint=api + path, error=str(ex)))
            row = normalize_workday(company, host, site, p, detail)
            row['_key'] = f'workday|{host}/{site}|{path}'
            rows.append(row)
        if len(postings) < 20:
            break
        offset += 20
        time.sleep(PAUSE)
    return rows


def load_state(path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main(argv=None):
    for stream in (sys.stdout, sys.stderr):  # avoid crashes on odd Windows consoles
        try:
            stream.reconfigure(errors='replace')
        except (AttributeError, ValueError):
            pass
    here = Path(__file__).resolve().parent
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--config', type=Path, help='Optional employers.json (default: built-in list)')
    p.add_argument('--hours', type=float, default=72)
    p.add_argument('--min-base', type=float, default=150000)
    p.add_argument('--out', type=Path, default=here / 'results')
    p.add_argument('--home-state', default='Illinois')
    p.add_argument('--sources', default=','.join(SOURCES), help='Comma list, e.g. ashby,lever')
    p.add_argument('--new-only', action='store_true', help='Skip jobs surfaced in earlier runs')
    p.add_argument('--lenient-remote', action='store_true',
                   help='Send not-explicitly-remote jobs to review instead of rejecting them')
    p.add_argument('--include-audit', action='store_true', help='Also write rejected_audit.csv')
    p.add_argument('--init-config', action='store_true', help='Write employers.json and exit')
    args = p.parse_args(argv)

    if args.init_config:
        target = here / 'employers.json'
        if target.exists():
            print(f'{target} already exists; not overwriting.', file=sys.stderr)
            return 2
        target.write_text(json.dumps(default_config(), indent=2), encoding='utf-8')
        print('Wrote', target)
        return 0
    if args.hours <= 0 or args.min_base <= 0:
        p.error('hours and min-base must be positive')
    wanted = {s.strip().lower() for s in args.sources.split(',') if s.strip()}
    if not wanted <= set(SOURCES):
        p.error('--sources must be from: ' + ', '.join(SOURCES))

    try:
        if args.config:
            config = json.loads(args.config.read_text(encoding='utf-8-sig'))
        else:
            config = default_config()
        validate(config)
    except (OSError, ValueError, KeyError, TypeError) as e:
        print('Configuration error:', e, file=sys.stderr)
        return 2

    now = dt.datetime.now(UTC)
    folder = args.out / now.strftime('%Y%m%d-%H%M%S-%fZ')
    folder.mkdir(parents=True, exist_ok=False)
    state_path = args.out / 'seen.json'
    state = load_state(state_path)
    excluded = config.get('excluded_employers', ['CrowdStrike'])
    employers = [e for e in config['employers'] if e['source'] in wanted]

    screened, review, audit, errors = [], [], [], []
    done, seen, blocked_hosts = set(), set(), set()
    for i, e in enumerate(employers, 1):
        key = employer_key(e)
        if key in done:
            continue
        done.add(key)
        host = employer_host(e)
        print(f"[{i}/{len(employers)}] {e['company']} ({e['source']})", flush=True)
        if host in blocked_hosts:
            errors.append(dict(company=e['company'], source=e['source'], endpoint=host,
                               error='Skipped: host previously returned 403/429'))
            continue
        try:
            rows = (collect_workday if e['source'] == 'workday' else collect_standard)(
                e, now, args.hours, errors)
            for row in rows:
                if row['_key'] in seen:
                    continue
                seen.add(row['_key'])
                row = classify(row, now, args.hours, args.min_base, excluded, args.home_state,
                               args.lenient_remote)
                if row['screen_status'] == 'REJECTED':
                    audit.append(row)
                    continue
                if args.new_only and row['_key'] in state:
                    continue
                state.setdefault(row['_key'], now.isoformat())
                (screened if row['screen_status'] == 'AUTOMATED SCREEN ONLY' else review).append(row)
        except Blocked as ex:
            blocked_hosts.add(ex.host)
            errors.append(dict(company=e['company'], source=e['source'], endpoint=ex.host, error=str(ex)))
            print(f'  Access challenge/rate limit from {ex.host}: not retrying, skipping that host.',
                  file=sys.stderr)
        except (OSError, ValueError, KeyError, TypeError) as ex:
            errors.append(dict(company=e['company'], source=e['source'], endpoint=host, error=str(ex)))
        time.sleep(PAUSE)

    def newest_first(r):
        d = parse_date(r['published_at_utc'])
        return (-(d.timestamp()) if d else float('inf'), r['company'].casefold(), r['title'])

    for rows in (screened, review, audit):
        rows.sort(key=newest_first)
    write_csv(folder / 'screened_candidates.csv', screened)
    write_csv(folder / 'needs_evidence.csv', review)
    write_csv(folder / 'source_errors.csv', errors, ['company', 'source', 'endpoint', 'error'])
    if args.include_audit:
        write_csv(folder / 'rejected_audit.csv', audit)
    try:
        state_path.write_text(json.dumps(state, indent=2), encoding='utf-8')
    except OSError as ex:
        print('Could not save seen.json:', ex, file=sys.stderr)

    summary = {
        'as_of_utc': now.isoformat(), 'window_start_utc': (now - dt.timedelta(hours=args.hours)).isoformat(),
        'hours': args.hours, 'min_annual_usd_base': args.min_base, 'remote_only': True,
        'new_only': args.new_only, 'employers_attempted': len(done),
        'automated_screen_only': len(screened), 'needs_evidence': len(review),
        'rejected_security_rows': len(audit), 'source_errors': len(errors),
        'important': ('NO verified matches or applications. Human verification of original '
                      f'posting, {args.home_state} eligibility and >=60% truthful resume fit is '
                      'required. Empty results do not mean no jobs exist.')}
    (folder / 'summary.json').write_text(json.dumps(summary, indent=2), encoding='utf-8')

    print('\n=== Leads (verify each before applying) ===')
    for r in screened + review:
        print(f"[{r['screen_status']}] {r['company']} - {r['title']}\n    {r['url']}")
    if not (screened or review):
        print('(none in this window - widen with --hours 168 or --lenient-remote)')
    print('\n' + json.dumps(summary, indent=2))
    print('Saved to:', folder.resolve())
    return 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\nStopped. Run again to create a new timestamped result folder.')
        sys.exit(130)