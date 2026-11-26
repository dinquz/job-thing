const REFRESH_MS = 20_000;
const PAGE_SIZE = 25;

const state = {
  jobs: [],
  meta: null,
  loading: false,
  page: 1,
};

const $ = (id) => document.getElementById(id);

const ui = {
  tbody: $('jobs'),
  tableWrap: document.querySelector('.jobs')?.closest('.table-wrap'),
  empty: $('empty'),
  emptyCopy: $('empty-copy'),
  error: $('board-error'),
  loading: $('loading'),
  refresh: $('refresh'),
  updated: $('updated'),
  search: $('search'),
  freshOnly: $('freshOnly'),
  extendedOnly: $('extendedOnly'),
  payOnly: $('payOnly'),
  sourceFilter: $('sourceFilter'),
  companyFilter: $('companyFilter'),
  categoryFilter: $('categoryFilter'),
  ageFilter: $('ageFilter'),
  sort: $('sort'),
  autoReload: $('autoReload'),
  kpiTotal: $('kpi-total'),
  kpiFresh: $('kpi-fresh'),
  kpiExtended: $('kpi-extended'),
  kpiArchived: $('kpi-archived'),
  kpiSources: $('kpi-sources'),
  kpiSourcesHint: $('kpi-sources-hint'),
  kpiLast: $('kpi-last'),
  kpiLastHint: $('kpi-last-hint'),
  healthBody: $('health-body'),
  reportName: $('report-name'),
  reportPanel: $('report-panel'),
  reportWindow: $('report-window'),
  funnel: $('funnel'),
  reportDetails: $('report-details'),
  reportNotes: $('report-notes'),
  resultSummary: $('result-summary'),
  pager: $('pager'),
  pageLabel: $('page-label'),
  prev: $('prev'),
  next: $('next'),
  hiddenSummary: $('hidden-summary'),
  applyModal: $('apply-modal'),
  applyTitle: $('apply-title'),
  applySubtitle: $('apply-subtitle'),
  applyStatus: $('apply-status'),
  applyMissing: $('apply-missing'),
  applyFilled: $('apply-filled'),
  applySensitive: $('apply-sensitive'),
  applySkipped: $('apply-skipped'),
  applyScreenshot: $('apply-screenshot'),
  applyNote: $('apply-note'),
  applyClose: $('apply-close'),
  applyCloseBrowser: $('apply-close-browser'),
  profileOpen: $('profile-open'),
  profileModal: $('profile-modal'),
  profileModalStatus: $('profile-modal-status'),
  profileModalBody: $('profile-modal-body'),
  profileModalClose: $('profile-modal-close'),
};

let timer = null;
let applyTimer = null;
let applyAttemptId = null;
let profileController = null;

/* ------------------------------------------------------------------ utils */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function formatPay(raw) {
  const text = (raw || '').trim();
  if (!text) return null;
  if (/[$€£]/.test(text)) return text;
  if (!/\d/.test(text)) return text;
  return text.replace(/\d/, (digit) => `$${digit}`);
}

function makeLink(job) {
  let href = (job.url || '').trim();
  if (!href) return null;
  if (!/^https?:\/\//i.test(href)) href = `https://${href}`;
  try {
    return new URL(href).toString();
  } catch {
    return null;
  }
}

const dateFormatter = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
});

const timeFormatter = new Intl.DateTimeFormat(undefined, {
  hour: 'numeric',
  minute: '2-digit',
});

const dateTimeFormatter = new Intl.DateTimeFormat(undefined, {
  month: 'short',
  day: 'numeric',
  year: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
});

