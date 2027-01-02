/* Design & Find: the part tree, seed search and saved designs. */
async function openDesignerFor(s) {
  $$('nav button').find(b => b.dataset.page === 'designer').click();
  $('#dShip').value = s.ship; await loadTree();
  const r = await api(`/api/parts?ship=${encodeURIComponent(s.ship)}&seed=${encodeURIComponent(s.seed)}`);
  preselect(r.parts.map(p => p.id));
  S.edit = {slot: s.index, ship: s.ship, name: s.name || '(unnamed)'};
  showEdit(); fillTargets();
}

/* Seeds a second this machine really manages, kept from the last search so the estimates and
   "Make it searchable" stop guessing. The first guess is deliberately low. */
const searchRate = () => +localStorage.getItem('searchRate') || 2e7;

/* Pinning every part of an existing ship makes the search hopeless (one ship in billions), so
   this lets go of the pins that cost the most, cheapest first, until the wait is bearable. */
function loosen(minutes) {
  const rate = searchRate(), budget = minutes * 60 * rate;   // seeds we can afford to test
  const dropped = [];
  for (let guard = 0; guard < 50 && oddsOneIn() > budget; guard++) {
    let worst = null, worstCost = 1;
    for (const sel of $$('#dTree select')) {
      if (sel.value === '') continue;
      const w = sel.dataset.weights ? JSON.parse(sel.dataset.weights) : null;
      if (!w) continue;
      const cost = w.reduce((a, b) => a + b, 0) / (w[+sel.value] || 1);
      if (cost > worstCost) { worst = sel; worstCost = cost; }
    }
    if (!worst) break;
    dropped.push(worst.previousElementSibling?.textContent?.trim() || 'a group');
    worst.value = '';
    worst.dispatchEvent(new Event('change'));
  }
  return dropped;
}
function showEdit() {
  $('#dEdit').innerHTML = S.edit ? `<div class="card edit">Editing <b>slot ${S.edit.slot}</b> (${esc(S.edit.name)}): its parts are
    filled in below. Change what you like, then search for a seed.
    <div class="row" style="margin-top:8px"><button class="btn" id="dLoosen">Make it searchable</button>
      <span class="muted" title="Every part you pin makes the search slower">puts the fiddliest details back to "Any"</span>
      <span style="flex:1"></span><button class="btn" id="dEditStop">Stop editing</button></div></div>` : '';
  if (!S.edit) return;
  $('#dEditStop').onclick = () => { S.edit = null; showEdit(); fillTargets(); };
  $('#dLoosen').onclick = () => {
    const dropped = loosen(2);
    toast(dropped.length ? `Set back to "Any": ${dropped.join(', ')}.` : 'This design is already quick to search.');
  };
}
function preselect(ids) {
  const want = new Set(ids);
  for (let i = 0; i < $$('#dTree select').length; i++) {
    const sel = $$('#dTree select')[i], k = JSON.parse(sel.dataset.ids).findIndex(x => want.has(x));
    if (k >= 0) { sel.value = String(k); sel.dispatchEvent(new Event('change')); }
  }
  preview(); updateOdds();
}
/* One in how many seeds has the picked parts. Options are weighted the way the game weighs them,
   so a rare option counts as rare rather than as "one in however many". */
function oddsOneIn() {
  let n = 1;
  for (const s of $$('#dTree select')) {
    if (s.value === '') continue;
    const w = s.dataset.weights ? JSON.parse(s.dataset.weights) : null;
    if (!w) { n *= JSON.parse(s.dataset.ids).length; continue; }
    const total = w.reduce((a, b) => a + b, 0), mine = w[+s.value];
    n *= mine > 0 ? total / mine : 1e9;
  }
  return n;
}
const humanTime = secs => !isFinite(secs) ? 'a very long time'
  : secs < 90 ? `${Math.max(1, Math.round(secs))} s`
  : secs < 5400 ? `${Math.round(secs / 60)} min`
  : secs < 172800 ? `${(secs / 3600).toFixed(1)} h` : `${Math.round(secs / 86400)} days`;
