/* Four pages off one save read: Unlocks (knowledge, rewards), Fleet (the freighter and its
   frigates), Multi-tools and Companions. /api/extras answers all of them, so the answer is kept
   and shared rather than asked for again when you cross between them; any write throws it away
   and asks afresh. */
let EXTRAS = null;

async function extras(fresh) {
  if (fresh || !EXTRAS) EXTRAS = await api('/api/extras?path=' + encodeURIComponent(S.path));
  return EXTRAS;
}

/* After a write, whichever page is open redraws from a fresh read. */
const EXTRAS_PAGES = {'page-fleet': () => loadFleet(), 'page-multitools': () => loadMultitools(),
                      'page-companions': () => loadCompanions()};
function reloadExtras() {
  EXTRAS = null;
  const open = Object.keys(EXTRAS_PAGES).find(id => $('#' + id)?.classList.contains('active'));
  return open ? EXTRAS_PAGES[open]() : loadUnlocks();
}
const extrasAct = (body, msg) => guard(async () => {
  await post('/api/extras', {path: S.path, ...body});
  toast(msg + ' Backup made.');
  await reloadExtras();
});

const classBox = (v, id) => `<select id="${id}">${['C', 'B', 'A', 'S'].map(c => `<option ${c === v ? 'selected' : ''}>${c}</option>`).join('')}</select>`;

async function loadUnlocks() {
  if (!S.path) return;
  const d = await extras();
  const bar = ([a, b]) => `<progress max="${b}" value="${a}"></progress> <span class="muted">${a} / ${b}</span>`;
  $('#uKnow').innerHTML = `<div class="form" style="grid-template-columns:150px 1fr auto;align-items:center;row-gap:8px">
    ${Object.entries(d.knowledge.words).map(([race, v]) => `<label>${esc(race)} words</label><div>${bar(v)}</div>
      <button class="btn" data-words="${esc(race)}" ${v[0] >= v[1] ? 'disabled' : ''}>Learn all</button>`).join('')}
    ${d.knowledge.groups.map(g => `<label>${esc(g.label)}</label><div>${bar([g.known, g.total])}</div>
      <button class="btn" data-learn="${g.group}" ${g.known >= g.total ? 'disabled' : ''}>Learn all</button>`).join('')}</div>
    <div class="row" style="margin-top:10px"><button class="btn primary" data-words="*">Learn every alien word</button>
      <button class="btn primary" id="uEverything">Unlock everything</button></div>`;
  $('#uEverything').onclick = () => guard(async () => {
    if (!confirm('Learn every word, blueprint, recipe, base part and customisation part in this save?')) return;
    let n = 0;
    await post('/api/extras', {path: S.path, action: 'words'});
    for (const g of d.knowledge.groups) n += (await post('/api/extras', {path: S.path, action: g.group})).result || 0;
    toast(`Unlocked ${n} blueprints and recipes, plus every word. Backup made.`);
    await reloadExtras();
  });
  $$('#uKnow [data-words]').forEach(b => b.onclick = () => extrasAct({action: 'words', races: b.dataset.words === '*' ? null : [b.dataset.words]}, 'Words learned.'));
  $$('#uKnow [data-learn]').forEach(b => b.onclick = () => extrasAct({action: b.dataset.learn}, 'Learned.'));
  await loadRewards();
}

async function loadFleet() {
  if (!S.path) return;
  await loadFreighter();       // both live in find.js, with the rest of the star-system code
  await loadFreighterBuilder();
  const d = await extras();
  $('#uFrig').innerHTML = d.frigates.map(f => `<div class="card"><div class="row"><b>${esc(f.name || f.type + ' frigate')}</b><span class="badge">${esc(f.type)}</span>
      ${f.damaged ? '<span class="badge hot">DAMAGED</span>' : ''}<span class="muted">${f.expeditions} expeditions</span></div>
    <div class="form" style="margin-top:8px"><label>Name</label><input id="fr_n${f.index}" value="${esc(f.name)}" placeholder="(unnamed)"><label>Class</label>${classBox(f.class, 'fr_c' + f.index)}
      ${Object.entries(f.stats).map(([k, v]) => `<label>${esc(k)}</label><input type="number" data-stat="${esc(k)}" data-fr="${f.index}" value="${v}" style="width:90px">`).join('')}</div>
    <div class="row" style="margin-top:8px"><button class="btn primary" data-fs="${f.index}">Save</button>${f.damaged ? `<button class="btn" data-fx="${f.index}">Repair</button>` : ''}</div></div>`).join('') || '<p class="muted">No frigates.</p>';
  $$('[data-fs]').forEach(b => b.onclick = () => { const i = b.dataset.fs, stats = {};
    $$(`[data-fr="${i}"]`).forEach(el => stats[el.dataset.stat] = +el.value);
    extrasAct({action: 'frigate', index: +i, name: $('#fr_n' + i).value, class: $('#fr_c' + i).value, stats}, 'Frigate saved.'); });
  $$('[data-fx]').forEach(b => b.onclick = () => extrasAct({action: 'frigate', index: +b.dataset.fx, repair: true}, 'Frigate repaired.'));
}

