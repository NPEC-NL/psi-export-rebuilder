from __future__ import annotations

import json
from pathlib import Path

HTML_TEMPLATE = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>psi-export-rebuilder metadata helper</title>
<style>
body { font-family: Arial, sans-serif; margin: 1.5rem; line-height: 1.4; }
section { border: 1px solid #ddd; border-radius: 8px; padding: 1rem; margin: 1rem 0; }
h1,h2,h3 { margin-top: 0; }
.field { margin: 0.75rem 0; }
label { display:block; font-weight: 600; margin-bottom: 0.25rem; }
input, textarea { width: 100%; box-sizing: border-box; padding: 0.5rem; }
textarea { min-height: 4.5rem; }
.small { color: #555; font-size: 0.92rem; }
.actions { position: sticky; top: 0; background: #fff; padding: 0.75rem 0; border-bottom: 1px solid #eee; }
button { padding: 0.6rem 0.9rem; margin-right: 0.5rem; }
.person-card { border: 1px solid #ccc; border-radius: 6px; padding: 0.8rem; margin: 0.8rem 0; }
.notice { background: #f7f7f7; padding: 0.75rem; border-left: 4px solid #888; }
</style>
</head>
<body>
<div class="actions">
  <button id="saveBtn">Save back to dataset_metadata_template.json</button>
  <button id="downloadBtn">Download JSON</button>
  <button id="addPersonBtn">Add person</button>
  <span id="status" class="small"></span>
</div>

<h1>Metadata helper</h1>
<div class="notice">
  <p>This helper edits <code>dataset_metadata_template.json</code> in a more user-friendly way.</p>
  <p>It keeps the metadata helper fields (<code>label</code>, <code>definition</code>, <code>example</code>, <code>format</code>) and writes values back into the same JSON structure. Persons are edited as separate structured cards. Multi-valued role/affiliation fields are stored as JSON arrays, not parallel semicolon lists.</p>
</div>

<div id="app"></div>

<script>
const initialData = __JSON__;
const defaultFilename = 'dataset_metadata_template.json';
let fileHandle = null;

function clone(obj) { return JSON.parse(JSON.stringify(obj)); }
const model = clone(initialData);
const app = document.getElementById('app');
const statusEl = document.getElementById('status');

function setStatus(msg) { statusEl.textContent = msg || ''; }
function asMultiValue(value) {
  if (Array.isArray(value)) return value.map(v => String(v || '').trim()).filter(Boolean);
  if (value == null || String(value).trim() === '') return [];
  return String(value).split(';').map(v => v.trim()).filter(Boolean);
}
function cloneBlankPerson(template) {
  const out = clone(template || {});
  Object.keys(out).forEach(f => {
    if (!out[f] || typeof out[f] !== 'object') return;
    out[f].value = (f === 'personRole' || f === 'personAffiliation') ? [] : '';
  });
  return out;
}
function normalizeLegacyPersonsInModel() {
  if (!Array.isArray(model.persons) || model.persons.length === 0) return;
  if (model.persons.length !== 1) {
    model.persons.forEach(p => {
      if (!p || typeof p !== 'object') return;
      ['personRole', 'personAffiliation'].forEach(f => {
        if (p[f]) p[f].value = asMultiValue(p[f].value);
      });
    });
    return;
  }
  const tmpl = model.persons[0];
  const nameValue = tmpl && tmpl.personName ? tmpl.personName.value : '';
  if (typeof nameValue !== 'string' || !nameValue.includes(';')) {
    ['personRole', 'personAffiliation'].forEach(f => {
      if (tmpl[f]) tmpl[f].value = asMultiValue(tmpl[f].value);
    });
    return;
  }
  const names = nameValue.split(';').map(v => v.trim());
  const fields = Object.keys(tmpl);
  const parts = {};
  fields.forEach(f => {
    const value = tmpl[f] ? tmpl[f].value : '';
    if (Array.isArray(value)) parts[f] = value.map(v => String(v || '').trim());
    else parts[f] = String(value == null ? '' : value).split(';').map(v => v.trim());
    while (parts[f].length < names.length) parts[f].push('');
  });
  const people = [];
  names.forEach((name, idx) => {
    const person = cloneBlankPerson(tmpl);
    fields.forEach(f => {
      const value = parts[f][idx] || '';
      person[f].value = (f === 'personRole' || f === 'personAffiliation') ? asMultiValue(value) : value;
    });
    people.push(person);
  });
  model.persons = people;
}
function fieldNode(section, key) { return model[section][key]; }
function makeInput(value, multiline=false) {
  const el = multiline ? document.createElement('textarea') : document.createElement('input');
  if (!multiline) el.type = 'text';
  el.value = value == null ? '' : String(value);
  return el;
}
function renderField(container, section, key) {
  const node = fieldNode(section, key);
  const wrap = document.createElement('div'); wrap.className = 'field';
  const isMulti = Array.isArray(node.value) || String(node.cardinality || '').endsWith('+');
  if (isMulti) node.value = asMultiValue(node.value);
  const label = document.createElement('label');
  label.textContent = `${node.label || key}${node.cardinality ? ` (cardinality ${node.cardinality})` : ''}`;
  wrap.appendChild(label);
  const input = makeInput(isMulti ? node.value.join('\n') : node.value, isMulti || String(node.value || '').length > 90);
  input.addEventListener('input', () => {
    node.value = isMulti ? input.value.split(/\r?\n/).map(v => v.trim()).filter(Boolean) : input.value;
  });
  wrap.appendChild(input);
  const meta = document.createElement('div'); meta.className = 'small';
  meta.innerHTML = `<div><strong>Definition:</strong> ${node.definition || ''}</div><div><strong>Example:</strong> ${node.example || ''}</div><div><strong>Format:</strong> ${node.format || ''}</div>${isMulti ? '<div><strong>Entry:</strong> one value per line.</div>' : ''}`;
  wrap.appendChild(meta);
  container.appendChild(wrap);
}
function renderSection(title, section, keys) {
  const sec = document.createElement('section');
  sec.innerHTML = `<h2>${title}</h2>`;
  keys.forEach(k => renderField(sec, section, k));
  app.appendChild(sec);
}
function renderPersons() {
  normalizeLegacyPersonsInModel();
  const sec = document.createElement('section');
  sec.innerHTML = '<h2>Persons</h2><p class="small">MIAPPE contacts are stored structurally: one card per person. Role and affiliation have cardinality 1+ and are entered one value per line. Optional fields stay attached to the same person, so a missing ID does not shift later contacts.</p>';
  const holder = document.createElement('div');
  const seedTemplate = (model.persons && model.persons[0]) ? clone(model.persons[0]) : {};

  function renderCards() {
    holder.innerHTML = '';
    if (!Array.isArray(model.persons) || model.persons.length === 0) {
      model.persons = [cloneBlankPerson(seedTemplate)];
    }
    model.persons.forEach((person, idx) => {
      const card = document.createElement('div'); card.className = 'person-card';
      card.innerHTML = `<h3>Person ${idx + 1}</h3>`;
      Object.keys(person).forEach(f => {
        const spec = person[f];
        if (!spec || typeof spec !== 'object') return;
        const wrap = document.createElement('div'); wrap.className = 'field';
        const label = document.createElement('label');
        label.textContent = `${spec.label || f}${spec.cardinality ? ` (cardinality ${spec.cardinality})` : ''}`;
        wrap.appendChild(label);
        const isMulti = (f === 'personRole' || f === 'personAffiliation');
        const input = makeInput(isMulti ? asMultiValue(spec.value).join('\n') : (spec.value || ''), isMulti);
        input.addEventListener('input', () => {
          spec.value = isMulti
            ? input.value.split(/\r?\n/).map(v => v.trim()).filter(Boolean)
            : input.value;
        });
        wrap.appendChild(input);
        const meta = document.createElement('div'); meta.className = 'small';
        meta.innerHTML = `<div><strong>Definition:</strong> ${spec.definition || ''}</div><div><strong>Example:</strong> ${spec.example || ''}</div><div><strong>Format:</strong> ${spec.format || ''}</div>${isMulti ? '<div><strong>Entry:</strong> one value per line.</div>' : ''}`;
        wrap.appendChild(meta);
        card.appendChild(wrap);
      });
      const removeBtn = document.createElement('button');
      removeBtn.textContent = 'Remove person';
      removeBtn.addEventListener('click', () => {
        model.persons.splice(idx, 1);
        if (!model.persons.length) model.persons.push(cloneBlankPerson(seedTemplate));
        renderCards();
      });
      card.appendChild(removeBtn);
      holder.appendChild(card);
    });
  }

  document.getElementById('addPersonBtn').addEventListener('click', () => {
    model.persons.push(cloneBlankPerson(seedTemplate));
    renderCards();
  });
  renderCards();
  sec.appendChild(holder);
  app.appendChild(sec);
}
async function saveJson(saveAs=false) {
  const text = JSON.stringify(model, null, 2);
  if (window.showSaveFilePicker) {
    try {
      if (!fileHandle || saveAs) {
        fileHandle = await window.showSaveFilePicker({
          suggestedName: defaultFilename,
          types: [{ description: 'JSON', accept: {'application/json': ['.json']} }]
        });
      }
      const writable = await fileHandle.createWritable();
      await writable.write(text);
      await writable.close();
      setStatus('Saved JSON successfully.');
      return;
    } catch (e) {
      setStatus('Save was cancelled or failed; using download fallback.');
    }
  }
  const blob = new Blob([text], {type: 'application/json'});
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = defaultFilename;
  a.click();
  setStatus('Downloaded updated JSON. Replace the original template file if needed.');
}

renderSection('Bundle', 'bundle', Object.keys(model.bundle || {}));
renderSection('Investigation', 'investigation', Object.keys(model.investigation || {}));
renderSection('Study', 'study', Object.keys(model.study || {}));
renderPersons();
document.getElementById('saveBtn').addEventListener('click', () => saveJson(false));
document.getElementById('downloadBtn').addEventListener('click', () => saveJson(true));
</script>
</body>
</html>
'''


def write_metadata_helper_page(*, dataset_template_json: Path, out_html: Path | None = None) -> Path:
    dataset_template_json = Path(dataset_template_json)
    out_html = Path(out_html) if out_html is not None else dataset_template_json.with_name('dataset_metadata_template_helper.html')
    payload = json.loads(dataset_template_json.read_text(encoding='utf-8'))
    html = HTML_TEMPLATE.replace('__JSON__', json.dumps(payload, ensure_ascii=False))
    out_html.write_text(html, encoding='utf-8')
    return out_html