/* The weights answer for parts and are blind to the colour, so they go up first and the real
   number replaces them: parts and colour come off one random stream, and some combinations all
   but rule a colour out. Black is one interceptor in four under any cockpit you care to pin,
   and one in twelve under a Stringer top flap -- every one of which has the Cylon cockpit. Ask
   for either of the others in black and the honest answer is past 1 in 100 million, which is
   why this stopped being arithmetic and started being a sample. */
let oddsTimer, oddsTag = 0;
function updateOdds() {
  const n = oddsOneIn(), secs = n / searchRate();
  $('#dOdds').textContent = n > 1 ? `About 1 in ${Math.round(n).toLocaleString()} seeds has these parts: `
    + `roughly ${humanTime(secs)} per result.${secs > 1800 ? ' Set some details back to "Any" to speed it up.' : ''}` : '';
  clearTimeout(oddsTimer);
  S.measured = null;                         // stale the moment the design changes
  const mine = ++oddsTag;
  oddsTimer = setTimeout(() => measureOdds(mine), 350);
}
/* Sampling uses the same workers the search does, so it waits its turn rather than fighting
   a search that is already running. */
async function measureOdds(tag) {
  const want = wanted(), colour = $('#dColour').value;
  if (S.job && !$('#dStop').disabled) return;
  if (!want.length && !lookSet() && !colour) return;
  let m;
  try {
    m = await post('/api/design/odds', {ship: $('#dShip').value, want, look: S.look, colour});
  } catch (e) { return; }                    // leave the weights estimate standing
  if (tag !== oddsTag) return;               // a later change already asked again
  // the odds, or the bound when the sample had none: either beats the weights for the ETA
  S.measured = m.hits ? m.tested / m.hits : m.tested;
  $('#dOdds').textContent = oddsText(m);
}
function oddsText(m) {
  const tested = Number(m.tested) || 0, bound = tested.toLocaleString();
  if (!tested) return '';
  if (m.hits) {
    const n = tested / m.hits;
    return `About 1 in ${Math.round(n).toLocaleString()} seeds is this (tried on ${bound}): `
      + `roughly ${humanTime(n / searchRate())} per result.`;
  }
  // None in the sample. Say what that bounds the odds at and leave the call to the reader --
  // these are rare, not impossible, and we have called rare impossible before.
  if (m.colouring && m.parts > 0)
    return `The parts are about 1 in ${Math.round(tested / m.parts).toLocaleString()} seeds, but none of `
      + `${bound} had them in the colour you asked for, so together they are rarer than 1 in ${bound}. `
      + 'Parts and colour both come from the seed, so some combinations all but rule a colour out: '
      + 'change the part that drives it, or set the colour back to Any.';
  return `None of ${bound} seeds tried is this, so it is rarer than 1 in ${bound}. Expect a long search.`;
}
$('#fBox').ontoggle = () => { if ($('#fBox').open) guard(loadFind); };
/* native Save / Open dialogs in the app window; download / file picker in a browser */
async function saveTextFile(name, text) {
  if (window.pywebview && pywebview.api && pywebview.api.save_text) {
    const where = await pywebview.api.save_text(name, text);
    if (where) toast('Saved to ' + where);
    return where;
  }
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([text], {type: 'application/json'})); a.download = name;
  document.body.append(a); a.click(); a.remove();
  return name;
}
async function openTextFile() {
  if (window.pywebview && pywebview.api && pywebview.api.open_text) return await pywebview.api.open_text();
  return new Promise(res => {
    const i = document.createElement('input'); i.type = 'file'; i.accept = '.json,application/json';
    i.onchange = async () => { const f = i.files[0]; res(f ? {name: f.name, text: await f.text()} : null); };
    i.click();
  });
}