async function loadMultitools() {
  if (!S.path) return;
  const d = await extras();
  // The look -- shape and colours -- is changed in the builder below, where it can be previewed,
  // so the card shows the seed but does not edit it blind; "Edit look" opens the builder on this
  // tool. Only the name and class, which the builder does not touch, stay here.
  $('#uTools').innerHTML = d.multitools.map(m => `<div class="card">${m.kind && m.seed
      ? `<img class="thumb mtthumb" data-thumb="${esc(m.kind)}" data-seed="${esc(m.seed)}" alt="">` : ''}
    <div class="row"><b>${esc(m.name || m.type)}</b>${m.active ? '<span class="badge hot">EQUIPPED</span>' : ''}
    <span class="muted">${esc(m.type)}${m.large ? '<span title="The flag the save itself carries. Pistol and rifle above are measured off the model, so if the two ever disagree you can see both."> &middot; large</span>' : ''} &middot; ${m.slots} slots &middot; <code class="mono">${esc(m.seed)}</code></span></div>
    <div class="form" style="margin-top:8px"><label>Name</label><input id="mt_n${m.index}" value="${esc(m.name)}" placeholder="(unnamed)"><label>Class</label>${classBox(m.class, 'mt_c' + m.index)}</div>
    <div class="row" style="margin-top:8px"><button class="btn primary" data-mtlook="${m.index}" data-kind="${esc(m.kind || '')}" data-seed="${esc(m.seed)}" data-icon="wrench">Edit look</button>
      <button class="btn" data-mt="${m.index}">Save name &amp; class</button></div></div>`).join('') || '<p class="muted">No multi-tools.</p>';
  $$('[data-mt]').forEach(b => b.onclick = () => { const i = b.dataset.mt;
    extrasAct({action: 'multitool', index: +i, name: $('#mt_n' + i).value, class: $('#mt_c' + i).value}, 'Multi-tool saved.'); });
  $$('[data-mtlook]').forEach(b => b.onclick = () => guard(() => mbEdit(+b.dataset.mtlook, b.dataset.kind, b.dataset.seed)));
  $('#uTools').querySelectorAll('img[data-thumb]').forEach(img => {
    if (!img.dataset.done) { img.dataset.done = '1'; thumbInto(img, img.dataset.thumb, img.dataset.seed); }
  });
  // The builder comes after the list. Its parts can need the game's files, and when they are locked
  // it says so in its own box instead of holding the save's tools back (the next visit tries again).
  try {
    await loadToolBuilder();          // fills the Kind list and the "put it on" target
  } catch (e) {
    delete $('#mbTree').dataset.built;  // so the next visit reads the parts again
    $('#mbTree').innerHTML = `<p class="muted" style="margin:0">${esc(e.message)}</p>`;
  }
}

