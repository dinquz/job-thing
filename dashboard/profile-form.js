/* Shared profile form behaviour.
 *
 * The standalone /profile page and the editable profile dialog on the job
 * board both load this file. mount(root, options) binds the form contained in
 * `root`, loads it from /api/profile, and returns a small controller.
 */
(function () {
  'use strict';

  const TEXT_FIELDS = [
    'first_name', 'last_name', 'full_name', 'email', 'phone',
    'address_line1', 'address_line2', 'city', 'state', 'postal_code', 'country',
    'linkedin_url', 'github_url', 'portfolio_url',
    'current_title', 'current_company', 'highest_degree', 'field_of_study',
    'university', 'skills', 'professional_summary', 'cover_letter',
    'desired_salary', 'work_preference', 'available_start_date',
  ];

  function mount(root, options = {}) {
    const scope = root || document;
    const one = (selector) => scope.querySelector(selector);
    const all = (selector) => Array.from(scope.querySelectorAll(selector));
    const byId = (id) => one(`#${id}`);
    const state = { data: null };

    const nodes = {
      status: options.statusNode || byId('save-status'),
      error: byId('error'),
      missing: byId('missing'),
      seeded: byId('seeded'),
      form: byId('profile-form'),
      save: byId('save'),
      upload: byId('upload-resume'),
      resumeFile: byId('resume-file'),
      resumeSelect: byId('resume-select'),
      resumeStatus: byId('resume-status'),
      screeningList: byId('screening-list'),
    };

    function setStatus(text, tone = 'muted') {
      if (!nodes.status) return;
      nodes.status.textContent = text || '';
      nodes.status.dataset.tone = tone;
    }

    function showError(message) {
      if (!nodes.error) return;
      nodes.error.textContent = message || '';
      nodes.error.hidden = !message;
    }

    function showMissing(items) {
      if (!nodes.missing) return;
      if (!items || !items.length) {
        nodes.missing.hidden = true;
        nodes.missing.textContent = '';
        return;
      }
      nodes.missing.hidden = false;
      nodes.missing.replaceChildren();
      const strong = document.createElement('strong');
      strong.textContent = 'Before one-click apply, add: ';
      nodes.missing.appendChild(strong);
      nodes.missing.appendChild(document.createTextNode(items.join(', ') + '.'));
    }

    function showSeeded(flag) {
      if (!nodes.seeded) return;
      nodes.seeded.hidden = !flag;
      nodes.seeded.textContent = flag
        ? 'These values were prefilled from your uploaded resume. Review them, then press Save profile.'
        : '';
    }

    async function api(url, request = {}) {
      const isForm = request.body instanceof FormData;
      const response = await fetch(url, {
        headers: { Accept: 'application/json', ...(isForm ? {} : { 'Content-Type': 'application/json' }) },
        ...request,
      });
      const text = await response.text();
      let body = null;
      try {
        body = text ? JSON.parse(text) : null;
      } catch {
        body = null;
      }
      if (!response.ok) {
        const detail = body && (body.error || body.detail);
        const message = typeof detail === 'string'
          ? detail
          : (detail && detail.message) || `Request failed (HTTP ${response.status})`;
        const error = new Error(message);
        error.body = body;
        throw error;
      }
      return body;
    }

    function setField(name, value) {
      const node = one(`[name="${name}"]`);
      if (!node) return;
      if (node.type === 'checkbox') {
        node.checked = Boolean(value);
      } else {
        node.value = value === null || value === undefined ? '' : String(value);
      }
    }

    function fillForm(payload) {
      const profile = payload.profile || {};
      TEXT_FIELDS.forEach((name) => setField(name, profile[name]));
      setField('willing_to_relocate', profile.willing_to_relocate);

      if (nodes.resumeSelect) {
        nodes.resumeSelect.replaceChildren();
        const none = document.createElement('option');
        none.value = '';
        none.textContent = 'No resume attached';
        nodes.resumeSelect.appendChild(none);
        for (const resume of payload.available_resumes || []) {
          const option = document.createElement('option');
          option.value = String(resume.id);
          option.textContent = `${resume.filename}${resume.uploaded_at ? ` · ${resume.uploaded_at.slice(0, 10)}` : ''}`;
          nodes.resumeSelect.appendChild(option);
        }
        nodes.resumeSelect.value = profile.resume_id ? String(profile.resume_id) : '';
      }

      if (nodes.resumeStatus) {
        nodes.resumeStatus.textContent = payload.resume
          ? `${payload.resume.filename}${payload.resume.exists ? '' : ' (file missing on disk)'}`
          : 'No resume uploaded yet.';
      }

      renderScreening(payload);
      showMissing(payload.missing_for_apply || []);
      showSeeded(Boolean(profile.seeded_from_resume));
    }

    function screeningRow(key, question, hint, answer) {
      const row = document.createElement('div');
      row.className = 'screening-row';
      row.dataset.screeningKey = key;

      const copy = document.createElement('div');
      copy.className = 'screening-row__copy';
      const title = document.createElement('div');
      title.className = 'screening-row__question';
      title.textContent = question;
      copy.appendChild(title);
      if (hint) {
        const note = document.createElement('div');
        note.className = 'screening-row__hint';
        note.textContent = hint;
        copy.appendChild(note);
      }

      const controls = document.createElement('div');
      controls.className = 'screening-row__controls';

      const input = document.createElement('input');
      input.type = 'text';
      input.className = 'screening-row__answer';
      input.value = answer.answer || '';
      input.placeholder = 'Your answer';
      input.dataset.screeningAnswer = key;

      const label = document.createElement('label');
      label.className = 'screening-row__approve';
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = Boolean(answer.approved);
      checkbox.dataset.screeningApproved = key;
      label.appendChild(checkbox);
      label.appendChild(document.createTextNode('Approved'));

      controls.appendChild(input);
      controls.appendChild(label);
      row.appendChild(copy);
      row.appendChild(controls);
      return row;
    }

    function renderScreening(payload) {
      if (!nodes.screeningList) return;
      nodes.screeningList.replaceChildren();
      const questions = payload.screening_questions || [];
      const answers = payload.screening_answers || {};
      const seen = new Set();

      for (const question of questions) {
        seen.add(question.key);
        nodes.screeningList.appendChild(
          screeningRow(question.key, question.question, question.hint, answers[question.key] || {})
        );
      }
      for (const [key, answer] of Object.entries(answers)) {
        if (seen.has(key)) continue;
        nodes.screeningList.appendChild(
          screeningRow(key, answer.question || key, answer.hint || '', answer)
        );
      }
    }

    function collectForm() {
      const data = {};
      for (const name of TEXT_FIELDS) {
        const node = one(`[name="${name}"]`);
        if (node) data[name] = node.value;
      }
      const years = one('[name="years_experience"]');
      data.years_experience = years && years.value ? Number(years.value) : null;
      const graduation = one('[name="graduation_year"]');
      data.graduation_year = graduation && graduation.value ? Number(graduation.value) : null;
      const relocate = one('[name="willing_to_relocate"]');
      data.willing_to_relocate = Boolean(relocate && relocate.checked);
      data.resume_id = nodes.resumeSelect && nodes.resumeSelect.value
        ? Number(nodes.resumeSelect.value)
        : null;

      const answers = {};
      for (const row of all('[data-screening-key]')) {
        const key = row.dataset.screeningKey;
        const input = row.querySelector('[data-screening-answer]');
        const approved = row.querySelector('[data-screening-approved]');
        const question = row.querySelector('.screening-row__question');
        answers[key] = {
          question: question ? question.textContent : key,
          answer: input ? input.value : '',
          approved: Boolean(approved && approved.checked),
        };
      }
      data.screening_answers = answers;
      return data;
    }

    async function load() {
      try {
        setStatus('Loading…');
        const payload = await api('/api/profile');
        state.data = payload;
        fillForm(payload);
        showError('');
        setStatus('');
        if (typeof options.onLoaded === 'function') options.onLoaded(payload);
      } catch (error) {
        showError(error.message);
        setStatus('Could not load', 'danger');
      }
    }

    async function save() {
      try {
        setStatus('Saving…');
        showError('');
        const payload = await api('/api/profile', {
          method: 'POST',
          body: JSON.stringify(collectForm()),
        });
        state.data = payload;
        fillForm(payload);
        setStatus('Saved', 'ok');
        if (typeof options.onSaved === 'function') options.onSaved(payload);
      } catch (error) {
        showError(error.message);
        setStatus('Save failed', 'danger');
      }
    }

    async function uploadResume() {
      const file = nodes.resumeFile && nodes.resumeFile.files && nodes.resumeFile.files[0];
      if (!file) {
        if (nodes.resumeStatus) nodes.resumeStatus.textContent = 'Choose a resume file first.';
        return;
      }
      const form = new FormData();
      form.append('file', file);
      try {
        setStatus('Uploading resume…');
        const payload = await api('/api/profile/resume', { method: 'POST', body: form });
        state.data = payload;
        fillForm(payload);
        nodes.resumeFile.value = '';
        setStatus('Resume uploaded', 'ok');
        if (typeof options.onSaved === 'function') options.onSaved(payload);
      } catch (error) {
        showError(error.message);
        setStatus('Upload failed', 'danger');
      }
    }

    if (nodes.form) {
      nodes.form.addEventListener('submit', (event) => {
        event.preventDefault();
        void save();
      });
    }
    if (nodes.save) nodes.save.addEventListener('click', () => void save());
    if (nodes.upload) nodes.upload.addEventListener('click', () => void uploadResume());
    if (nodes.resumeFile) {
      nodes.resumeFile.addEventListener('change', () => {
        const file = nodes.resumeFile.files && nodes.resumeFile.files[0];
        if (nodes.resumeStatus) {
          nodes.resumeStatus.textContent = file ? `Ready to upload: ${file.name}` : '';
        }
      });
    }

    void load();
    return { load, save, uploadResume };
  }

  window.LJAProfileForm = { mount };
})();