function fillTargets() {
  const sel = $('#dTarget'); if (!sel) return;
  const ship = $('#dShip').value, empty = (S.empty || []).length;
  sel.innerHTML = `<option value="new" ${empty ? '' : 'disabled'}>A new ship (first empty slot${empty ? '' : ' -- none free'})</option>`
    + (S.ships || []).map(s => `<option value="${s.index}">Replace slot ${s.index}: ${esc(s.name || '(unnamed)')} (${esc(s.category)})${s.ship && s.ship !== ship ? ' -- changes its type' : ''}</option>`).join('');
  if (S.edit) sel.value = String(S.edit.slot);                  // editing a ship: put it back where it came from
  else if (!empty && S.ships && S.ships.length) sel.value = String(S.slot ?? S.ships[0].index);
}
async function installDesign() {
  const want = wanted(); if (!want.length) throw new Error('Pick some parts or load a design first.');
  if (!S.path) throw new Error('No save selected.');
  const target = $('#dTarget').value, ship = $('#dShip').value;
  const label = target === 'new' ? 'a new ship slot' : $('#dTarget').selectedOptions[0].textContent.replace(/^Replace /, '');
  const saved = (S.designs || []).find(x => x.id === $('#dSaved').value && x.ship === ship);
  const seeds = [...new Set([...$$('#dResults code')].map(c => c.textContent).concat(saved ? saved.seeds : []))];
  if (!confirm(`Put this ${ship} design (${want.length} parts) into ${label}?\n\nA backup of your save is made first. `
      + (seeds.length ? 'A known seed is used if it still matches.' : 'No known seed yet, so it searches for one first.'))) return;
  const name = saved ? saved.name : 'Custom design';
  const r = await post('/api/designs/install', {path: S.path, slot: target, seconds: searchSeconds(),
                                                design: {name, ship, want, found_seeds: seeds}});
  S.installJob = r.job; $('#dInstall').disabled = true; $('#dInstallStop').hidden = false;
  const phases = {checking: 'Checking known seeds...', searching: 'Searching for a matching seed...', writing: 'Writing to your save...'};
  while (true) {
    await new Promise(res => setTimeout(res, 700));
    const j = await api('/api/jobs/' + S.installJob);
    $('#dInstallStatus').textContent = j.status === 'running'
      ? `${phases[j.phase] || 'Working...'}${j.tested ? ` ${Number(j.tested).toLocaleString()} seeds tested` : ''}`
        + (j.phase === 'searching' ? (x => x ? ' -- ' + x : '')(etaText(j, {oneIn: oddsOneIn(), want: 1})) : '') : '';
    if (j.status === 'running') continue;
    $('#dInstall').disabled = false; $('#dInstallStop').hidden = true;
    if (j.status === 'error') throw new Error(j.error);
    if (j.status === 'cancelled') { toast('Stopped. Nothing was changed.'); return; }
    showBanner(`Saved: ${j.result.what} is now this ${ship} design (${j.result.seed}) in ${j.result.file}. Backup made. Load this save in the game to see it.`, false);
    $('#dInstallStatus').textContent = `Last put in: ${j.result.what} (${j.result.seed})`;
    await loadShips(); fillTargets();
    return;
  }
}