async function loadCompanions() {
  if (!S.path) return;
  const d = await extras();
  /* Traits and moods are stored as plain numbers, and the game does not write down what each
     slot means, so they are shown as a bar rather than captioned with a guess. */
  const fact = (label, value) => value === '' || value == null ? ''
    : `<div class="row" style="gap:8px;margin-top:2px"><span class="muted" style="min-width:94px">${label}</span><span>${value}</span></div>`;
  const bars = nums => (nums || []).map(n =>
    `<span class="badge" title="${n}">${(+n).toFixed(2)}</span>`).join(' ');
  $('#uPets').innerHTML = d.companions.map(p => `<div class="card">
    <div class="row"><b>${esc(p.name || p.creature)}</b>
      ${p.name && p.creature ? `<span class="muted">${esc(p.creature)}</span>` : ''}
      ${p.predator ? '<span class="badge hot">PREDATOR</span>' : '<span class="badge">GRAZER</span>'}
      ${p.fur ? '<span class="badge">FURRY</span>' : ''}
      ${p.summoned ? '' : '<span class="badge">NEVER SUMMONED</span>'}</div>
    <div style="margin-top:8px">
      ${fact('Kind', esc(p.kind))}
      ${fact('Biome', esc(p.biome))}
      ${fact('Size', (+p.scale).toFixed(2) + '&times;')}
      ${fact('Trust', (+p.trust).toFixed(2))}
      ${fact('Traits', bars(p.traits))}
      ${fact('Mood', bars(p.moods))}
      ${p.battles ? fact('Battles won', p.battles) : ''}
      ${fact('Seed', `<code>${esc(p.seed)}</code>`)}
    </div>
    <div class="form" style="margin-top:10px"><label>Name</label><input id="pt_n${p.index}" value="${esc(p.name)}" placeholder="(unnamed)"><label>Size</label>
      <input id="pt_s${p.index}" type="number" step="0.05" min="0.1" max="10" value="${p.scale}" style="width:90px"></div>
    <div class="row" style="margin-top:8px"><button class="btn primary" data-pt="${p.index}">Save</button></div></div>`).join('')
    || '<p class="muted">No companions in this save. Adopt an egg or tame a creature and it turns up here.</p>';
  $$('[data-pt]').forEach(b => b.onclick = () => { const i = b.dataset.pt;
    extrasAct({action: 'companion', index: +i, name: $('#pt_n' + i).value, scale: +$('#pt_s' + i).value}, 'Companion saved.'); });
}

/* ---- building a multi-tool ----------------------------------------------------------------
   The ship Designer, pointed at the thing in your hands. A multi-tool is generated from a seed
   exactly as a ship is -- the game describes how one goes together in the same kind of file --
   so the part tree, the preview and the seed hunt are the same machinery. Nothing here can
   invent a tool the game could not: the parts offered are the game's own, and the result is
   always a real seed that grows them rather than a shape written straight into the save. */
const MB = {job: null, timer: null, seed: null, look: {}};

/* ---- the colours a seed gives a tool -------------------------------------------------------
   A tool is coloured by its seed, not by any paint the game lets you put on it, so asking for a
   colour means hunting for a seed that has it -- the same thing the ship Designer does. Which
   rows are offered comes from the tool itself: a standard tool is drawn in the palette's fourth
   colour (its body) with two more on the base plate, and a staff has no body colour of its own. */
const MB_ROWS = {body: 'Body', primary: 'Primary', secondary: 'Second'};

async function mbLook() {
  const box = $('#mbLook'), rows = mbType().colours || [];
  if (!rows.length) { box.hidden = true; MB.look = {}; return; }
  if (!S.lookOpts || S.lookOpts.error) S.lookOpts = await api('/api/look/options');  // a failed load is asked again, not reused
  box.hidden = false;
  const o = S.lookOpts;
  const chips = k => (MB.look[k] || []).length
    ? MB.look[k].map(i => `<span class="sw" title="colour ${i}" style="background:${o.paint[i]}"></span>`).join('')
    : '<span class="muted">Any</span>';
  box.innerHTML = '<b>Colours</b> <span class="muted">(the seed gives these; click to allow one, again to drop it)</span>'
    + rows.map(k => `<div class="lookrow"><label class="muted">${MB_ROWS[k] || k}</label><div>
      <div class="lookpick">${chips(k)}<button class="btn" data-mbopen="${k}" style="padding:3px 9px">${MB.lookOpen === k ? 'Done' : 'Choose'}</button>
        ${(MB.look[k] || []).length ? `<button class="btn" data-mbclear="${k}" style="padding:3px 9px">Any</button>` : ''}</div>
      ${MB.lookOpen === k ? `<div class="lookgrid">${o.paint.map((c, i) => `<i data-mbk="${k}" data-mbi="${i}" class="${(MB.look[k] || []).includes(i) ? 'on' : ''}" title="colour ${i}" style="background:${c}"></i>`).join('')}</div>` : ''}
    </div></div>`).join('');
  $$('#mbLook [data-mbopen]').forEach(b => b.onclick = () => {
    MB.lookOpen = MB.lookOpen === b.dataset.mbopen ? null : b.dataset.mbopen; guard(mbLook);
  });
  $$('#mbLook [data-mbclear]').forEach(b => b.onclick = () => { MB.look[b.dataset.mbclear] = []; guard(mbLook); });
  $$('#mbLook .lookgrid i').forEach(el => el.onclick = () => {
    const list = MB.look[el.dataset.mbk] = MB.look[el.dataset.mbk] || [], i = +el.dataset.mbi, at = list.indexOf(i);
    if (at >= 0) list.splice(at, 1); else list.push(i);
    guard(mbLook);
  });
}

