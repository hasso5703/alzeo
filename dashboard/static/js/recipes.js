// Recipes beta. The clipboard describes one profile, never a machine or a command.
(() => {
  const format = 'alzeo.selection.v1';
  const labels = new Map([
    ['stock', 'Qwen3.8 27B · NVFP4'], ['uncensored', 'Huihui · NVFP4'],
    ['fp8', 'Qwen3.8 27B · FP8'], ['uncensored-fp8', 'Huihui · FP8'],
    ['arete', 'Arete · NVFP4'], ['daisyrose', 'DaisyRose · NVFP4'],
    ['flash', 'RadixArk · NVFP4'], ['flash-nvda', 'NVIDIA · NVFP4'],
    ['flash-uncensored', 'Abliterated · NVFP4']
  ]);
  const modes = new Map([['1m', '1M context'], ['native', 'Native context'],
    ['context', 'Context'], ['concurrency', 'Concurrency'], ['throughput', 'Throughput']]);
  const lane = id => id.startsWith('flash') ? 'flash' : '27b';
  const fields = ['size', 'lane', 'model', 'mode'];
  const ui = key => $('rv-' + key);
  const last = new Map();
  let rows = [], machine, inventory, selected, pending, skipped, previousDigest;
  const number = n => Number.isInteger(n) && n > 0;
  const same = (a, b) => a.id === b.id && a.profile === b.profile && a.memory_gb === b.memory_gb;
  function valid(c){
    return c && labels.has(c.id) && modes.has(c.profile) && [64,128].includes(c.memory_gb)
      && (lane(c.id) === 'flash' ? c.memory_gb === 128 && !['1m','native'].includes(c.profile)
        : c.memory_gb === 128 ? ['native','1m'].includes(c.profile)
        : c.profile === 'native' && !c.id.endsWith('fp8'));
  }
  function selection(s){
    if (!valid(s) || s.format !== format || Object.keys(s).length !== 5 ||
        typeof s.sha256 !== 'string' || !/^[0-9a-f]{64}$/.test(s.sha256)) return null;
    return {format, id: s.id, memory_gb: s.memory_gb, profile: s.profile, sha256: s.sha256};
  }
  function fill(key, values, preferred, name){
    const select = ui(key), options = [...new Set(values)];
    const value = options.includes(preferred) ? preferred : options[0];
    select.replaceChildren(...options.map(v => {
      const o = el('option', '', name(v));
      o.value = v;
      return o;
    }));
    select.value = String(value);
    return value;
  }
  function detail(list, label, value, mono = false){
    list.append(el('dt', '', label), el('dd', mono ? 'rv-pin' : '', value));
  }
  function facts(row){
    const view = row.preview, local = row.local, settings = ui('settings'), here = ui('local');
    const seen = v => v === true ? 'Listed' : v === false ? 'Not listed' : 'Unknown';
    settings.replaceChildren(); here.replaceChildren();
    ui('window').textContent = number(view.context) ? view.context.toLocaleString('en-US') + ' tokens' : 'Native';
    ui('capacity').textContent = number(view.requests) ? String(view.requests) : 'Not set by this profile';
    const draft = view.draft, separate = draft.algorithm === 'DFLASH';
    ui('draft').textContent = draft.algorithm === 'none' ? 'Off' : draft.algorithm;
    detail(settings, 'Checkpoint', view.model.repo, true);
    detail(settings, 'Revision', view.model.revision, true);
    detail(settings, 'SGLang image', view.image, true);
    if (separate) {
      detail(settings, 'Draft model', draft.repo, true);
      detail(settings, 'Draft revision', draft.revision, true);
    }
    if (view.token_map) detail(settings, 'Draft token map', 'Used when available');
    detail(settings, 'KV cache', view.kv || 'Not set by this profile');
    if (Number.isFinite(view.memory_fraction))
      detail(settings, 'Static memory fraction', String(view.memory_fraction));
    detail(here, 'Engine image', seen(local.image));
    detail(here, 'Model revision', seen(local.model));
    if (separate) detail(here, 'Draft revision', seen(local.drafter));
    if (local.downloading) detail(here, 'Download', 'Active in this model repository');
    const diff = local.differences;
    const comparison = local.same_checkpoint === true ? 'Same checkpoint' : local.same_checkpoint === false ?
      'Different checkpoint' : 'Unknown';
    detail(here, 'Installed lane', comparison);
    if (Number.isInteger(diff)) detail(here, 'Compared settings', diff + (diff === 1 ? ' difference' : ' differences') +
      ' from this profile, including any change of serving mode');
    ui('age').textContent = inventory ? 'Inventory read ' + new Date(inventory * 1000).toLocaleString() :
      'No complete inventory. Refresh to try again.';
  }
  function render(choice = {}){
    const target = fill('size', rows.map(r => r.choice.memory_gb), choice.memory_gb || machine,
      n => n + ' GB' + (machine === n ? ' · Local' : ''));
    const atSize = rows.filter(r => r.choice.memory_gb === target);
    const family = fill('lane', atSize.map(r => lane(r.choice.id)), choice.lane || (choice.id && lane(choice.id)),
      x => x === '27b' ? '27B' : 'Flash-Next');
    const onLane = atSize.filter(r => lane(r.choice.id) === family);
    const id = fill('model', onLane.map(r => r.choice.id), choice.id, v => labels.get(v));
    const profiles = onLane.filter(r => r.choice.id === id);
    const profile = fill('mode', profiles.map(r => r.choice.profile), choice.profile, v => modes.get(v));
    const row = profiles.find(r => r.choice.profile === profile);
    const pick = selection(row.selection);
    selected = row.choice;
    last.set(target, selected);
    last.set(target + '/' + family, selected);
    previousDigest = pick?.sha256;
    ui('pick').hidden = false;
    ui('note').textContent = (skipped ? 'Reload this page to see all available profiles. ' : '') +
      (machine == null ? 'This Spark’s memory class is unknown. ' :
      machine !== target ? 'This preview targets a different size Spark. ' : '') +
      (target === 64 ? 'The installer offers 27B NVFP4 with native context on 64 GB.' :
        family === 'flash' ? 'The throughput profile turns off speculative decoding.' :
        'Choose native context or the 1,010,000-token service profile.');
    ui('message').textContent = '';
    ui('output').hidden = ui('copy').disabled = ui('json').hidden = ui('format').hidden = !pick;
    ui('share').hidden = false;
    ui('json').textContent = pick ? JSON.stringify(pick) : '';
    ui('status').textContent = labels.get(id) + ' · ' + modes.get(profile) + ' · ' + target + ' GB' +
      (pick ? '' : '. This version of Alzeo could not build that profile. Choose another or refresh.');
    if (pick) facts(row);
  }
  function reset(){
    rows = [];
    ui('pick').hidden = ui('output').hidden = ui('share').hidden = true;
    ui('note').textContent = ui('message').textContent = ui('json').textContent = '';
  }
  function busy(value){
    ui('refresh').setAttribute('aria-disabled', String(value));
    for (const key of fields) ui(key).disabled = value;
    ui('open').disabled = value;
    ui('copy').disabled = value || ui('output').hidden;
  }
  function stop(){
    if (pending) pending.abort();
    pending = null;
    busy(false);
  }
  async function load(fresh){
    stop();
    const ctl = new AbortController();
    pending = ctl;
    // Keep an existing preview in place while the inventory is read. Lock
    // the old selection until the refreshed profile has been validated.
    if (!fresh || !rows.length) reset();
    busy(true);
    ui('status').textContent = 'Reading profiles and inventory…';
    const timer = setTimeout(() => ctl.abort(), 45000);
    try {
      const r = await fetch('/api/recipes/plans' + (fresh ? '?refresh=1' : ''),
        {cache: 'no-store', signal: ctl.signal});
      if (pending !== ctl) return;
      if (r.status === 401){
        reset();
        ui('paste').value = '';
        ui('status').textContent = 'Sign in again to see the profiles.';
        login();
        return;
      }
      if (!r.ok) throw new Error('plans');
      const data = await r.json();
      if (pending !== ctl) return;
      const seen = new Set(), next = [];
      skipped = false;
      for (const row of data.profiles){
        if (!valid(row?.choice)) {
          skipped = true;
          continue;
        }
        const c = row.choice, key = [c.memory_gb, c.id, c.profile].join('/');
        if (seen.has(key)) throw new Error('duplicate');
        seen.add(key);
        if (row.error ? row.selection != null : (!selection(row.selection) || !same(c, row.selection) || !row.local ||
            !row.preview?.model || !row.preview?.draft || row.preview.lane !== lane(c.id)))
          throw new Error('profile');
        next.push(row);
      }
      if (!next.length) throw new Error('no profiles');
      rows = next;
      machine = [64,128].includes(data.memory_gb) ? data.memory_gb : null;
      inventory = Number.isFinite(data.inventory_at) ? data.inventory_at : null;
      const lost = selected && !rows.some(r => same(r.choice, selected));
      const old = previousDigest;
      render(lost ? {} : selected);
      if (lost) ui('status').textContent = 'The previous profile is no longer available. Showing ' + ui('status').textContent;
      else if (old && previousDigest && old !== previousDigest)
        ui('status').textContent = 'The profile has changed. Showing the updated version of ' + ui('status').textContent;
    } catch (e) {
      if (pending !== ctl) return;
      reset();
      ui('status').textContent = 'Could not read the profiles. Refresh the inventory to try again.';
    } finally {
      clearTimeout(timer);
      if (pending === ctl) {
        pending = null;
        busy(false);
      }
    }
  }
  function open(){
    if (pending || !rows.length) return;
    let choice;
    const raw = ui('paste').value;
    // The exported JSON is a flat object with five scalar members. Count
    // names before parsing, since JSON.parse keeps just the last duplicate.
    if (raw.length <= 1024 && raw.match(/"(?:[^"\\]|\\.)*"\s*:/g)?.length === 5) {
      try { choice = selection(JSON.parse(raw)); } catch { /* feedback below */ }
    }
    const match = choice && rows.find(r => same(r.choice, choice));
    if (!choice) ui('message').textContent = 'Paste a selection copied from Recipes.';
    else if (!match || !match.selection) ui('message').textContent = 'This profile is unavailable in this version of Alzeo.';
    else if (choice.sha256 !== match.selection.sha256)
      ui('message').textContent = 'This profile has changed. Your preview has not been replaced.';
    else {
      render(choice);
      ui('paste').value = '';
      ui('message').textContent = 'Selection opened above.';
      ui('size').focus();
    }
  }
  for (const key of fields) ui(key).addEventListener('change', () => {
    if (pending || !rows.length) return;
    const size = Number(ui('size').value), family = ui('lane').value;
    const saved = key === 'size' ? last.get(size) : key === 'lane' ? last.get(size + '/' + family) : null;
    render(saved || {memory_gb: size, lane: family, id: ui('model').value, profile: ui('mode').value});
  });
  ui('refresh').addEventListener('click', () => { if (!pending) load(true); });
  ui('copy').addEventListener('click', () => {
    if (!pending && rows.length && !ui('copy').disabled) copyText(ui('json').textContent);
  });
  ui('open').addEventListener('click', open);
  onShow('recipes', () => { if (!pending && !rows.length) load(false); });
  onHide('recipes', () => { stop(); reset(); ui('paste').value = ''; });
})();