async function loadDesigns(sel) {
  S.designs = await api('/api/designs');
  $('#dSaved').innerHTML = S.designs.length
    ? S.designs.map(d => `<option value="${esc(d.id)}">${esc(d.name)} (${esc(d.ship)})${d.mine ? ' *' : ''}</option>`).join('')
    : '<option value="">No saved designs yet</option>';
  if (sel) $('#dSaved').value = sel;
  designNote();
}
function designNote() {
  const d = (S.designs || []).find(x => x.id === $('#dSaved').value);
  $('#dDelete').hidden = !(d && d.mine);
  $('#dDesignNote').textContent = d ? `${d.want.length} parts${d.seeds.length ? `, ${d.seeds.length} known seeds` : ''}` : '';
}
async function loadDesign() {
  const d = (S.designs || []).find(x => x.id === $('#dSaved').value);
  if (!d) throw new Error('No saved design selected.');
  $('#dShip').value = d.ship;
  await loadTree();
  preselect(d.want);
  const seeds = d.seeds || [];
  $('#dResults').innerHTML = (d.notes ? `<p class="muted" style="grid-column:1/-1;margin:0 0 6px">${esc(d.notes)}</p>` : '')
    + (seeds.length ? seeds.map(seed => shipCard(d.ship, seed, d.name, 'known seed')).join('')
       : '<p class="muted">No known seeds saved with this design -- press "Find seeds".</p>');
  wireApply($('#dResults'), d.ship);
  toast(`${d.name}: ${d.want.length} parts filled in${seeds.length ? `, ${seeds.length} known seeds listed below` : ''}.`);
}
function wireApply(box, ship) {
  box.querySelectorAll('[data-seed]').forEach(b => b.onclick = () => applySeed(b.dataset.seed, b.dataset.ship || ship));
  paintThumbs(box);
}

/* ---- looking at a seed --------------------------------------------------------------------
   The Designer could preview what you were building but not what you had found, and nothing at
   all unless you already owned the ship. Both are the same thing: draw the seed. */
function showSeed(ship, seed) {
  const box = $('#dPreview');
  box.classList.add('v3d');
  show3d('dPreview', modelUrl(ship, 'seed=' + encodeURIComponent(seed)));
  S.previewSeed = {ship, seed};
  $('#dSeedFrom').disabled = false;
  box.scrollIntoView({behavior: 'smooth', block: 'center'});
}

/* Fill the part tree from a seed, so a found ship becomes something you can change. */
async function designFromSeed(ship, seed) {
  $('#dShip').value = ship;
  await loadTree();
  const r = await api(`/api/parts?ship=${encodeURIComponent(ship)}&seed=${encodeURIComponent(seed)}`);
  preselect(r.parts.map(p => p.id));
  toast(`Filled in the ${r.parts.length} parts of ${seed}. Change what you like, then search for a seed.`);
}

function initSeedBox() {
  const look = () => guard(async () => {
    const seed = $('#dSeed').value.trim();
    if (!seed) throw new Error('Type a seed first.');
    showSeed($('#dShip').value, seed);
  });
  $('#dSeedShow').onclick = look;
  $('#dSeed').onkeydown = e => { if (e.key === 'Enter') look(); };
  $('#dSeedRandom').onclick = () => { $('#dSeed').value = randomSeed(); look(); };
  $('#dSeedFrom').onclick = () => guard(async () => {
    const s = S.previewSeed || {ship: $('#dShip').value, seed: $('#dSeed').value.trim()};
    if (!s.seed) throw new Error('Type a seed first.');
    await designFromSeed(s.ship, s.seed);
  });
}