const mbLookSet = () => Object.values(MB.look).some(v => v && v.length);

async function loadToolBuilder() {
  const sel = $('#mbTarget');
  sel.innerHTML = (EXTRAS?.multitools || []).map(m =>
    `<option value="${m.index}">${esc(m.name || m.type || 'Multi-tool')}${m.active ? ' (equipped)' : ''}</option>`).join('')
    || '<option value="">No multi-tool in this save</option>';
  if ($('#mbTree').dataset.built) return;     // the tree is read once and then kept
  MB.types = await api('/api/multitool/types');  // if this fails, nothing is marked built: the next visit retries
  $('#mbTree').dataset.built = '1';
  /* Two of the game's tools are built out of parts; the rest are one shape each. Keeping them
     apart in the list saves picking one and finding nothing to choose from. */
  const group = (name, ts) => ts.length
    ? `<optgroup label="${name}">${ts.map(t => `<option value="${esc(t.ship)}">${esc(t.label)}</option>`).join('')}</optgroup>` : '';
  $('#mbShip').innerHTML = group('Built from parts', MB.types.filter(t => t.designable))
    + group('One fixed shape', MB.types.filter(t => !t.designable));
  await mbTree();
}

const mbKind = () => $('#mbShip').value || 'multitool';
const mbType = () => (MB.types || []).find(t => t.ship === mbKind()) || {};

async function mbTree() {
  const box = $('#mbTree'), t = mbType();
  MB.seed = null; $('#mbUse').hidden = true; $('#mbWhat').hidden = true;
  MB.look = {}; MB.lookOpen = null;
  await mbLook();
  $('#mbFind').hidden = $('#mbStop').hidden = !t.designable;
  if (!t.designable) {
    box.innerHTML = `<p class="muted" style="margin:0">One fixed shape: nothing to pick${t.painted
      ? ', and a seed only changes its colours' : '. Its colours are fixed too, so every one of these is the same'}.${
      t.game_name ? '' : ' Named after its model file.'}</p>`;
    mbShowSeed($('#mbSeed').value.trim() || randomSeed());
    return;
  }
  box.innerHTML = '<span class="muted">Reading the parts...</span>';
  const tree = await api('/api/design/tree?ship=' + mbKind());
  box.innerHTML = t.painted ? ''
    : '<p class="muted" style="margin:0 0 8px">The seed picks the parts but not the colours: those are in its textures, the same on every one.</p>';
  renderGroups(tree, box, mbPreview);
  mbPreview();
}

/* What a seed really made: the game's own name for each part it chose, and for a standard tool
   the kind it came out as -- most seeds grow the ordinary shape, but one in twenty-one grows one
   of the three rare ones instead. */
async function mbBreakdown(seed) {
  const box = $('#mbWhat');
  try {
    const r = await api(`/api/parts?ship=${encodeURIComponent(mbKind())}&seed=${encodeURIComponent(seed)}`);
    /* What the seed grew. A standard tool comes out a pistol or a rifle depending on how long
       it is, and one seed in twenty-one grows one of the rare three instead. */
    if (r.type) $('#mbStatus').textContent = `Seed ${seed}: a ${r.type}.`;
    /* The name already says which group it belongs to ("Stock plate 7"), so printing the group
       as well only says it twice. It stays on hover, with the game's own id. */
    box.innerHTML = r.parts.map(p => `<div title="${esc(p.group)} &middot; ${esc(p.id)}">${'&nbsp;&nbsp;&nbsp;'.repeat(p.depth)}<b>${esc(p.name || p.id)}</b>
      <span>1 of ${p.choices}</span></div>`).join('');
    box.hidden = !r.parts.length;
  } catch (e) {
    box.hidden = true;
  }
}