function parseDate(value) {
  if (!value) return null;
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

function ageText(hours) {
  if (hours === null || hours === undefined) return 'Unknown';
  if (hours < 1) return 'Just now';
  if (hours < 24) return `${Math.max(1, Math.round(hours))}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 14) return `${days}d ago`;
  return `${Math.floor(days / 7)}w ago`;
}

function relativeTime(value) {
  const date = parseDate(value);
  if (!date) return '—';
  const hours = (Date.now() - date.getTime()) / 3_600_000;
  if (hours < 1) return 'Just now';
  if (hours < 24) return `${Math.round(hours)}h ago`;
  return `${Math.floor(hours / 24)}d ago`;
}

function exactDate(job) {
  const date = parseDate(job.posted_at);
  if (!date) return job.posted_label || 'Date unavailable';
  const hasTime = (job.date_precision || '').toLowerCase().includes('exact');
  return hasTime ? dateTimeFormatter.format(date) : dateFormatter.format(date);
}

function sourceName(platform) {
  const labels = {
    workday: 'Workday',
    greenhouse: 'Greenhouse',
    lever: 'Lever',
    ashby: 'Ashby',
  };
  const key = (platform || '').toLowerCase();
  return labels[key] || (key ? key[0].toUpperCase() + key.slice(1) : 'Direct');
}

function categoryOf(job) {
  const title = (job.title || '').toLowerCase();
  if (/\b(security|cyber|soc|detection|incident|vulnerab|threat|appsec|devsecops)\b/.test(title)) {
    return 'Security';
  }
  if (/\b(data|machine learning|ml|ai|scientist|analytics|research)\b/.test(title)) {
    return 'Data / AI';
  }
  if (/\b(engineer|developer|software|architect|sre|platform|infrastructure|devops|cloud)\b/.test(title)) {
    return 'Engineering';
  }
  return 'Other';
}

const CATEGORY_ORDER = ['Security', 'Engineering', 'Data / AI', 'Other'];

function statusInfo(status) {
  const map = {
    healthy: { label: 'Healthy', className: 'status--healthy' },
    degraded: { label: 'Degraded', className: 'status--warning' },
    warning: { label: 'Warning', className: 'status--warning' },
    rate_limited: { label: 'Rate limited', className: 'status--rate-limited' },
    truncated: { label: 'Truncated', className: 'status--truncated' },
    failed: { label: 'Failed', className: 'status--failed' },
    not_configured: { label: 'Not configured', className: 'status--muted' },
    unknown: { label: 'Unavailable', className: 'status--muted' },
  };
  return map[status] || { label: status || 'Unknown', className: 'status--muted' };
}

function matchesSearch(job, tokens) {
  if (tokens.length === 0) return true;
  const haystack = [
    job.title,
    job.company,
    job.location,
    job.description,
    job.source,
    job.employment_type,
    categoryOf(job),
  ]
    .join(' ')
    .toLowerCase();
  return tokens.every((token) => haystack.includes(token));
}

/* ---------------------------------------------------------------- filters */

function populateSelect(select, values, allLabel) {
  const current = select.value;
  const options = [new Option(allLabel, '')];
  for (const value of values) {
    const label = value.label ?? value;
    options.push(new Option(label, value.value ?? value));
  }
  select.replaceChildren(...options);
  if ([...select.options].some((option) => option.value === current)) {
    select.value = current;
  }
}

function populateFilters() {
  const platforms = [...new Set(state.jobs.map((job) => job.platform).filter(Boolean))];
  const platformOrder = ['workday', 'greenhouse', 'lever', 'ashby'];
  platforms.sort((a, b) => {
    const ai = platformOrder.indexOf(a);
    const bi = platformOrder.indexOf(b);
    return (ai === -1 ? 99 : ai) - (bi === -1 ? 99 : bi) || a.localeCompare(b);
  });
  populateSelect(
    ui.sourceFilter,
    platforms.map((platform) => ({ value: platform, label: sourceName(platform) })),
    'All',
  );

  const companies = [...new Set(state.jobs.map((job) => job.company).filter(Boolean))];
  companies.sort((a, b) => a.localeCompare(b));
  populateSelect(ui.companyFilter, companies, 'All');

  const categories = CATEGORY_ORDER.filter((category) =>
    state.jobs.some((job) => categoryOf(job) === category),
  );
  populateSelect(ui.categoryFilter, categories, 'All');
}

function filteredJobs() {
  const tokens = ui.search.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const freshOnly = ui.freshOnly.checked;
  const extendedOnly = ui.extendedOnly.checked;
  const payOnly = ui.payOnly.checked;
  const source = ui.sourceFilter.value;
  const company = ui.companyFilter.value;
  const category = ui.categoryFilter.value;
  const ageFilter = ui.ageFilter.value;

  const filtered = state.jobs.filter((job) => {
    if (source && job.platform !== source) return false;
    if (company && job.company !== company) return false;
    if (category && categoryOf(job) !== category) return false;
    if (payOnly && !job.has_pay) return false;
    if (extendedOnly && !job.extended_lookback) return false;
    if (ageFilter && job.age_bucket !== ageFilter) return false;
    // Fresh-only means "inside the configured source window": standard
    // postings <=72h plus NVIDIA's 14-day extended window.  Archived rows
    // only appear when the toggle is off or the age filter asks for them.
    if (
      freshOnly &&
      ageFilter !== 'archived' &&
      (job.age_bucket === 'archived' || job.age_bucket === 'unknown')
    ) {
      return false;
    }
    return matchesSearch(job, tokens);
  });

  const byTitle = (a, b) => a.title.localeCompare(b.title) || a.company.localeCompare(b.company);
  const time = (job) => (job.posted_at ? Date.parse(job.posted_at) : Number.NEGATIVE_INFINITY);
  // Prefer the scraper's Relevance column; fall back to the title-derived
  // category for older exports that predate it.
  const relevanceRank = (job) => {
    const value = (job.relevance || '').toLowerCase();
    if (value === 'strong') return 0;
    if (value === 'weak') return 1;
    if (value === 'irrelevant') return 3;
    return categoryOf(job) === 'Security' ? 0 : 2;
  };
  const sorters = {
    relevant: (a, b) =>
      relevanceRank(a) - relevanceRank(b) ||
      time(b) - time(a) ||
      byTitle(a, b),
    newest: (a, b) => time(b) - time(a) || byTitle(a, b),
    oldest: (a, b) => {
      const av = time(a);
      const bv = time(b);
      if (av === Number.NEGATIVE_INFINITY) return 1;
      if (bv === Number.NEGATIVE_INFINITY) return -1;
      return av - bv || byTitle(a, b);
    },
    'pay-high': (a, b) => {
      const av = a.pay_max;
      const bv = b.pay_max;
      if (av == null && bv == null) return byTitle(a, b);
      if (av == null) return 1;
      if (bv == null) return -1;
      return bv - av || byTitle(a, b);
    },
    'pay-low': (a, b) => {
      const av = a.pay_min;
      const bv = b.pay_min;
      if (av == null && bv == null) return byTitle(a, b);
      if (av == null) return 1;
      if (bv == null) return -1;
      return av - bv || byTitle(a, b);
    },
    title: byTitle,
    company: (a, b) => a.company.localeCompare(b.company) || byTitle(a, b),
  };

  return filtered.sort(sorters[ui.sort.value] || sorters.newest);
}

/* --------------------------------------------------------- one-click apply */

const APPLY_STATUS_TEXT = {
  queued: 'Starting the local browser…',
  filling: 'Opening the job page and filling the form…',
  awaiting_review: 'Form filled. Review it in the browser and submit it yourself.',
  needs_input: 'Form filled, but some required or sensitive questions still need you.',
  manual_review_required: 'The page needs manual attention (sign-in, CAPTCHA, or a multi-step flow).',
  failed: 'The form could not be filled.',
  browser_closed: 'The review browser was closed. Nothing was submitted by this app.',
};

function syncModalOpen() {
  const open = !ui.applyModal.hidden || !ui.profileModal.hidden;
  document.body.classList.toggle('modal-open', open);
}

function openApplyModal() {
  ui.applyModal.hidden = false;
  syncModalOpen();
  clearApplyReport();
}

function closeApplyModal() {
  ui.applyModal.hidden = true;
  syncModalOpen();
  if (applyTimer) {
    clearTimeout(applyTimer);
    applyTimer = null;
  }
}

function clearApplyReport() {
  ui.applyStatus.textContent = 'Starting…';
  ui.applyStatus.dataset.tone = '';
  ui.applySubtitle.textContent = '';
  ui.applyMissing.replaceChildren();
  ui.applyFilled.replaceChildren();
  ui.applySensitive.replaceChildren();
  ui.applySkipped.replaceChildren();
  ui.applyScreenshot.hidden = true;
  ui.applyCloseBrowser.hidden = true;
  ui.applyNote.textContent = 'The browser stays open. Review the filled form and submit it yourself.';
}

function addReportList(container, title, items, tone = '') {
  if (!items || !items.length) return;
  const block = el('div', `report-block ${tone}`.trim());
  block.appendChild(el('div', 'report-block__title', title));
  const list = el('ul', 'report-list');
  for (const item of items) {
    const text = typeof item === 'string' ? item : (item.field || item.key || item.reason || '');
    const reason = typeof item === 'string' ? '' : (item.reason || '');
    const li = el('li', '', text);
    if (reason && reason !== text) {
      li.appendChild(el('span', 'report-list__reason', ` — ${reason}`));
    }
    list.appendChild(li);
  }
  block.appendChild(list);
  container.appendChild(block);
}

function renderApplyReport(payload) {
  const status = payload.status || 'queued';
  ui.applyStatus.textContent = APPLY_STATUS_TEXT[status] || status;
  ui.applyStatus.dataset.tone = status;
  const role = [payload.job_title, payload.company].filter(Boolean).join(' · ');
  ui.applySubtitle.textContent = role || payload.job_url || '';

  ui.applyMissing.replaceChildren();
  ui.applyFilled.replaceChildren();
  ui.applySensitive.replaceChildren();
  ui.applySkipped.replaceChildren();

  if (payload.error) {
    addReportList(ui.applyMissing, 'Error', [payload.error], 'danger');
  }
  addReportList(ui.applyMissing, 'Still needed', payload.missing_required || [], 'warn');
  addReportList(
    ui.applySensitive,
    'Sensitive questions left for you',
    (payload.sensitive_pending || []).map((item) => item.field || item.key || ''),
    'warn',
  );
  addReportList(ui.applyFilled, 'Filled from your profile', (payload.filled_fields || []).map((item) => item.field || item), 'ok');
  addReportList(ui.applySkipped, 'Skipped', payload.skipped_fields || []);

  if (payload.screenshot_url) {
    ui.applyScreenshot.href = payload.screenshot_url;
    ui.applyScreenshot.hidden = false;
  }
  const browserOpen = ['awaiting_review', 'needs_input', 'manual_review_required'].includes(status);
  ui.applyCloseBrowser.hidden = !browserOpen;
  if (browserOpen) {
    ui.applyNote.textContent =
      'The visible browser is open. Review the filled form, finish any highlighted question, and click Submit yourself. This app never submits.';
  } else if (status === 'filling' || status === 'queued') {
    ui.applyNote.textContent = 'A visible browser window will open on this machine.';
  }
}

async function pollApplication(id) {
  applyAttemptId = id;
  if (applyTimer) {
    clearTimeout(applyTimer);
    applyTimer = null;
  }
  try {
    const response = await fetch(`/api/applications/${id}`, { headers: { Accept: 'application/json' } });
    if (!response.ok) {
      throw new Error(`Could not read the application (HTTP ${response.status})`);
    }
    const payload = await response.json();
    renderApplyReport(payload);
    if (['queued', 'filling'].includes(payload.status)) {
      applyTimer = setTimeout(() => void pollApplication(id), 1000);
    }
  } catch (error) {
    ui.applyStatus.textContent = error instanceof Error ? error.message : String(error);
    ui.applyStatus.dataset.tone = 'failed';
    applyTimer = setTimeout(() => void pollApplication(id), 2000);
  }
}

async function startApply(job) {
  const href = makeLink(job);
  openApplyModal();
  if (!href) {
    ui.applyStatus.textContent = 'This job has no usable posting URL.';
    ui.applyStatus.dataset.tone = 'failed';
    return;
  }

  ui.applySubtitle.textContent = [job.title, job.company].filter(Boolean).join(' · ');
  try {
    const response = await fetch('/api/applications', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({
        job_url: href,
        job_title: job.title || '',
        company: job.company || '',
        source: job.source || '',
      }),
    });
    const payload = await response.json().catch(() => null);
    if (!response.ok) {
      if (response.status === 409 && payload && payload.missing) {
        ui.applyStatus.textContent = 'Complete your profile before one-click apply.';
        ui.applyStatus.dataset.tone = 'needs_input';
        ui.applyMissing.replaceChildren();
        const block = el('div', 'report-block warn');
        block.appendChild(el('div', 'report-block__title', 'Missing from your profile'));
        const list = el('ul', 'report-list');
        for (const item of payload.missing) list.appendChild(el('li', '', item));
        block.appendChild(list);
        const link = el('a', 'link', 'Open My profile →');
        link.href = '/profile';
        block.appendChild(link);
        ui.applyMissing.appendChild(block);
        return;
      }
      if (response.status === 409 && payload && payload.attempt_id) {
        ui.applyStatus.textContent = 'An application for this role is already open.';
        void pollApplication(payload.attempt_id);
        return;
      }
      throw new Error((payload && (payload.error || payload.detail)) || `Could not start (HTTP ${response.status})`);
    }
    if (payload && payload.id) {
      renderApplyReport(payload);
      void pollApplication(payload.id);
    }
  } catch (error) {
    ui.applyStatus.textContent = error instanceof Error ? error.message : String(error);
    ui.applyStatus.dataset.tone = 'failed';
  }
}

async function closeReviewBrowser() {
  if (!applyAttemptId) return;
  ui.applyCloseBrowser.disabled = true;
  try {
    await fetch(`/api/applications/${applyAttemptId}/close`, { method: 'POST' });
    ui.applyNote.textContent = 'Close requested. The browser will exit shortly.';
  } catch {
    ui.applyNote.textContent = 'Could not request the browser to close. Close the window yourself.';
  } finally {
    ui.applyCloseBrowser.disabled = false;
  }
}

/* ----------------------------------------------------------------- render */

function buildRow(job) {
  const row = el('tr');
  row.dataset.bucket = job.age_bucket || 'unknown';

  // Role ---------------------------------------------------------------
  const role = el('td', 'role');
  const href = makeLink(job);
  if (href) {
    const title = el('a', 'job-title', job.title);
    title.href = href;
    title.target = '_blank';
    title.rel = 'noopener noreferrer';
    title.title = `Open ${job.title} at ${job.company}`;
    role.appendChild(title);
  } else {
    role.appendChild(el('div', 'job-title', job.title));
  }
  role.appendChild(el('div', 'job-company', job.company));

  const meta = el('div', 'job-meta');
  const bits = [];
  if (job.location) bits.push(el('span', 'job-meta__location', job.location));
  bits.push(el('span', 'chip', categoryOf(job)));
  if (job.employment_type) bits.push(el('span', 'chip', job.employment_type));
  if (job.extended_lookback) {
    const extended = el('span', 'chip chip--extended', 'Extended lookback');
    extended.title = 'Older than 72h but inside NVIDIA’s configured 14-day window';
    bits.push(extended);
  }
  bits.forEach((bit, index) => {
    if (index > 0) meta.appendChild(el('span', 'job-meta__dot', '·'));
    meta.appendChild(bit);
  });
  role.appendChild(meta);
  row.appendChild(role);

  // Pay ----------------------------------------------------------------
  const payCell = el('td');
  const payText = formatPay(job.pay_raw);
  if (payText) {
    const badge = el('span', 'pay', payText);
    badge.title = job.pay_raw;
    payCell.appendChild(badge);
  } else {
    payCell.appendChild(el('span', 'pay--missing', 'Pay not listed'));
  }
  row.appendChild(payCell);

  // Remote -------------------------------------------------------------
  const remoteCell = el('td');
  const remoteBadge = el('span', job.remote ? 'badge badge--yes' : 'badge badge--no', job.remote ? 'Yes' : 'No');
  remoteBadge.title = job.remote_label ? `Status: ${job.remote_label}` : (job.remote ? 'Remote' : 'Not remote');
  remoteCell.appendChild(remoteBadge);
  row.appendChild(remoteCell);

  // Age ----------------------------------------------------------------
  const ageCell = el('td', 'age');
  ageCell.appendChild(el('span', 'age__value', ageText(job.age_hours)));
  ageCell.appendChild(el('span', 'age__date', exactDate(job)));
  if (job.extended_lookback) ageCell.appendChild(el('span', 'age__flag', 'extended'));
  row.appendChild(ageCell);

  // Source -------------------------------------------------------------
  const sourceCell = el('td', 'source-cell');
  const platform = el('span', 'source-chip', sourceName(job.platform));
  platform.title = job.source || '';
  sourceCell.appendChild(platform);
  const target = (job.source || '').split(':')[1];
  if (target && target !== job.platform) {
    sourceCell.appendChild(el('span', 'source-target', target));
  }
  row.appendChild(sourceCell);

  // Actions -------------------------------------------------------------
  const linkCell = el('td');
  const actions = el('div', 'apply-actions');
  const applyButton = el('button', 'btn btn--small btn--apply', 'Apply');
  applyButton.type = 'button';
  applyButton.title = `Fill ${job.title} from your profile and stop before submit`;
  applyButton.addEventListener('click', () => void startApply(job));
  actions.appendChild(applyButton);

  if (href) {
    const link = el('a', 'apply', 'View ↗');
    link.href = href;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.title = `Open ${job.title} at ${job.company}`;
    actions.appendChild(link);
  } else {
    actions.appendChild(el('span', 'pay--missing', 'No link'));
  }
  linkCell.appendChild(actions);
  row.appendChild(linkCell);

  return row;
}

function renderJobs() {
  const jobs = filteredJobs();
  const total = jobs.length;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  state.page = Math.min(Math.max(state.page, 1), pages);
  const start = (state.page - 1) * PAGE_SIZE;
  const pageJobs = jobs.slice(start, start + PAGE_SIZE);

  ui.tbody.replaceChildren(...pageJobs.map(buildRow));

  const hasRows = total > 0;
  if (ui.tableWrap) ui.tableWrap.hidden = !hasRows;
  ui.empty.hidden = hasRows;

  if (!hasRows) {
    if (state.jobs.length === 0) {
      ui.emptyCopy.innerHTML =
        'No job exports found yet. Run the scraper, then press Refresh. ' +
        'The board reads every <code>*.csv</code> under <code>data\\exports</code>.';
    } else {
      ui.emptyCopy.textContent =
        'No jobs match the current search or filters. Try clearing them.';
    }
  }

  const hiddenArchived = state.jobs.filter(
    (job) => job.age_bucket === 'archived' || job.age_bucket === 'unknown',
  ).length;
  const range = hasRows ? `${start + 1}–${Math.min(start + PAGE_SIZE, total)}` : '0';
  const archivedNote =
    ui.freshOnly.checked && hiddenArchived > 0 && ui.ageFilter.value !== 'archived'
      ? ` · ${hiddenArchived.toLocaleString()} archived hidden`
      : '';
  ui.resultSummary.textContent = `Showing ${range} of ${total.toLocaleString()} matching${
    total !== state.jobs.length ? ` (${state.jobs.length.toLocaleString()} total)` : ''
  }${archivedNote}`;

  ui.pager.hidden = pages <= 1;
  ui.pageLabel.textContent = `Page ${state.page} of ${pages}`;
  ui.prev.disabled = state.page <= 1;
  ui.next.disabled = state.page >= pages;
}

function renderKpis() {
  const counts = state.meta?.counts ?? {
    jobs: 0,
    fresh: 0,
    extended: 0,
    archived: 0,
  };
  ui.kpiTotal.textContent = counts.jobs.toLocaleString();
  ui.kpiFresh.textContent = counts.fresh.toLocaleString();
  ui.kpiExtended.textContent = counts.extended.toLocaleString();
  ui.kpiArchived.textContent = counts.archived.toLocaleString();

  const health = state.meta?.source_health ?? [];
  const healthy = health.filter(
    (row) => (row.status === 'healthy' || row.status === 'degraded') && row.saved > 0,
  ).length;
  ui.kpiSources.textContent = health.length ? `${healthy}/${health.length}` : '—';
  ui.kpiSourcesHint.textContent = health.length
    ? 'saved at least one posting'
    : 'no audit report yet';

  const last = state.meta?.last_scrape;
  ui.kpiLast.textContent = last ? relativeTime(last) : '—';
  const lastDate = parseDate(last);
  ui.kpiLastHint.textContent = lastDate
    ? dateTimeFormatter.format(lastDate)
    : 'no scrape recorded';
  ui.kpiLast.title = last || '';
}

function renderHealth() {
  const rows = state.meta?.source_health ?? [];
  ui.healthBody.replaceChildren();
  for (const row of rows) {
    const tr = el('tr');
    if (row.source === 'workday') tr.className = 'health__row--primary';

    const source = el('td');
    source.appendChild(el('span', 'source-chip', sourceName(row.source)));
    if (row.source === 'workday') source.appendChild(el('span', 'health__priority', 'priority'));
    tr.appendChild(source);

    const status = statusInfo(row.status);
    const statusCell = el('td');
    statusCell.appendChild(el('span', `status ${status.className}`, status.label));
    tr.appendChild(statusCell);

    const number = (value) =>
      value === null || value === undefined ? '—' : Number(value).toLocaleString();
    for (const value of [row.discovered, row.parsed, row.saved, row.errors]) {
      tr.appendChild(el('td', 'num', number(value)));
    }

    const notes = el('td', 'health__notes', row.note || '');
    if (row.source === 'workday' && row.tenants && typeof row.tenants === 'object') {
      const summaries = Object.entries(row.tenants)
        .map(([tenant, stats]) => {
          const raw = stats?.raw_rows ?? stats?.discovered ?? 0;
          const total = stats?.total_reported ?? 0;
          const name = stats?.tenant || tenant;
          return `${name} ${Number(raw).toLocaleString()}/${Number(total).toLocaleString()}`;
        })
        .filter(Boolean);
      if (summaries.length) {
        const line = el('span', 'health__tenants', summaries.join(' · '));
        line.title =
          'Workday rows retrieved / total reported by the tenant, after US + Remote facets.';
        notes.appendChild(line);
      }
    }
    if (Array.isArray(row.error_summary) && row.error_summary.length) {
      const detail = row.error_summary
        .map((error) => (typeof error === 'string' ? error : error.error || error.message || ''))
        .filter(Boolean)
        .slice(0, 3)
        .join('\n');
      notes.title = detail;
      if (detail) notes.appendChild(el('span', 'health__error-dot', ' ●'));
    }
    if (Number(row.skipped) > 0) {
      const skipped = el(
        'span',
        'health__tenants',
        `${Number(row.skipped).toLocaleString()} board(s) skipped after repeated 429s`,
      );
      skipped.title =
        'The platform kept returning HTTP 429, so the remaining boards were left unscanned this run. They are listed in the JSON audit report.';
      notes.appendChild(skipped);
    }
    tr.appendChild(notes);
    ui.healthBody.appendChild(tr);
  }
}

function renderReport() {
  const report = state.meta?.report;
  if (!report) {
    ui.reportPanel.hidden = true;
    return;
  }
  ui.reportPanel.hidden = false;
  ui.reportName.textContent = report.name || '';
  ui.reportName.title = report.path || '';

  const defaultAge = report.window?.default_max_age_hours ?? report.age_policy?.default_max_age_hours ?? 72;
  const overrides = report.window?.per_employer_overrides ?? report.age_policy?.per_employer_overrides ?? {};
  const overrideText = Object.entries(overrides)
    .map(([name, hours]) => `${sourceName(name)} ${hours}h`)
    .join(' · ');
  ui.reportWindow.textContent = `Run ${relativeTime(report.ran_at_utc)} · standard window ${defaultAge}h${
    overrideText ? ` · ${overrideText}` : ''
  }`;

  const stages = report.exclusion_funnel?.length
    ? report.exclusion_funnel
    : [
        { stage: 'Discovered', count: report.funnel?.fetched_total ?? 0 },
        { stage: 'Saved', count: report.funnel?.kept_unique_remote_in_window ?? 0 },
      ];
  const max = Math.max(1, ...stages.map((stage) => Number(stage.count) || 0));
  ui.funnel.replaceChildren();
  for (const stage of stages) {
    const count = Number(stage.count) || 0;
    const row = el('div', 'funnel__row');
    row.appendChild(el('span', 'funnel__label', stage.stage));
    const track = el('div', 'funnel__track');
    const bar = el('div', 'funnel__bar');
    bar.style.width = `${Math.max(2, (count / max) * 100)}%`;
    if (stage.stage === 'Saved') bar.classList.add('funnel__bar--saved');
    track.appendChild(bar);
    row.appendChild(track);
    row.appendChild(el('span', 'funnel__count', count.toLocaleString()));
    ui.funnel.appendChild(row);
  }

  const errors = report.errors ?? [];
  const limitations = report.limitations ?? [];
  const notes = [];
  if (errors.length) {
    notes.push(el('h3', null, 'Errors'));
    const list = el('ul');
    for (const error of errors.slice(0, 10)) list.appendChild(el('li', null, String(error)));
    notes.push(list);
  }
  if (limitations.length) {
    notes.push(el('h3', null, 'Limitations'));
    const list = el('ul');
    for (const limitation of limitations) list.appendChild(el('li', null, String(limitation)));
    notes.push(list);
  }
  ui.reportNotes.replaceChildren(...notes);
  ui.reportDetails.hidden = notes.length === 0;
}

function renderHiddenSummary() {
  const hidden = state.meta?.hidden ?? {};
  const parts = [];
  if (hidden.non_us) parts.push(`${hidden.non_us.toLocaleString()} non-US`);
  if (hidden.management_title) {
    parts.push(`${hidden.management_title.toLocaleString()} management/over-seniority`);
  }
  if (hidden.not_remote) parts.push(`${hidden.not_remote.toLocaleString()} non-remote`);
  if (hidden.duplicate) parts.push(`${hidden.duplicate.toLocaleString()} duplicates`);
  if (hidden.invalid_row) parts.push(`${hidden.invalid_row.toLocaleString()} incomplete`);
  ui.hiddenSummary.textContent = parts.length
    ? `filtered out: ${parts.join(' · ')}`
    : 'nothing filtered out';
}

function renderAll() {
  renderKpis();
  renderHealth();
  renderReport();
  renderHiddenSummary();
  renderJobs();
}

/* -------------------------------------------------------------------- load */

async function load({ silent = false } = {}) {
  if (state.loading) return;
  state.loading = true;
  if (!silent) ui.refresh.classList.add('is-loading');
  if (!silent && !state.meta) ui.loading.hidden = false;

  try {
    const response = await fetch(`/api/jobs?t=${Date.now()}`, {
      headers: { Accept: 'application/json' },
      cache: 'no-store',
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);

    const payload = await response.json();
    if (!payload || !Array.isArray(payload.jobs)) {
      throw new Error('Unexpected response from the job board server');
    }

    state.jobs = payload.jobs;
    state.meta = payload;

    populateFilters();

    const count = state.jobs.length.toLocaleString();
    ui.updated.textContent = `Updated ${timeFormatter.format(new Date())} · ${count} jobs`;
    document.title = `${count} jobs · Job Board`;

    if (payload.warnings?.length) {
      console.warn('Some export files could not be read:', payload.warnings);
    }

    ui.error.hidden = true;
    renderAll();
  } catch (cause) {
    console.error(cause);
    ui.error.hidden = false;
    ui.error.innerHTML =
      '<strong>Could not load job data.</strong> ' +
      'Make sure the job board server is still running, then press Refresh.';
    ui.updated.textContent = 'Update failed';
  } finally {
    state.loading = false;
    ui.loading.hidden = true;
    ui.refresh.classList.remove('is-loading');
  }
}

/* --------------------------------------------------------------- profile */

async function openProfileModal() {
  ui.profileModal.hidden = false;
  syncModalOpen();
  if (profileController) return;

  ui.profileModalStatus.textContent = 'Loading…';
  ui.profileModalStatus.dataset.tone = '';
  ui.profileModalBody.replaceChildren();
  const loading = el('p', 'muted', 'Loading your profile…');
  ui.profileModalBody.appendChild(loading);

  try {
    const response = await fetch('/profile', { headers: { Accept: 'text/html' } });
    if (!response.ok) {
      throw new Error(`Could not load the profile editor (HTTP ${response.status})`);
    }
    const parsed = new DOMParser().parseFromString(await response.text(), 'text/html');
    const source = parsed.querySelector('main');
    if (!source || !source.querySelector('#profile-form')) {
      throw new Error('The profile editor could not be found.');
    }
    loading.replaceWith(
      ...Array.from(source.childNodes, (node) => document.importNode(node, true))
    );
    profileController = window.LJAProfileForm.mount(ui.profileModalBody, {
      statusNode: ui.profileModalStatus,
    });
  } catch (error) {
    ui.profileModalBody.replaceChildren(
      el('p', 'report-block danger', error instanceof Error ? error.message : String(error))
    );
    ui.profileModalStatus.textContent = 'Could not load';
    ui.profileModalStatus.dataset.tone = 'danger';
  }
}

function closeProfileModal() {
  ui.profileModal.hidden = true;
  syncModalOpen();
}

/* ------------------------------------------------------------------ events */

ui.refresh.addEventListener('click', () => load());

ui.applyClose.addEventListener('click', closeApplyModal);
ui.applyCloseBrowser.addEventListener('click', () => void closeReviewBrowser());
ui.applyModal.addEventListener('click', (event) => {
  if (event.target === ui.applyModal) closeApplyModal();
});
ui.profileOpen.addEventListener('click', () => void openProfileModal());
ui.profileModalClose.addEventListener('click', closeProfileModal);
ui.profileModal.addEventListener('click', (event) => {
  if (event.target === ui.profileModal) closeProfileModal();
});
document.addEventListener('keydown', (event) => {
  if (event.key !== 'Escape') return;
  if (!ui.profileModal.hidden) closeProfileModal();
  else if (!ui.applyModal.hidden) closeApplyModal();
});

function resetAndRender() {
  state.page = 1;
  renderJobs();
}

ui.search.addEventListener('input', resetAndRender);
ui.freshOnly.addEventListener('change', resetAndRender);
ui.extendedOnly.addEventListener('change', resetAndRender);
ui.payOnly.addEventListener('change', resetAndRender);
ui.sourceFilter.addEventListener('change', resetAndRender);
ui.companyFilter.addEventListener('change', resetAndRender);
ui.categoryFilter.addEventListener('change', resetAndRender);
ui.ageFilter.addEventListener('change', resetAndRender);
ui.sort.addEventListener('change', resetAndRender);

ui.prev.addEventListener('click', () => {
  state.page = Math.max(1, state.page - 1);
  renderJobs();
});

ui.next.addEventListener('click', () => {
  state.page += 1;
  renderJobs();
});

function syncAutoReload() {
  if (timer) {
    clearInterval(timer);
    timer = null;
  }
  if (ui.autoReload.checked) {
    timer = window.setInterval(() => load({ silent: true }), REFRESH_MS);
  }
}

ui.autoReload.addEventListener('change', syncAutoReload);

// Refresh immediately when the tab becomes visible again.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible') load({ silent: true });
});

syncAutoReload();
load();