async function initDesigner() {
  /* Each list settles on its own, so one that cannot be read (the game's files locked, say) leaves
     the rest working, the ship types included. */
  const apart = p => p.then(v => ({v}), e => ({e}));
  const note = r => { if (r.e && !r.e.gameData) toast(r.e.message, true); };
  const [models, types, look, designs] = await Promise.all([
    apart(api('/api/models')), apart(api('/api/design/types')), apart(api('/api/look/options')), apart(loadDesigns())]);
  [models, look, designs].forEach(note);
  S.models = models.v || [];
  S.lookOpts = look.v || {modes: [], no_seed_look: [], paint: [], undercoat: [], error: look.e};
  if (types.e) $('#dTree').innerHTML = `<p>${failNote(types.e)}</p>`;
  else {
    $('#dShip').innerHTML = types.v.map(t => `<option value="${t.ship}">${esc(t.label)}</option>`).join('');
    $('#dShip').value = 'sentinel';
  }
  /* Only interceptors can colour themselves, so only they get the option. */
  const paintRow = () => { $('#dPaintRow').hidden = $('#dShip').value !== 'sentinel'; };
  paintRow();
  $('#dShip').onchange = () => { paintRow(); guard(loadTree); }; $('#dReset').onclick = () => guard(loadTree);
  $('#dSaved').onchange = designNote;
  fillTargets();
  $('#dInstall').onclick = () => guard(installDesign).finally(() => { $('#dInstall').disabled = false; $('#dInstallStop').hidden = true; });
  $('#dInstallStop').onclick = () => guard(async () => { if (S.installJob) await post(`/api/jobs/${S.installJob}/cancel`, {}); });
  $('#dExport').onclick = () => guard(async () => {
    const d = (S.designs || []).find(x => x.id === $('#dSaved').value);
    let file;
    if (d && $('#dShip').value === d.ship && wanted().join() === [...d.want].filter(p => wanted().includes(p)).join()) {
      file = await api(`/api/designs/${encodeURIComponent(d.id)}/file`);
    } else {  // the current, unsaved selection
      const want = wanted(); if (!want.length) throw new Error('Pick some parts or load a design first.');
      const name = prompt('Name for this design file:', 'My design'); if (!name) return;
      const seeds = [...$$('#dResults code')].map(c => c.textContent).slice(0, 12);
      file = {filename: name.toLowerCase().replace(/[^a-z0-9]+/g, '_') + '.nmsdesign.json',
              text: JSON.stringify({name, ship: $('#dShip').value, want, avoid: [], found_seeds: seeds, made_with: 'NMS Shipwright'}, null, 1)};
    }
    await saveTextFile(file.filename, file.text);
  });
  $('#dImport').onclick = () => guard(async () => {
    const f = await openTextFile(); if (!f) return;
    const r = await post('/api/designs/import', {text: f.text});
    S.designs = r.designs; await loadDesigns(r.id); await loadDesign();
    toast(`Opened "${r.name}" and added it to your saved designs.`);
  });
  $('#dLoad').onclick = () => guard(loadDesign);
  $('#dSave').onclick = () => guard(async () => {
    const want = wanted(); if (!want.length) throw new Error('Pick some parts first.');
    const name = prompt('Name for this design:'); if (!name) return;
    const seeds = [...$$('#dResults code')].map(c => c.textContent).slice(0, 12);
    const r = await post('/api/designs', {name, ship: $('#dShip').value, want, seeds});
    S.designs = r.designs; await loadDesigns(r.id); toast(`Saved "${name}".`);
  });
  $('#dDelete').onclick = () => guard(async () => {
    const d = (S.designs || []).find(x => x.id === $('#dSaved').value);
    if (!d || !d.mine || !confirm(`Delete the saved design "${d.name}"?`)) return;
    const r = await api('/api/designs/' + encodeURIComponent(d.id), {method: 'DELETE'});
    S.designs = r.designs; await loadDesigns(); toast('Deleted.');
  });
  initSeedBox();
  if (!types.e) await loadTree();
}
async function loadTree() {
  setTimeout(fillTargets, 0);
  let tree;
  try {
    tree = await api('/api/design/tree?ship=' + $('#dShip').value);
  } catch (e) {
    // The part list is read from the game's own files: say why it is empty, where it would be.
    $('#dTree').innerHTML = `<p>${failNote(e)}</p>`;
    S.look = {primary: [], secondary: [], undercoat: [], mode: []}; S.lookOpen = null; renderLookPicker();
    if (e.gameData) return;   // the message is already in the box; no banner on top of it
    throw e;
  }
  $('#dTree').innerHTML = ''; renderGroups(tree, $('#dTree')); preview(); updateOdds();
  S.look = {primary: [], secondary: [], undercoat: [], mode: []}; S.lookOpen = null; renderLookPicker();
}
const LOOK_ROWS = [['primary', 'Main colour', 'paint'], ['secondary', 'Second colour', 'paint'], ['undercoat', 'Undercoat', 'undercoat']];
const cap = m => m ? m[0] + m.slice(1).toLowerCase() : '';
function renderLookPicker() {
  const box = $('#dLook'), o = S.lookOpts;
  if (o.error) { box.innerHTML = `<b>Colours</b><p style="margin:6px 0 0">${failNote(o.error)}</p>`; return; }
  if (o.no_seed_look.includes($('#dShip').value)) {
    box.innerHTML = '<b>Colours</b><p class="muted" style="margin:6px 0 0">Set by their parts and your paint, not the seed. Use Recolour on My Ships.</p>';
    return;
  }
  const palOf = k => LOOK_ROWS.find(r => r[0] === k)[2];
  const chips = k => S.look[k].length
    ? S.look[k].map(i => `<span class="sw" title="colour ${i}" style="background:${o[palOf(k)][i]}"></span>`).join('')
    : '<span class="muted">Any</span>';
  box.innerHTML = '<b>Colours &amp; finish</b> <span class="muted">(set by the seed; click colours to allow them, again to remove)</span>' +
    LOOK_ROWS.map(([k, label, pal]) => `<div class="lookrow"><label class="muted">${label}</label><div>
      <div class="lookpick">${chips(k)}<button class="btn" data-open="${k}" style="padding:3px 9px">${S.lookOpen === k ? 'Done' : 'Choose'}</button>
        ${S.look[k].length ? `<button class="btn" data-clear="${k}" style="padding:3px 9px">Any</button>` : ''}</div>
      ${S.lookOpen === k ? `<div class="lookgrid">${o[pal].map((c, i) => `<i data-k="${k}" data-i="${i}" class="${S.look[k].includes(i) ? 'on' : ''}" title="colour ${i}" style="background:${c}"></i>`).join('')}</div>` : ''}
    </div></div>`).join('') +
    `<div class="lookrow"><label class="muted">Hull finish</label><div class="lookpick">${o.modes.map(m =>
      `<label><input type="checkbox" data-mode="${m}" ${S.look.mode.includes(m) ? 'checked' : ''}> ${cap(m)}</label>`).join('')}
      <span class="muted">(none ticked = any)</span></div></div>`;
  box.querySelectorAll('[data-open]').forEach(b => b.onclick = () => { S.lookOpen = S.lookOpen === b.dataset.open ? null : b.dataset.open; renderLookPicker(); });
  /* Every change of colour re-measures, because the colour is half of what makes a design
     rare and used to be left out of the estimate entirely. */
  box.querySelectorAll('[data-clear]').forEach(b => b.onclick = () => { S.look[b.dataset.clear] = []; renderLookPicker(); updateOdds(); });
  box.querySelectorAll('.lookgrid i').forEach(el => el.onclick = () => {
    const list = S.look[el.dataset.k], i = +el.dataset.i, at = list.indexOf(i);
    if (at >= 0) list.splice(at, 1); else list.push(i);
    renderLookPicker(); updateOdds();
  });
  box.querySelectorAll('[data-mode]').forEach(cb => cb.onchange = () => {
    S.look.mode = [...box.querySelectorAll('[data-mode]:checked')].map(x => x.dataset.mode);
    updateOdds();
  });
}
const lookSet = () => S.look && ['primary', 'secondary', 'undercoat', 'mode'].some(k => S.look[k].length);
function lookBadge(look) {
  if (!look || !S.lookOpts || S.lookOpts.error) return '';
  const o = S.lookOpts, sw = (pal, i) => `<span class="sw" title="colour ${i}" style="background:${o[pal][i]}"></span>`;
  return `<div class="row" style="gap:4px;margin-top:4px">${sw('paint', look.primary)}${sw('paint', look.secondary)}${sw('undercoat', look.undercoat)}
    <span class="muted" style="font-size:12px">${cap(look.mode)}</span></div>`;
}
/* `changed` is what to do when a choice is made -- the Designer redraws its preview and odds,
   the Fleet page's freighter builder has its own. */