function mbPreview() {
  clearTimeout(MB.timer);
  MB.timer = setTimeout(() => {
    const parts = wantedIn('#mbTree'), box = $('#mbPreview');
    $('#mbUse').hidden = true; MB.seed = null; $('#mbWhat').hidden = true;
    if (!parts.length) {
      VIEWERS.mbPreview?.destroy(); delete VIEWERS.mbPreview;
      box.classList.remove('v3d');
      box.innerHTML = '<span class="muted">Nothing chosen yet. Pick a part and it appears here.</span>';
      return;
    }
    const url = modelUrl(mbKind(), 'parts=' + encodeURIComponent(parts.join(',')));
    const nothing = head => {
      if (head && head.groups.length) return;
      VIEWERS.mbPreview?.destroy(); delete VIEWERS.mbPreview;
      box.classList.remove('v3d');
      box.innerHTML = '<span class="muted">These parts draw nothing on their own. Pick a few more rows.</span>';
    };
    /* Load into the viewer that is already there rather than mounting a new one. A new one
       starts at its own angle, so the thing being built jumped back to three-quarters view
       every time a part was picked, however the user had turned it. */
    if (VIEWERS.mbPreview && box.classList.contains('v3d')) {
      VIEWERS.mbPreview.load(url).then(nothing).catch(e => toast(e.message, true));
    } else {
      show3d('mbPreview', url, null, nothing);
    }
  }, 250);
}

function mbShowSeed(seed) {
  if (!seed) throw new Error('Type a seed first.');
  MB.seed = seed;
  $('#mbSeed').value = seed;
  show3d('mbPreview', modelUrl(mbKind(), 'seed=' + encodeURIComponent(seed)));
  $('#mbUse').hidden = false;
  $('#mbStatus').textContent = `Showing seed ${seed}.`;
  guard(() => mbBreakdown(seed));
}

async function mbEdit(index, kind, seed) {
  // Open the builder on one of your tools: its kind, its tool picked as the target, and its
  // current seed shown, so changing the look is one place with a picture, not a blind box above.
  const ship = $('#mbShip');
  if (kind && [...ship.options].some(o => o.value === kind)) ship.value = kind;
  if (seed) $('#mbSeed').value = seed;     // before mbTree, so a fixed-shape kind previews it too
  await mbTree();
  const tgt = $('#mbTarget');
  if ([...tgt.options].some(o => o.value === String(index))) tgt.value = String(index);
  if (seed) {
    clearTimeout(MB.timer);                // mbTree queues an empty-parts preview; drop it
    await mbShowSeed(seed);                // and show the tool's own seed instead
  }
  $('#mbBuild').scrollIntoView({behavior: 'smooth', block: 'start'});
}

async function mbFind() {
  const want = wantedIn('#mbTree');
  if (!want.length && !mbLookSet()) throw new Error('Pick at least one part or colour first.');
  const look = {};
  for (const [k, v] of Object.entries(MB.look)) if (v && v.length) look[k] = v;
  const r = await post('/api/design/search', {ship: mbKind(), want, n: 5, seconds: 600, look});
  MB.job = {id: r.job, ship: mbKind()};
  $('#mbResults').innerHTML = '';
  $('#mbFind').disabled = true; $('#mbStop').disabled = false;
  mbPoll();
}

async function mbPoll() {
  const j = await api('/api/jobs/' + MB.job.id);
  $('#mbStatus').textContent = `${j.status}: tested ${Number(j.tested).toLocaleString()} seeds in `
    + `${Number(j.seconds).toFixed(0)}s, found ${j.results.length}${j.error ? ' -- ' + j.error : ''}`;
  const box = $('#mbResults');
  /* Cards are added as results arrive, never rebuilt. A rebuild throws away the <img> a
     picture is halfway through being drawn into, and the picture then lands on a card that is
     no longer on the page -- five results, five blank squares. */
  for (let i = box.children.length; i < j.results.length; i++) {
    const res = j.results[i], d = document.createElement('div');
    d.className = 'card res';
    d.innerHTML = `<img class="thumb" alt="">
      <div class="row" style="margin-top:6px;justify-content:space-between"><code>${esc(res.seed)}</code>
        <button class="btn">Use this one</button></div>`;
    d.querySelector('button').onclick = () => guard(() => mbUse(res.seed));
    thumbInto(d.querySelector('img'), MB.job.ship, res.seed);
    box.append(d);
  }
  if (j.status === 'running') return void setTimeout(() => guard(mbPoll), 900);
  $('#mbFind').disabled = false; $('#mbStop').disabled = true;
}