function renderGroups(groups, box, changed) {
  changed = changed || (() => { preview(); updateOdds(); });
  for (const g of groups) {
    const row = document.createElement('div'); row.className = 'grp';
    const label = document.createElement('label');
    /* The game's own word for a group is an abbreviation (_LSIDEACC_, _TS5A_); where we have a
       plain name for it that is what the row says, with the raw one still on hover. */
    label.textContent = g.label || g.type.replace(/^_+|_+$/g, '').replace(/_/g, ' '); label.title = g.type;
    const sel = document.createElement('select');
    sel.innerHTML = '<option value="">Any</option>' + g.options.map((o, i) => `<option value="${i}">${esc(o.name ? `${o.name}  (${o.id})` : o.id)}</option>`).join('');
    sel.dataset.ids = JSON.stringify(g.options.map(o => o.id));
    sel.dataset.weights = JSON.stringify(g.options.map(o => o.weight == null ? 20 : o.weight));
    for (const o of g.options) S.optLabel[o.id] = o.name || o.id;
    const kids = document.createElement('div'); kids.className = 'kids';
    sel.onchange = () => { kids.innerHTML = ''; const o = g.options[sel.value]; if (o && o.children.length) renderGroups(o.children, kids, changed); changed(); };
    /* A group with one option is not a choice: every ship or tool of this kind gets that part,
       so the row could only ever say the same thing back. It is chosen and hidden instead,
       which keeps the part in the preview and in what the search asks for, and brings out
       whatever hangs off it -- that is often where the real choices are. Those come up a level
       rather than staying indented under a row nobody can see. */
    const forced = g.options.length === 1;
    if (forced) { row.hidden = true; sel.value = '0'; }
    row.append(label, sel); box.append(row, kids);
    if (forced && g.options[0].children.length) renderGroups(g.options[0].children, box, changed);
  }
}
const wantedIn = root => $$(root + ' select').filter(s => s.value !== '').map(s => JSON.parse(s.dataset.ids)[+s.value]);
const wanted = () => wantedIn('#dTree');
let previewTimer;
function preview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    const parts = wanted(), box = $('#dPreview');
    if (!parts.length) { VIEWERS.dPreview?.destroy(); delete VIEWERS.dPreview; box.classList.remove('v3d'); box.innerHTML = '<span class="muted">Pick a part and it appears here.</span>'; return; }
    const url = modelUrl($('#dShip').value, 'parts=' + encodeURIComponent(parts.join(',')));
    if (VIEWERS.dPreview) VIEWERS.dPreview.load(url).catch(e => toast(e.message, true));
    else show3d('dPreview', url);
  }, 150);
}
$('#dGo').onclick = () => guard(async () => {
  const want = wanted(); if (!want.length && !lookSet()) throw new Error('Pick at least one part or colour first.');
  const r = await post('/api/design/search', {ship: $('#dShip').value, want, n: +$('#dN').value,
    seconds: searchSeconds(), look: S.look, colour: $('#dColour').value});
  S.job = {id: r.job, ship: $('#dShip').value, want: +$('#dN').value,
           oneIn: S.measured || oddsOneIn()}; $('#dResults').innerHTML = '';
  $('#dGo').disabled = $('#dFind').disabled = true; $('#dStop').disabled = false; pollJob();
});
$('#dStop').onclick = () => S.job && post(`/api/jobs/${S.job.id}/cancel`, {});
$('#dLimit').onchange = () => { $('#dSecs').disabled = !$('#dLimit').checked; };
$('#dColour').onchange = updateOdds;
/* Seconds to allow, or null for "until I press Stop". */
const searchSeconds = () => $('#dLimit').checked ? Math.max(60, (+$('#dSecs').value || 10) * 60) : null;