async function mbUse(seed) {
  const index = $('#mbTarget').value;
  if (index === '') throw new Error('There is no multi-tool in this save to put it on.');
  const which = $('#mbTarget').selectedOptions[0].textContent.trim(), kind = mbKind();
  const was = (EXTRAS?.multitools || []).find(m => m.index === +index);
  // Each kind of tool is its own model, not another shape of one model. Reseeding the kind you
  // already hold is the ordinary case; swapping kind rewrites the model file as well, and the
  // game has not been watched doing that to an existing tool, so it is called out.
  const swapping = was && was.kind !== kind;
  if (!confirm(`Give "${which}" the seed ${seed}?\n\n` +
    'Shape and colours change; its name, class and contents stay. A backup is made first.' +
    (swapping ? `\n\nThis also makes it a ${mbType().label || kind}, which the game only does when it hands you a `
      + 'new tool -- check it in game.' : ''))) return;
  await post('/api/extras', {path: S.path, action: 'multitool', index: +index, seed, model: kind});
  toast('Multi-tool rebuilt. Backup made.');
  EXTRAS = null;
  await loadMultitools();
}

$('#mbShip').onchange = () => guard(mbTree);
$('#mbReset').onclick = () => guard(mbTree);
$('#mbRoll').onclick = () => { $('#mbSeed').value = randomSeed(); guard(async () => mbShowSeed($('#mbSeed').value)); };
$('#mbSee').onclick = () => guard(async () => mbShowSeed($('#mbSeed').value.trim()));
$('#mbSeed').onkeydown = e => { if (e.key === 'Enter') guard(async () => mbShowSeed($('#mbSeed').value.trim())); };
$('#mbUse').onclick = () => guard(() => mbUse(MB.seed));
$('#mbFind').onclick = () => guard(mbFind);
$('#mbStop').onclick = () => MB.job && post(`/api/jobs/${MB.job.id}/cancel`, {});

const REW = {group: 'expedition'};
async function loadRewards() {
  const d = await api(`/api/rewards?path=${encodeURIComponent(S.path)}&group=${REW.group}&q=${encodeURIComponent($('#wQ')?.value || '')}`);
  $('#wGroups').innerHTML = d.groups.map(g => `<button class="btn ${g.group === REW.group ? 'primary' : ''}" data-g="${g.group}">${esc(g.label)}
      <span class="muted">${g.unlocked}/${g.total}</span></button>`).join('')
    + `<span style="flex:1"></span><button class="btn" id="wAll">Unlock all in this group</button><button class="btn" id="wAgain">Make all claimable again</button>`;
  $$('#wGroups [data-g]').forEach(b => b.onclick = () => { REW.group = b.dataset.g; guard(loadRewards); });
  const act = body => guard(async () => { const r = await post('/api/rewards', {path: S.path, group: REW.group, ...body});
    toast(`${r.changed} rewards updated. Backup made.`); await loadRewards(); });
  $('#wAll').onclick = () => act({unlock: true});
  $('#wAgain').onclick = () => act({redeemed: false});
  $('#wCount').textContent = `showing ${d.items.length} of ${d.shown}`;
  $('#wList').innerHTML = d.items.map(i => `<div class="rew ${i.unlocked ? 'on' : ''}"><span title="${esc(i.id)}">${esc(i.name)}</span>
      <button class="btn" data-id="${esc(i.id)}" data-u="${i.unlocked ? 0 : 1}">${i.unlocked ? 'Locked' : 'Unlock'}</button>
      ${i.redeemed ? `<button class="btn" data-id="${esc(i.id)}" data-r="0" title="Let the game give this reward again">Claim again</button>` : ''}</div>`).join('')
    || '<span class="muted">Nothing found.</span>';
  $$('#wList [data-u]').forEach(b => b.onclick = () => act({ids: [b.dataset.id], unlock: b.dataset.u === '1'}));
  $$('#wList [data-r]').forEach(b => b.onclick = () => act({ids: [b.dataset.id], redeemed: false}));
  let t = null; $('#wQ').oninput = () => { clearTimeout(t); t = setTimeout(() => guard(loadRewards), 250); };
}