/* How long the rest of the search should take, from the odds and the speed it is really running at. */
function etaText(j, job) {
  const tested = Number(j.tested) || 0, secs = Number(j.seconds) || 0, got = j.results.length;
  if (secs > 2 && tested) localStorage.setItem('searchRate', Math.round(tested / secs));
  // What the search has watched go past beats anything worked out beforehand. With nothing
  // found yet it is still a bound: a design half a billion seeds have not produced is not
  // one seed in six, and saying so is how the estimate came to look broken.
  const oneIn = got ? tested / got : Math.max(job.oneIn || 1, tested);
  if (oneIn <= 1 || secs < 2 || !tested) return '';
  const rate = tested / secs, left = Math.max(0, (job.want || 1) - got);
  if (!left) return '';
  // Seeds are independent, so what has been tested already does not bring the next result closer.
  const hedge = got ? 'about ' : 'at least ';
  return `${(rate / 1e6).toFixed(1)} M seeds/s, ${hedge}${humanTime(oneIn / rate)} per result`
    + (left > 1 ? `, ${hedge}${humanTime(left * oneIn / rate)} for all ${left} left` : '');
}
/* An empty search means one of three things -- too rare, not left running long enough, or
   parts that all but rule the colour out -- and all three look the same in the status line.
   Say which from what the search actually watched go past. */
function verdict(j, job) {
  const tested = Number(j.tested) || 0;
  if (j.results.length || j.status === 'running' || !tested) return '';
  const near = Number(j.wrong_colour) || 0, secs = Number(j.seconds) || 0;
  const n = job.oneIn, rate = secs > 1 ? tested / secs : searchRate();
  // Parts can push a colour to the edge of impossible without quite forbidding it: a Stinger
  // top flap over the narrow cockpit is black about one seed in twenty million, measured over
  // 250 million of them. So give the count and the bound it puts on the odds, and let the
  // reader decide -- calling it impossible on a sample this size is how we got it wrong before.
  if (near > 50000 && ($('#dColour').value || lookSet()))
    return ` -- ${near.toLocaleString()} seeds had these parts and none in the colour you asked for, `
      + `so with these parts that colour is rarer than 1 in ${near.toLocaleString()}. `
      + 'Change the part that drives the colour, or set the colour back to Any.';
  return n > 1 ? ` -- nothing yet. These parts are about 1 in ${Math.round(n).toLocaleString()} seeds, `
    + `so one takes about ${humanTime(n / rate)}. Press Search again to keep looking, or `
    + 'use "Make it searchable" to let go of the details that cost the most.' : '';
}
async function pollJob() {
  const job = S.job, j = await api('/api/jobs/' + job.id);
  const eta = j.status === 'running' ? etaText(j, job) : '';
  $('#dStatus').textContent = `${j.status}: tested ${Number(j.tested).toLocaleString()} seeds in ${Number(j.seconds).toFixed(0)}s, `
    + `found ${j.results.length}${eta ? ' -- ' + eta : ''}${verdict(j, job)}${j.error ? ' -- ' + j.error : ''}`;
  const box = $('#dResults');
  for (let i = box.children.length; i < j.results.length; i++) {
    const res = j.results[i], d = document.createElement('div'); d.className = 'card res';
    // An interceptor seed that colours its own hull builds the ship you asked for and then
    // refuses to be painted, so it is worth seeing before you pick one rather than after.
    const stuck = res.paints === false ? '<span class="badge hot" title="This seed colours itself and ignores paint -- which is how the black ones happen">SEED COLOUR ONLY</span>' : '';
    d.innerHTML = `<img class="thumb" alt="">${lookBadge(res.look)}${stuck}
      <div class="row" style="margin-top:6px;justify-content:space-between"><code>${res.seed}</code>
        <span class="row" style="gap:6px"><button class="btn ghost" data-see title="Show this one in the preview above">${ic('search')}See it</button>
        <button class="btn">${ic('box')}Put in my save...</button></span></div>`;
    d.querySelector('button:not([data-see])').onclick = () => applySeed(res.seed, job.ship);
    d.querySelector('[data-see]').onclick = () => showSeed(job.ship, res.seed);
    thumbInto(d.querySelector('img'), job.ship, res.seed);
    box.append(d);
  }
  if (j.status === 'running') setTimeout(() => guard(pollJob), 800);
  else { $('#dGo').disabled = $('#dFind').disabled = false; $('#dStop').disabled = true; }
}
