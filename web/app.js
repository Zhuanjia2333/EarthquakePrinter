const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

let S = null;            // 全量状态
let schema = {};         // 块结构定义
let tplList = {};        // 模板清单
let tpl = null;          // 当前编辑模板
let curKey = null;
let selIdx = -1;
let lastLog = 0;
let saveTimer = null, previewTimer = null;
let regDirty = false;
let curTab = 'monitor';

async function api(path, body) {
  const opt = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  };
  const r = await fetch(path, opt);
  const txt = await r.text();
  try { return JSON.parse(txt); } catch (e) { return { error: txt }; }
}

/* ------------------------------------------------------------ 启动 */
async function boot() {
  try {
    const [st, sc] = await Promise.all([api('/api/state'), api('/api/schema')]);
    S = st; schema = sc.blocks || {};
    bindTabs();
    bindHeader();
    bindSrcModal();
    renderSources();
    fillMonitor();
    renderRegions();
    bindRegions();
    initTemplates();
    fillPrinter();
    bindPrinter();
    bindLogs();
    pushLog({ t: new Date().toLocaleTimeString('zh-CN', { hour12: false }), lv: 'ok',
      m: '控制台已就绪。点右上角「开始监控」即开始采集，命中策略会自动打印小票。' });
    await loadTemplates();
    const h0 = (location.hash || '').replace('#', '');
    if (h0 && $('#panel-' + h0)) activateTab(h0);
    poll();
    setFoot('控制台已连接 · 服务运行中');
  } catch (e) {
    setFoot('连接后端失败：' + e.message);
  }
}

function setFoot(m) { $('#footMsg').textContent = m; }

/* ------------------------------------------------------------ 页签 */
function bindTabs() {
  $$('.tab').forEach((b) => { b.onclick = () => activateTab(b.dataset.tab); });
}

function activateTab(name) {
  const b = document.querySelector('.tab[data-tab="' + name + '"]');
  if (!b) return;
  $$('.tab').forEach((x) => x.classList.remove('active'));
  $$('.panel').forEach((x) => x.classList.remove('active'));
  b.classList.add('active');
  const p = $('#panel-' + name);
  if (p) p.classList.add('active');
  curTab = name;
  if (name === 'logs') loadEvents();
  if (name === 'template') { try { renderPaper(); } catch (e) {} }
  if (name === 'board') { try { initBoard(); } catch (e) {} }
  try { history.replaceState(null, '', '#' + name); } catch (e) {}
}

function bindHeader() {
  $('#btnStart').onclick = async () => {
    const r = await api('/api/monitor', { action: S.running ? 'stop' : 'start' });
    S.running = r.running;
    paintRun();
    setFoot(S.running ? '监控已启动，正在轮询各官方数据源…' : '监控已停止');
  };
  $('#btnTest').onclick = doTestPrint;
}

function paintRun() {
  $('#dot').classList.toggle('on', !!S.running);
  $('#stateText').textContent = S.running ? '监控中' : '已停止';
  $('#btnStart').textContent = S.running ? '停止监控' : '开始监控';
  $('#btnStart').classList.toggle('primary', !S.running);
  $('#btnStart').classList.remove('ghost');
  $('#btnStart').classList.toggle('danger', !!S.running);
}

async function doTestPrint(key) {
  // 顶栏/打印机页的「测试打印」= 用实际播报的主模板；
  // 模板页的「用此模板测试打印」才显式传入当前编辑的模板。
  const k = key || (S.templates && S.templates.main) || curKey;
  setFoot('正在发送测试小票（模板：' + (tplList[k]?.name || k) + '）…');
  const r = await api('/api/print/test', { template: k });
  setFoot(r.ok ? '测试打印成功：' + r.msg : '测试打印失败：' + r.msg);
  if (!r.ok) alert('测试打印失败\n\n' + r.msg);
}

/* ------------------------------------------------------------ 监控源 */
function renderSources() {
  const tb = $('#srcBody');
  tb.innerHTML = '';
  S.sources.forEach((s) => {
    const tr = document.createElement('tr');
    tr.innerHTML = `
      <td><label class="switch"><input type="checkbox" ${s.enabled ? 'checked' : ''} data-k="${s.key}"><span class="slider"></span></label></td>
      <td><b>${esc(s.name)}</b><div class="hint">${s.custom
        ? (s.url ? '自定义接口' : '待填 URL')
        : esc(s.country)}</div></td>
      <td><span class="badge ${s.kind}">${s.kind === 'eew' ? '预警' : '测定'}</span></td>
      <td><input type="number" min="3" step="1" value="${s.interval}" data-iv="${s.key}" style="width:64px"></td>
      <td class="pill-ok" data-st="${s.key}">${s.last_ok || '-'}</td>
      <td data-cnt="${s.key}">${s.count || 0}</td>
      <td class="err" data-err="${s.key}">${esc(s.err || '')}</td>
      <td class="rowact">${s.custom
        ? `<button class="lnk" data-edit="${s.key}">编辑</button><button class="lnk danger" data-del="${s.key}">删除</button>`
        : '<span class="dash">—</span>'}</td>`;
    tb.appendChild(tr);
  });
  tb.querySelectorAll('input[data-k]').forEach((el) => {
    el.onchange = async () => {
      await api('/api/sources', { [el.dataset.k]: { enabled: el.checked } });
      setFoot(el.checked ? '已开启数据源' : '已关闭数据源');
    };
  });
  tb.querySelectorAll('input[data-iv]').forEach((el) => {
    el.onchange = async () => {
      const v = Math.max(3, parseInt(el.value || '60', 10));
      el.value = v;
      await api('/api/sources', { [el.dataset.iv]: { interval: v } });
      setFoot('轮询间隔已更新为 ' + v + ' 秒');
    };
  });
  tb.querySelectorAll('[data-edit]').forEach((el) => {
    el.onclick = () => openSrcModal(el.dataset.edit);
  });
  tb.querySelectorAll('[data-del]').forEach((el) => {
    el.onclick = async () => {
      const key = el.dataset.del;
      if (!confirm('确定删除自定义数据源「' + key + '」？')) return;
      const r = await api('/api/sources', { _action: 'del', key });
      if (r.ok) {
        setFoot('已删除自定义源');
        await refreshSources();
      } else setFoot('删除失败：' + (r.error || ''));
    };
  });
}

async function refreshSources() {
  const st = await api('/api/state');
  if (st && st.sources) {
    S = st;
    renderSources();
  }
}

/* ------------------------------------------------------------ 自定义源弹窗 */
let editingSrc = null;

function bindSrcModal() {
  $('#btnAddSrc').onclick = () => openSrcModal(null);
  $('#srcModalClose').onclick = closeSrcModal;
  $('#srcModalCancel').onclick = closeSrcModal;
  $('#csTest').onclick = testSrc;
  $('#csSave').onclick = saveSrc;
  $('#srcModal').onclick = (e) => { if (e.target.id === 'srcModal') closeSrcModal(); };
}

function srcFormValues() {
  const v = (id) => $(id).value.trim();
  return {
    name: v('#csName') || '自定义接口源',
    url: v('#csUrl'),
    list_path: v('#csPath'),
    interval: Math.max(5, parseInt($('#csInterval').value || '60', 10)),
    kind: 'quake',
    enabled: $('#csEnabled').checked,
    map: {
      id: v('#csId') || 'id', time: v('#csT') || 'time',
      lat: v('#csLat') || 'lat', lon: v('#csLon') || 'lon',
      depth: v('#csDep') || 'depth', mag: v('#csMag') || 'mag',
      place: v('#csPlace') || 'place', rev: v('#csRev') || 'rev',
    },
  };
}

function fillSrcForm(s) {
  const mp = (s && s.map) || {};
  $('#csName').value = (s && s.name) || '';
  $('#csInterval').value = (s && s.interval) || 60;
  $('#csUrl').value = (s && s.url) || '';
  $('#csPath').value = (s && s.list_path) || '';
  $('#csT').value = mp.time || 'time';
  $('#csLat').value = mp.lat || 'lat';
  $('#csLon').value = mp.lon || 'lon';
  $('#csMag').value = mp.mag || 'mag';
  $('#csDep').value = mp.depth || 'depth';
  $('#csPlace').value = mp.place || 'place';
  $('#csId').value = mp.id || 'id';
  $('#csRev').value = mp.rev || 'rev';
  $('#csEnabled').checked = s ? !!s.enabled : true;
  $('#csTestOut').hidden = true;
}

function openSrcModal(key) {
  editingSrc = key || null;
  const s = key ? (S.sources.find((x) => x.key === key) || {}) : null;
  $('#srcModalTitle').textContent = key ? '编辑自定义数据源' : '添加自定义数据源';
  fillSrcForm(s);
  $('#srcModal').hidden = false;
  setTimeout(() => $('#csUrl').focus(), 60);
}
function closeSrcModal() {
  $('#srcModal').hidden = true;
  editingSrc = null;
}
async function testSrc() {
  const out = $('#csTestOut');
  const cfg = srcFormValues();
  if (!cfg.url) {
    out.hidden = false;
    out.className = 'testout bad';
    out.textContent = '请先填写接口 URL';
    return;
  }
  out.hidden = false;
  out.className = 'testout';
  out.textContent = '抓取中…';
  const r = await api('/api/sources/test', { config: cfg });
  if (!r.ok) {
    out.className = 'testout bad';
    out.textContent = '失败：' + (r.error || '未知错误');
    return;
  }
  if (!r.count) {
    out.className = 'testout bad';
    out.textContent = '接口通了（' + r.ms + 'ms），但解析出 0 条。检查「列表所在路径」与字段映射。';
    return;
  }
  out.className = 'testout good';
  out.innerHTML = `成功解析 <b>${r.count}</b> 条（${r.ms}ms）<br>` +
    r.sample.slice(0, 4).map((x) =>
      `· ${esc(x.place || '(无地名)')} M${x.mag == null ? '—' : x.mag} ` +
      `${x.lat},${x.lon} ${esc(x.time)}`).join('<br>');
}
async function saveSrc() {
  const cfg = srcFormValues();
  if (!cfg.url) { setFoot('请填写接口 URL'); return; }
  let r;
  if (editingSrc) {
    r = await api('/api/sources', { [editingSrc]: cfg });
    if (r.ok) setFoot('已更新自定义源');
  } else {
    r = await api('/api/sources', { _action: 'add', config: cfg });
    if (r.ok) setFoot('已添加自定义源：' + cfg.name);
  }
  if (!r.ok) { setFoot('保存失败：' + (r.error || '')); return; }
  closeSrcModal();
  await refreshSources();
}

/* ------------------------------------------------------------ 播报策略 */
function fillMonitor() {
  const m = S.monitor;
  $('#min_mag').value = m.min_mag;
  $('#key_min_mag').value = m.key_min_mag;
  $('#global_min_mag').value = m.global_min_mag;
  $('#max_age_minutes').value = m.max_age_minutes;
  $('#fresh_minutes').value = m.fresh_minutes == null ? 20 : m.fresh_minutes;
  $('#eew_fresh_minutes').value = m.eew_fresh_minutes == null ? 10 : m.eew_fresh_minutes;
  $('#batch_max').value = m.batch_max == null ? 3 : m.batch_max;
  $('#baseline_minutes').value = m.baseline_minutes;
  $('#max_print_per_minute').value = m.max_print_per_minute;
  $('#reprint_on_revision').checked = !!m.reprint_on_revision;
  $('#reprint_cooldown_minutes').value = m.reprint_cooldown_minutes == null ? 5 : m.reprint_cooldown_minutes;
  $('#dedup_cross_source').checked = m.dedup_cross_source !== false;
  $('#eew_ignore_mag').checked = !!m.eew_ignore_mag;
  $('#eew_min_scale').value = String(m.eew_min_scale || 30);
  $('#quiet_enabled').checked = !!m.quiet_enabled;
  $('#quiet_start').value = m.quiet_start || '23:00';
  $('#quiet_end').value = m.quiet_end || '07:00';
  $('#sound').checked = !!m.sound;
  $('#_autostart').checked = !!(S.web && S.web.autostart);
  $('#btnSaveMonitor').onclick = saveMonitor;
}
async function saveMonitor() {
  const num = (id) => parseFloat($(id).value) || 0;
  const body = {
    min_mag: num('#min_mag'), key_min_mag: num('#key_min_mag'),
    global_min_mag: num('#global_min_mag'),
    max_age_minutes: parseInt($('#max_age_minutes').value || '180', 10),
    fresh_minutes: parseInt($('#fresh_minutes').value || '0', 10),
    eew_fresh_minutes: parseInt($('#eew_fresh_minutes').value || '0', 10),
    batch_max: parseInt($('#batch_max').value || '0', 10),
    baseline_minutes: parseInt($('#baseline_minutes').value || '10', 10),
    max_print_per_minute: parseInt($('#max_print_per_minute').value || '4', 10),
    reprint_on_revision: $('#reprint_on_revision').checked,
    reprint_cooldown_minutes: parseInt($('#reprint_cooldown_minutes').value || '5', 10),
    dedup_cross_source: $('#dedup_cross_source').checked,
    eew_ignore_mag: $('#eew_ignore_mag').checked,
    eew_min_scale: parseInt($('#eew_min_scale').value || '30', 10),
    quiet_enabled: $('#quiet_enabled').checked,
    quiet_start: $('#quiet_start').value || '23:00',
    quiet_end: $('#quiet_end').value || '07:00',
    sound: $('#sound').checked,
    _autostart: $('#_autostart').checked,
  };
  const r = await api('/api/monitor/config', body);
  if (r.ok) { S.monitor = r.monitor; setFoot('播报策略已保存并生效'); }
  else setFoot('保存失败');
}

/* ------------------------------------------------------------ 地区 */
function renderRegions() {
  const area = $('#regionArea');
  const q = ($('#regSearch').value || '').trim().toLowerCase();
  area.innerHTML = '';
  const groups = {};
  S.regions.forEach((r) => { (groups[r.cat] = groups[r.cat] || []).push(r); });
  Object.keys(groups).forEach((cat) => {
    let list = groups[cat];
    if (q) list = list.filter((r) => r.zh.toLowerCase().includes(q) || (r.en || '').toLowerCase().includes(q));
    if (!list.length) return;
    const h = document.createElement('div');
    h.className = 'regcat';
    h.innerHTML = esc(cat) + `<span>${list.length} 个</span>`;
    area.appendChild(h);
    const box = document.createElement('div');
    box.className = 'chips';
    list.forEach((r) => {
      const c = document.createElement('div');
      c.className = 'chip' + (r.sel ? ' on' : '');
      c.dataset.k = r.key;
      c.innerHTML = `<span class="box"></span><span class="name" title="${esc(r.en)}">${esc(r.zh)}</span>` +
        (r.global ? '' : `<span class="star ${r.star ? 'on' : ''}" data-star="${esc(r.key)}" title="重点地区（震级门槛更低）">★</span>`);
      c.onclick = (e) => {
        if (e.target.dataset.star) {
          e.stopPropagation();
          r.star = !r.star;
          e.target.classList.toggle('on', r.star);
        } else {
          r.sel = !r.sel;
          if (!r.sel) r.star = false;
          c.classList.toggle('on', r.sel);
          const st = c.querySelector('.star');
          if (st) st.classList.toggle('on', !!r.star);
        }
        regDirty = true;
        updateRegCount();
      };
      box.appendChild(c);
    });
    area.appendChild(box);
  });
  updateRegCount();
}
function updateRegCount() {
  const n = S.regions.filter((r) => r.sel).length;
  const k = S.regions.filter((r) => r.sel && r.star).length;
  $('#regCount').textContent = `已选 ${n} 个地区，其中重点 ${k} 个` + (regDirty ? '（未保存）' : '');
}
function bindRegions() {
  $('#regSearch').oninput = renderRegions;
  $('#regAll').onclick = () => { S.regions.forEach((r) => { r.sel = true; }); regDirty = true; renderRegions(); };
  $('#regNone').onclick = () => { S.regions.forEach((r) => { r.sel = false; r.star = false; }); regDirty = true; renderRegions(); };
  $('#regCn').onclick = () => {
    const allCn = S.regions.filter((r) => r.cat === '中国').every((r) => r.sel);
    S.regions.forEach((r) => { if (r.cat === '中国') r.sel = !allCn; });
    regDirty = true; renderRegions();
  };
  $('#regSave').onclick = async () => {
    const sel = S.regions.filter((r) => r.sel).map((r) => r.key);
    const key = S.regions.filter((r) => r.sel && r.star).map((r) => r.key);
    const r = await api('/api/regions', { selected: sel, key });
    if (r.ok) {
      regDirty = false;
      setFoot(`已保存 ${sel.length} 个关注地区，其中重点 ${key.length} 个`);
      updateRegCount();
    } else setFoot('地区保存失败');
  };
}

/* ------------------------------------------------------------ 模板 */
async function loadTemplates() {
  const r = await api('/api/templates');
  tplList = r.items || {};
  S.templates = r.current || S.templates;
  fillTplSelects();
  // 打开页面就停在真正在用的主模板上，避免「预览/测试的不是实际播报的那张」
  const first = (S.templates && S.templates.main) || Object.keys(tplList)[0];
  if (first && tplList[first]) await selectTemplate(first);
}

function fillTplSelects() {
  const opts = Object.keys(tplList).map((k) => `<option value="${k}">${esc(tplList[k].name || k)}</option>`).join('');
  $('#tplSelect').innerHTML = opts;
  $('#tplMain').innerHTML = opts;
  $('#tplEew').innerHTML = opts;
  if (S.templates) { $('#tplMain').value = S.templates.main || ''; $('#tplEew').value = S.templates.eew || ''; }
  $('#newBlockType').innerHTML = Object.keys(schema).map((k) => `<option value="${k}">${esc(k)} · ${esc(schema[k].label)}</option>`).join('');
}

async function selectTemplate(key) {
  if (!key) return;
  const t = await api('/api/template/' + encodeURIComponent(key));
  tpl = t; curKey = key; selIdx = (t.blocks || []).length ? 0 : -1;
  $('#tplSelect').value = key;
  renderBlocks();
  renderBlockForm();
  requestPreview();
}

function renderBlocks() {
  const ul = $('#blockList');
  ul.innerHTML = '';
  (tpl.blocks || []).forEach((b, i) => {
    const li = document.createElement('li');
    if (i === selIdx) li.classList.add('sel');
    const brief = String(b.text ?? b.items ?? b.data ?? b.style ?? '').replace(/\n/g, ' / ').slice(0, 46);
    li.innerHTML = `<span class="idx">${i + 1}</span><span class="bt">${esc(schema[b.type]?.label || b.type)}</span><span class="bb">${esc(brief)}</span>`;
    li.onclick = () => { selIdx = i; renderBlocks(); renderBlockForm(); };
    ul.appendChild(li);
  });
  $('#blockTitle').textContent = selIdx >= 0 ? `#${selIdx + 1}` : '';
}

const VARS = ['mag', 'mag_label', 'stars', 'place', 'place_en', 'region', 'depth', 'time', 'hm',
  'date', 'weekday', 'coord', 'lat', 'lon', 'source', 'cat', 'intensity', 'tsunami', 'url',
  'print_time', 'headline', 'kind_text', 'bar', 'seq', 'uid', 'rev'];

function renderBlockForm() {
  const box = $('#blockForm');
  const varbox = $('#varBox');
  varbox.innerHTML = '可用变量：' + VARS.map((v) => `<b>{{${v}}}</b>`).join('、');
  if (!tpl || selIdx < 0 || !tpl.blocks[selIdx]) { box.innerHTML = '<div class="empty">在左侧选择一个积木块</div>'; return; }
  const b = tpl.blocks[selIdx];
  const spec = schema[b.type];
  if (!spec) { box.innerHTML = '<div class="empty">未知块类型</div>'; return; }
  box.innerHTML = '';
  spec.fields.forEach((f) => {
    const [name, label, kind] = f;
    const rest = f.slice(3);
    let def = rest.length ? (kind === 'choice' ? rest[1] : rest[0]) : '';
    const val = (b[name] !== undefined && b[name] !== '') ? b[name] : def;
    const wrap = document.createElement('label');
    wrap.textContent = label;
    let el;
    if (kind === 'bool') {
      el = document.createElement('input'); el.type = 'checkbox'; el.checked = !!val;
      wrap.classList.add('chk'); wrap.textContent = ''; wrap.appendChild(el);
      const s = document.createElement('span'); s.textContent = label; wrap.appendChild(s);
    } else if (kind === 'choice') {
      el = document.createElement('select');
      el.innerHTML = rest[0].map((o) => `<option ${o === val ? 'selected' : ''}>${o}</option>`).join('');
    } else if (kind === 'int') {
      el = document.createElement('input'); el.type = 'number'; el.value = val;
    } else if (kind === 'multiline') {
      el = document.createElement('textarea');
      el.rows = 5; el.value = val; el.style.width = '100%';
      el.style.font = '12px Consolas,monospace'; el.style.padding = '6px';
      el.style.border = '1px solid var(--line)'; el.style.borderRadius = '7px';
    } else {
      el = document.createElement('input'); el.type = 'text'; el.value = val;
    }
    el.dataset.field = name;
    el.oninput = el.onchange = () => {
      let v = el.type === 'checkbox' ? el.checked : el.value;
      if (kind === 'int') v = parseInt(v || '0', 10);
      b[name] = v;
      renderBlocks();
      scheduleSave();
      requestPreview();
    };
    if (kind !== 'bool') wrap.appendChild(el);
    box.appendChild(wrap);
  });
  const del = document.createElement('div');
  del.className = 'hint';
  del.style.marginTop = '10px';
  del.textContent = '修改即时预览并自动保存';
  box.appendChild(del);
}

function scheduleSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(async () => {
    await api('/api/template/save', { key: curKey, template: tpl });
    tplList[curKey] = { name: tpl.name || curKey };
    setFoot('模板已自动保存：' + curKey);
  }, 900);
}

function requestPreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(doPreview, 260);
}

async function doPreview() {
  if (!tpl) return;
  const kind = $('#previewKind').value;
  const r = await api('/api/preview', { template: tpl, kind });
  if (r.ok) renderPaper(r.items);
  $('#paper').dataset.plain = r.plain || '';
}

function renderPaper(items) {
  const paper = $('#paper');
  paper.innerHTML = '';
  (items || []).forEach((it) => {
    if (it.t === 'text') {
      (it.lines || ['']).forEach((ln) => {
        const d = document.createElement('div');
        let cls = 'ln';
        if (it.align === 'center') cls += ' c';
        if (it.align === 'right') cls += ' r';
        if (it.bold) cls += ' b';
        if (it.inv) cls += ' inv';
        if (it.u) cls += ' u';
        d.className = cls;
        d.style.fontSize = (12 * (it.h || 1)) + 'px';
        if ((it.w || 1) !== (it.h || 1)) {
          d.style.transform = 'scaleX(' + ((it.w || 1) / (it.h || 1)) + ')';
          d.style.transformOrigin = it.align === 'center' ? 'center' : (it.align === 'right' ? 'right' : 'left');
        }
        d.textContent = ln === '' ? ' ' : ln;
        paper.appendChild(d);
      });
    } else if (it.t === 'div') {
      const d = document.createElement('div');
      d.className = 'div';
      const ch = it.style === 'solid' ? '=' : (it.style === 'star' ? '*' : '-');
      d.textContent = ch.repeat(it.n || 48);
      d.style.fontSize = '11px';
      paper.appendChild(d);
    } else if (it.t === 'feed') {
      const d = document.createElement('div');
      d.style.height = (12 * (it.n || 1)) + 'px';
      paper.appendChild(d);
    } else if (it.t === 'qr') {
      const d = document.createElement('div');
      d.className = 'qrbox';
      d.innerHTML = `<div class="q"><span>二维码</span></div>`;
      paper.appendChild(d);
    } else if (it.t === 'bar') {
      const d = document.createElement('div');
      d.className = 'barbox';
      d.textContent = '▌▎▌▌▎▌▎▌▌▎▌▎▌▌▎▌▎▌ ' + it.v;
      paper.appendChild(d);
    } else if (it.t === 'cut') {
      const d = document.createElement('div');
      d.className = 'cutline';
      d.textContent = '✂ 切纸';
      paper.appendChild(d);
    }
  });
}

function bindTplButtons() {
  $('#tplSelect').onchange = (e) => selectTemplate(e.target.value);
  $('#previewKind').onchange = doPreview;
  $('#blockAdd').onclick = () => {
    const t = $('#newBlockType').value;
    const b = { type: t };
    (schema[t].fields || []).forEach((f) => { b[f[0]] = f[f.length - 1]; });
    if (t === 'kv') b.items = '发震时刻|{{time}}\n参考位置|{{place}}';
    tpl.blocks.push(b);
    selIdx = tpl.blocks.length - 1;
    renderBlocks(); renderBlockForm(); scheduleSave(); requestPreview();
  };
  $('#blockDel').onclick = () => {
    if (selIdx < 0) return;
    tpl.blocks.splice(selIdx, 1);
    selIdx = Math.min(selIdx, tpl.blocks.length - 1);
    renderBlocks(); renderBlockForm(); scheduleSave(); requestPreview();
  };
  $('#blockUp').onclick = () => moveBlock(-1);
  $('#blockDown').onclick = () => moveBlock(1);
  $('#tplNew').onclick = () => {
    const id = prompt('新建模板标识（字母/数字/下划线）', 'my_template');
    if (!id) return;
    const name = prompt('模板名称', '我的播报模板') || id;
    const t = JSON.parse(JSON.stringify(tpl || { blocks: [] }));
    t.name = name;
    api('/api/template/save', { key: id, template: t }).then(() => { tplList[id] = { name }; fillTplSelects(); selectTemplate(id); });
  };
  $('#tplCopy').onclick = () => {
    let id = curKey + '_copy', i = 2;
    while (tplList[id]) { id = curKey + '_copy' + i++; }
    const t = JSON.parse(JSON.stringify(tpl));
    t.name = (tpl.name || curKey) + ' 副本';
    api('/api/template/save', { key: id, template: t }).then(() => { tplList[id] = { name: t.name }; fillTplSelects(); selectTemplate(id); });
  };
  $('#tplDel').onclick = async () => {
    if (!confirm('删除模板「' + (tplList[curKey]?.name || curKey) + '」？')) return;
    const r = await api('/api/template/delete', { key: curKey });
    if (!r.ok) return alert(r.msg);
    await loadTemplates();
  };
  $('#tplDefault').onclick = async () => {
    const r = await api('/api/templates/default', { main: $('#tplMain').value, eew: $('#tplEew').value });
    if (r.ok) { S.templates = r.current; setFoot('默认模板已更新'); }
  };
  $('#btnPrintThis').onclick = () => doTestPrint(curKey);
  $('#btnExportTxt').onclick = () => {
    const plain = $('#paper').dataset.plain || '';
    const blob = new Blob([plain], { type: 'text/plain;charset=utf-8' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'receipt_preview.txt';
    a.click();
  };
}
function moveBlock(d) {
  if (selIdx < 0) return;
  const j = selIdx + d;
  if (j < 0 || j >= tpl.blocks.length) return;
  [tpl.blocks[selIdx], tpl.blocks[j]] = [tpl.blocks[j], tpl.blocks[selIdx]];
  selIdx = j;
  renderBlocks(); renderBlockForm(); scheduleSave(); requestPreview();
}

function initTemplates() {
  bindTplButtons();
}

/* ------------------------------------------------------------ 打印机 */
function fillPrinter() {
  const p = S.printer;
  $$('input[name=mode]').forEach((r) => { r.checked = (r.value === p.mode); });
  $('#p_ip').value = p.ip || '';
  $('#p_port').value = p.port || 9100;
  $('#p_serial').value = p.serial || '';
  $('#p_baud').value = p.baud || 9600;
  $('#p_paper').value = String(p.paper_mm || 80);
  $('#p_charset').value = p.charset || 'gb18030';
  $('#p_cut').checked = !!p.cut;
  $('#p_beep').checked = !!p.beep;
  $('#prnNow').textContent = S.printer_status || '';
  refreshPrinters();
}

async function refreshPrinters() {
  const r = await api('/api/printers');
  const sel = $('#p_name');
  const cur = S.printer.name || '';
  sel.innerHTML = (r.items || []).map((n) => `<option>${esc(n)}</option>`).join('');
  if (cur && (r.items || []).includes(cur)) sel.value = cur;
}

function bindPrinter() {
  $('#prnRefresh').onclick = refreshPrinters;
  $('#prnSave').onclick = savePrinter;
  $('#prnProbe').onclick = async () => {
    await savePrinter(true);
    const r = await api('/api/printer/probe', {});
    alert(r.msg || (r.ok ? '正常' : '连接失败'));
    setFoot(r.msg || '');
  };
  $('#prnTest').onclick = doTestPrint;
}

async function savePrinter(silent) {
  const mode = $$('input[name=mode]').find((r) => r.checked)?.value || 'tcp';
  const body = {
    mode,
    ip: $('#p_ip').value.trim(),
    port: parseInt($('#p_port').value || '9100', 10),
    name: $('#p_name').value,
    serial: $('#p_serial').value.trim(),
    baud: parseInt($('#p_baud').value || '9600', 10),
    paper_mm: parseFloat($('#p_paper').value || '80'),
    charset: $('#p_charset').value,
    cut: $('#p_cut').checked,
    beep: $('#p_beep').checked,
  };
  const r = await api('/api/printer/config', body);
  if (r.ok) {
    S.printer = r.printer;
    $('#prnNow').textContent = r.status;
    $('#prnStatus').textContent = r.status;
    if (!silent) setFoot('打印机设置已保存 · ' + r.status);
    requestPreview();
  } else setFoot('打印机设置保存失败');
}

/* ------------------------------------------------------------ 日志 */
function bindLogs() {
  $('#evRefresh').onclick = loadEvents;
  $('#evFilter').oninput = () => paintEvents();
  $('#logClear').onclick = () => { $('#logBox').innerHTML = ''; };
  $('#btnOpenDir').onclick = () => alert('程序目录：' + (S.base || '程序根目录') + '\n配置：config.json\n模板：templates\\\n字节流：printouts\\');
}

let eventsCache = [];
let evSeen = null;          // 已知 uid 集合，用来判断哪些是刚抓到的新事件
let evSig = '';             // 事件指纹（总数|x 已打印），变化才重绘

async function loadEvents() {
  const tb = $('#evBody');
  const wrap = tb.closest('.tablewrap');
  const keepTop = wrap ? wrap.scrollTop : 0;
  const r = await api('/api/events?limit=400');
  const items = r.items || [];
  let fresh = new Set();
  if (evSeen) items.forEach((e) => { if (!evSeen.has(e.uid)) fresh.add(e.uid); });
  evSeen = new Set(items.map((e) => e.uid));
  eventsCache = items;
  paintEvents(fresh);
  if (wrap) wrap.scrollTop = keepTop;
  const st = $('#evStamp');
  if (st) st.textContent = '已同步 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false }) + ' · 自动刷新';
  if (fresh.size) setTimeout(() => {
    tb.querySelectorAll('tr.fresh').forEach((tr) => tr.classList.remove('fresh'));
  }, 4000);
}
function paintEvents(fresh) {
  const q = ($('#evFilter').value || '').trim().toLowerCase();
  const tb = $('#evBody');
  tb.innerHTML = '';
  eventsCache.filter((e) => !q || (e.place || '').toLowerCase().includes(q) || (e.region || '').toLowerCase().includes(q))
    .forEach((e) => {
      const tr = document.createElement('tr');
      if (fresh && fresh.has(e.uid)) tr.className = 'fresh';
      tr.innerHTML = `<td>${esc(e.time)}</td>
        <td><b>${e.mag == null ? '-' : 'M' + Number(e.mag).toFixed(1)}</b></td>
        <td>${esc(e.region)}</td>
        <td title="${esc(e.place)}">${esc(e.place)}</td>
        <td>${esc(e.source)}</td>
        <td>${e.kind === 'eew' ? '<span class="badge eew">预警</span>' : ''}
            <span class="${e.printed ? 'pill-ok' : 'pill-no'}">${e.printed ? '已打印' : '未播报'}</span></td>
        <td><button class="btn tiny" data-p="${esc(e.uid)}">补打</button></td>`;
      tb.appendChild(tr);
    });
  tb.querySelectorAll('button[data-p]').forEach((b) => {
    b.onclick = async () => {
      const r = await api('/api/events/' + encodeURIComponent(b.dataset.p) + '/print', {});
      setFoot(r.ok ? '补打已发送' : '补打失败：' + r.msg);
      setTimeout(loadEvents, 800);
    };
  });
}

function pushLog(l) {
  const box = $('#logBox');
  const near = box.scrollTop + box.clientHeight >= box.scrollHeight - 40;
  const d = document.createElement('span');
  d.className = 'l ' + (l.lv || 'log');
  const full = String(l.m == null ? '' : l.m)
    .replace('已提交到驱动打印：', '已出票 · ');
  const short = full.length > 88 ? full.slice(0, 88) + '…' : full;
  d.title = full;
  d.innerHTML = `<span class="t">${l.t}</span>${esc(short)}`;
  box.appendChild(d);
  while (box.childElementCount > 400) box.removeChild(box.firstChild);
  if (near) box.scrollTop = box.scrollHeight;
}

/* ------------------------------------------------------------ 轮询 */
async function poll() {
  try {
    const p = await api('/api/pulse?since=' + lastLog);
    if (p.error) throw new Error(p.error);
    S.running = p.running;
    paintRun();
    $('#today').textContent = '今日 ' + p.today + ' 张';
    $('#prnStatus').textContent = p.printer;
    (p.logs || []).forEach((l) => { pushLog(l); lastLog = Math.max(lastLog, l.n); });
    if (p.total && p.total < lastLog) lastLog = 0;
    // 事件表自动跟随：只有真正有了新事件/新出票才重绘，避免无意义闪动
    const sig = (p.ev_total || 0) + '|' + (p.ev_printed || 0);
    if (sig !== evSig) {
      evSig = sig;
      if (curTab === 'logs') loadEvents();
    }
    if (p.sources) {
      Object.keys(p.sources).forEach((k) => {
        const st = p.sources[k];
        const el = document.querySelector(`[data-st="${k}"]`);
        if (el) el.textContent = st.last_ok || '-';
        const ce = document.querySelector(`[data-cnt="${k}"]`);
        if (ce) ce.textContent = st.count || 0;
        const ee = document.querySelector(`[data-err="${k}"]`);
        if (ee) ee.textContent = st.last_err || '';
      });
    }
  } catch (e) { /* 忽略瞬时错误 */ }
  setTimeout(poll, 2000);
}

function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ------------------------------------------------------------ 全球看板 */
const B = {
  rings: null, items: [], hours: 24, minmag: 0,
  dpr: 1, w: 0, h: 0, base: null, ctx: null,
  k: 1, tx: 0, ty: 0, hover: null, sel: null,
  hidden: {}, tick: 0, timer: 0, loading: false,
};
const SRC_SHORT = {
  '中国地震台网 CENC': 'CENC',
  '美国 USGS': 'USGS',
  '欧洲 EMSC': 'EMSC',
  '日本气象厅 JMA': 'JMA',
  '印尼 BMKG': 'BMKG',
  '新西兰 GeoNet': 'GeoNet',
  '土耳其 AFAD': 'AFAD',
  '意大利 INGV': 'INGV',
  '德国 GFZ GEOFON': 'GFZ',
  '日本紧急地震速报 EEW（转播）': 'EEW 日本',
};
const ZMIN = 1, ZMAX = 12;

function shortSrc(n) {
  if (SRC_SHORT[n]) return SRC_SHORT[n];
  return n && n.length > 10 ? n.slice(0, 10) + '…' : (n || '未知');
}
function clampLat(v) { return Math.max(-90, Math.min(90, v)); }
function magColor(m) {
  if (m == null) return '#7f96b3';
  if (m < 3) return '#2fe6c8';
  if (m < 5) return '#ffd95e';
  if (m < 6) return '#ff9f43';
  return '#ff4d5e';
}
function hexA(hex, a) {
  const n = parseInt(hex.slice(1), 16);
  return `rgba(${(n >> 16) & 255},${(n >> 8) & 255},${n & 255},${a})`;
}

let _vw = { s: 1, ox: 0, oy: 0 };
function refreshView() {
  const w = B.w || 1000, h = B.h || 600;
  let s = w / 360;
  const mapH = 180 * s;
  if (mapH <= h) _vw = { s, ox: 0, oy: (h - mapH) / 2 };
  else { s = h / 180; _vw = { s, ox: (w - 360 * s) / 2, oy: 0 }; }
}
function baseX(lon) { return _vw.ox + (lon + 180) * _vw.s; }
function baseY(lat) { return _vw.oy + (90 - clampLat(lat)) * _vw.s; }
function sx(x) { return x * B.k + B.tx; }
function sy(y) { return y * B.k + B.ty; }
function pt(it) { return { x: sx(baseX(it.lon)), y: sy(baseY(it.lat)) }; }

function loadHidden() {
  try {
    const raw = localStorage.getItem('eqBoardHidden');
    B.hidden = raw ? JSON.parse(raw) : {};
  } catch (e) { B.hidden = {}; }
}
function saveHidden() {
  try { localStorage.setItem('eqBoardHidden', JSON.stringify(B.hidden)); } catch (e) { }
}

async function initBoard() {
  if (B.rings === null) {
    loadHidden();
    try {
      const res = await fetch('/static/world.json', { cache: 'no-store' });
      B.rings = (await res.json()).rings || [];
    } catch (e) { B.rings = []; }
    bindBoard();
    window.addEventListener('resize', () => { if (curTab === 'board') resizeBoard(); });
  }
  resizeBoard();
  if (!B.items.length) await loadBoard(true);
  if (!B.timer) {
    B.timer = setInterval(() => {
      if (curTab === 'board' && !document.hidden) loadBoard(false);
    }, 20000);
  }
  if (!B.tick) B.tick = setTimeout(boardTick, 60);
}

function bindBoard() {
  $$('#bRange button').forEach((b) => {
    b.onclick = () => {
      $$('#bRange button').forEach((x) => x.classList.remove('on'));
      b.classList.add('on');
      B.hours = Number(b.dataset.h);
      loadBoard(false);
    };
  });
  const mag = $('#bMag');
  if (mag) {
    mag.oninput = () => {
      B.minmag = Number(mag.value);
      $('#bMagVal').textContent = 'M' + B.minmag.toFixed(B.minmag % 1 ? 1 : 0);
      const v = visibleItems();
      paintSide(v);
      drawBoard();
    };
  }
  $('#bRefresh').onclick = () => loadBoard(true);
  $('#bZoomIn').onclick = () => zoomAt(B.w / 2, B.h / 2, 1.4);
  $('#bZoomOut').onclick = () => zoomAt(B.w / 2, B.h / 2, 1 / 1.4);
  $('#bReset').onclick = () => resetView();
  $('#bSrcBar').onclick = (e) => {
    const el = e.target.closest('[data-k]');
    if (!el) return;
    const k = el.dataset.k;
    if (k === '__all__') {
      B.hidden = {};
    } else if (B.hidden[k]) {
      delete B.hidden[k];
    } else {
      B.hidden[k] = 1;
    }
    saveHidden();
    renderSrcBar();
    paintSide(visibleItems());
    drawBoard();
  };
  bindBoardHover();
}

function resizeBoard() {
  const cv = $('#bCanvas');
  if (!cv) return;
  const box = cv.parentElement;
  B.dpr = Math.max(1, Math.min(2.5, window.devicePixelRatio || 1));
  B.w = Math.max(320, Math.round(box.clientWidth));
  B.h = Math.max(200, Math.round(box.clientHeight));
  cv.width = Math.round(B.w * B.dpr);
  cv.height = Math.round(B.h * B.dpr);
  B.ctx = cv.getContext('2d');
  refreshView();
  buildBase();
  drawBoard();
}

function buildBase() {
  const c = document.createElement('canvas');
  c.width = Math.round(B.w * B.dpr);
  c.height = Math.round(B.h * B.dpr);
  const g = c.getContext('2d');
  g.setTransform(B.dpr, 0, 0, B.dpr, 0, 0);
  const w = B.w, h = B.h;

  const grad = g.createLinearGradient(0, 0, 0, h);
  grad.addColorStop(0, '#0b1a2e');
  grad.addColorStop(0.6, '#071120');
  grad.addColorStop(1, '#050c16');
  g.fillStyle = grad;
  g.fillRect(0, 0, w, h);

  let prevLon = null;
  g.beginPath();
  (B.rings || []).forEach((ring) => {
    prevLon = null;
    ring.forEach(([lon, lat], i) => {
      const x = baseX(lon), y = baseY(lat);
      if (i === 0 || (prevLon !== null && Math.abs(lon - prevLon) > 180)) g.moveTo(x, y);
      else g.lineTo(x, y);
      prevLon = lon;
    });
  });
  g.fillStyle = 'rgba(26,44,66,.95)';
  g.fill();
  g.shadowColor = 'rgba(60,120,190,.55)';
  g.shadowBlur = 7;
  g.strokeStyle = 'rgba(96,158,214,.30)';
  g.lineWidth = 0.8;
  g.stroke();
  g.shadowBlur = 0;
  B.base = c;
}

function drawGrid(g) {
  const w = B.w, h = B.h;
  g.strokeStyle = 'rgba(96,150,210,.09)';
  g.lineWidth = 1;
  for (let lon = -180; lon <= 180; lon += 30) {
    const x = sx(baseX(lon));
    if (x < -1 || x > w + 1) continue;
    g.beginPath(); g.moveTo(x, 0); g.lineTo(x, h); g.stroke();
  }
  for (let lat = -60; lat <= 60; lat += 30) {
    const y = sy(baseY(lat));
    if (y < -1 || y > h + 1) continue;
    g.beginPath(); g.moveTo(0, y); g.lineTo(w, y); g.stroke();
  }
  g.strokeStyle = 'rgba(130,190,255,.18)';
  const eq = sy(baseY(0));
  if (eq > 0 && eq < h) { g.beginPath(); g.moveTo(0, eq); g.lineTo(w, eq); g.stroke(); }
}

function drawBoard() {
  if (!B.ctx) return;
  const g = B.ctx, w = B.w, h = B.h;
  refreshView();
  g.setTransform(B.dpr, 0, 0, B.dpr, 0, 0);
  g.clearRect(0, 0, w, h);

  const bg = g.createLinearGradient(0, 0, 0, h);
  bg.addColorStop(0, '#0b1a2e');
  bg.addColorStop(1, '#050c16');
  g.fillStyle = bg;
  g.fillRect(0, 0, w, h);

  if (B.base) {
    g.save();
    g.setTransform(B.dpr * B.k, 0, 0, B.dpr * B.k, B.dpr * B.tx, B.dpr * B.ty);
    g.drawImage(B.base, 0, 0, w, h);
    g.restore();
    g.setTransform(B.dpr, 0, 0, B.dpr, 0, 0);
  }
  drawGrid(g);

  const now = Date.now() / 1000;
  const items = visibleItems();
  for (let i = items.length - 1; i >= 0; i--) {
    const it = items[i];
    if (it.lat == null) continue;
    const { x, y } = pt(it);
    if (x < -30 || x > w + 30 || y < -30 || y > h + 30) continue;
    const m = it.mag == null ? 0 : it.mag;
    const r = 2.2 + m * 1.7;
    const col = magColor(it.mag);

    const rg = g.createRadialGradient(x, y, 0, x, y, r * 3.1);
    rg.addColorStop(0, hexA(col, 0.55));
    rg.addColorStop(0.45, hexA(col, 0.14));
    rg.addColorStop(1, hexA(col, 0));
    g.fillStyle = rg;
    g.beginPath(); g.arc(x, y, r * 3.1, 0, 6.2832); g.fill();

    g.fillStyle = hexA(col, 0.96);
    g.beginPath(); g.arc(x, y, r, 0, 6.2832); g.fill();

    if ((it.age || 0) < 620) {
      const p = (now % 2.4) / 2.4;
      g.strokeStyle = hexA(col, 0.5 * (1 - p));
      g.lineWidth = 1.5;
      g.beginPath(); g.arc(x, y, r + p * 15, 0, 6.2832); g.stroke();
    }
    if (it.kind === 'eew') {
      g.strokeStyle = 'rgba(255,90,100,.85)';
      g.lineWidth = 1.3;
      g.beginPath(); g.arc(x, y, r + 3.5, 0, 6.2832); g.stroke();
    }
    if ((B.hover && B.hover.uid === it.uid) || (B.sel && B.sel.uid === it.uid)) {
      g.strokeStyle = '#fff';
      g.lineWidth = 1.4;
      g.beginPath(); g.arc(x, y, r + 6, 0, 6.2832); g.stroke();
      if (B.sel && B.sel.uid === it.uid) {
        g.strokeStyle = 'rgba(255,255,255,.35)';
        g.lineWidth = 1;
        g.beginPath();
        g.moveTo(x - r - 16, y); g.lineTo(x - r - 8, y);
        g.moveTo(x + r + 8, y); g.lineTo(x + r + 16, y);
        g.moveTo(x, y - r - 16); g.lineTo(x, y - r - 8);
        g.moveTo(x, y + r + 8); g.lineTo(x, y + r + 16);
        g.stroke();
      }
    }
  }
}

function boardTick() {
  if (curTab !== 'board') { B.tick = 0; return; }
  drawBoard();
  const fresh = visibleItems().some((i) => (i.age || 0) < 620);
  B.tick = setTimeout(boardTick, fresh ? 60 : 1800);
}

function clampPan() {
  const w = B.w, h = B.h;
  const mw = w * B.k, mh = h * B.k;
  B.tx = mw <= w ? 0 : Math.min(0, Math.max(w - mw, B.tx));
  B.ty = mh <= h ? 0 : Math.min(0, Math.max(h - mh, B.ty));
}
function updateZoomLabel() {
  const el = $('#bZoomVal');
  if (el) el.textContent = Math.round(B.k * 100) + '%';
}
function zoomAt(mx, my, f) {
  const k2 = Math.max(ZMIN, Math.min(ZMAX, B.k * f));
  if (Math.abs(k2 - B.k) < 1e-6) return;
  const ratio = k2 / B.k;
  B.tx = mx - (mx - B.tx) * ratio;
  B.ty = my - (my - B.ty) * ratio;
  B.k = k2;
  clampPan();
  updateZoomLabel();
  drawBoard();
}
function resetView() {
  B.k = 1; B.tx = 0; B.ty = 0;
  updateZoomLabel();
  drawBoard();
}

function visibleItems() {
  const out = [];
  for (const it of B.items) {
    if (B.hidden[it.source]) continue;
    if (it.mag != null && it.mag < B.minmag) continue;
    out.push(it);
  }
  return out;
}

function renderSrcBar() {
  const bar = $('#bSrcBar');
  if (!bar) return;
  const srcs = Array.from(new Set(B.items.map((i) => i.source).filter(Boolean)));
  const allOn = !Object.keys(B.hidden).length;
  bar.innerHTML =
    `<span class="bsrc ${allOn ? 'on' : ''}" data-k="__all__">全部源<i>${B.items.length}</i></span>` +
    srcs.map((s) => {
      const n = B.items.filter((i) => i.source === s).length;
      const on = B.hidden[s] ? '' : 'on';
      return `<span class="bsrc ${on}" data-k="${esc(s)}" title="${esc(s)}">` +
             `${esc(shortSrc(s))}<i>${n}</i></span>`;
    }).join('') +
    `<span class="bsrc-tip">点一下可临时隐藏/显示某个源</span>`;
}

function bindBoardHover() {
  const cv = $('#bCanvas');
  if (!cv) return;
  let drag = null, downAt = 0;

  const hit = (mx, my) => {
    let best = null, bd = 1e9;
    for (const it of visibleItems()) {
      if (it.lat == null) continue;
      const { x, y } = pt(it);
      const r = 2.2 + (it.mag || 0) * 1.7 + 9;
      const d = Math.hypot(mx - x, my - y);
      if (d < r && d < bd) { bd = d; best = it; }
    }
    return best;
  };

  const showTip = (it, mx, my) => {
    const tip = $('#bTip');
    if (!it) { tip.hidden = true; return; }
    B.hover = it;
    const col = magColor(it.mag);
    tip.hidden = false;
    tip.innerHTML =
      `<div class="tm" style="color:${col}">${it.mag == null ? '震级待定' : 'M ' + it.mag.toFixed(1)}` +
      `${it.kind === 'eew' ? ' · 预警' : ''}</div>` +
      `<div><b>${esc(it.place || it.region)}</b></div>` +
      `<div class="tp">${esc(it.region)} · ${esc(it.local)}</div>` +
      `<div class="tp">${esc(it.source)}${it.printed ? ' · 已出票' : ''}` +
      `${it.lat != null ? ` · ${it.lat.toFixed(2)}, ${it.lon.toFixed(2)}` : ''}</div>`;
    const tw = 250;
    let tx = mx + 16, ty = my + 14;
    if (tx + tw > B.w) tx = Math.max(4, mx - tw - 16);
    if (ty + 100 > B.h) ty = Math.max(4, my - 108);
    tip.style.left = tx + 'px';
    tip.style.top = ty + 'px';
  };

  const localXY = (e) => {
    const rect = cv.getBoundingClientRect();
    return { mx: e.clientX - rect.left, my: e.clientY - rect.top };
  };

  cv.onmousedown = (e) => {
    if (e.button !== 0) return;
    const { mx, my } = localXY(e);
    drag = { mx, my, tx: B.tx, ty: B.ty, moved: false };
    downAt = Date.now();
    cv.style.cursor = 'grabbing';
  };

  cv.onmousemove = (e) => {
    const { mx, my } = localXY(e);
    if (drag) {
      const dx = mx - drag.mx, dy = my - drag.my;
      if (!drag.moved && Math.hypot(dx, dy) > 3) drag.moved = true;
      if (drag.moved) {
        B.tx = drag.tx + dx;
        B.ty = drag.ty + dy;
        clampPan();
        drawBoard();
        return;
      }
    }
    const it = hit(mx, my);
    cv.style.cursor = it ? 'pointer' : 'grab';
    showTip(it, mx, my);
  };

  cv.onmouseup = (e) => {
    const { mx, my } = localXY(e);
    const wasDrag = drag && drag.moved;
    drag = null;
    cv.style.cursor = 'grab';
    if (wasDrag) return;
    const it = hit(mx, my);
    B.sel = it || null;
    if (it) {
      showTip(it, mx, my);
      const tip = $('#bTip');
      tip.dataset.pin = '1';
    } else {
      const tip = $('#bTip');
      delete tip.dataset.pin;
      tip.hidden = true;
      B.hover = null;
    }
    drawBoard();
  };

  cv.onmouseleave = () => {
    drag = null;
    if (!B.sel) {
      B.hover = null;
      $('#bTip').hidden = true;
    }
    cv.style.cursor = 'grab';
  };

  cv.ondblclick = (e) => {
    const { mx, my } = localXY(e);
    zoomAt(mx, my, 1.6);
  };

  cv.onwheel = (e) => {
    e.preventDefault();
    const { mx, my } = localXY(e);
    zoomAt(mx, my, e.deltaY < 0 ? 1.18 : 1 / 1.18);
  };
}

async function loadBoard(refresh) {
  if (B.loading) return;
  B.loading = true;
  let retry = false;
  try {
    const q = `/api/board?hours=${B.hours}&minmag=${B.minmag}` + (refresh ? '&refresh=1' : '');
    const r = await api(q);
    if (r && r.ok) {
      B.items = r.items || [];
      renderSrcBar();
      paintSide(visibleItems());
      const bits = [];
      bits.push(r.refreshing ? '正在抓取全网数据…'
        : (r.fetched_at ? '实时快照 ' + r.fetched_at : '仅本地库数据'));
      if (refresh && !r.refreshing && typeof r.board_age === 'number' && r.board_age < 60) {
        bits.push(`（抓取间隔 60 秒，${Math.max(0, 60 - r.board_age)} 秒后可再刷）`);
      }
      if (r.err) bits.push('异常 ' + r.err);
      $('#bMeta').textContent = bits.join(' · ');
      retry = !!r.refreshing;
      drawBoard();
    } else {
      $('#bMeta').textContent = '接口异常';
    }
  } catch (e) {
    $('#bMeta').textContent = '连接失败：' + e.message;
  } finally {
    B.loading = false;
  }
  if (retry) setTimeout(() => loadBoard(false), 3000);
}

function paintSide(items) {
  const bysrc = {}, byreg = {};
  let maxMag = 0, eew = 0, printed = 0;
  items.forEach((i) => {
    bysrc[i.source] = (bysrc[i.source] || 0) + 1;
    if (i.region) byreg[i.region] = (byreg[i.region] || 0) + 1;
    if (i.mag != null && i.mag > maxMag) maxMag = i.mag;
    if (i.kind === 'eew') eew++;
    if (i.printed) printed++;
  });

  $('#bCount').textContent = items.length;
  $('#bMax').textContent = maxMag ? 'M' + maxMag.toFixed(1) : '—';
  $('#bEew').textContent = eew;
  $('#bPrinted').textContent = printed;

  const regs = Object.entries(byreg).sort((a, b) => b[1] - a[1]).slice(0, 8);
  const maxc = Math.max(1, ...regs.map((x) => x[1]));
  $('#bRegions').innerHTML = regs.length ? regs.map(([n, c]) => (
    `<div class="bbar"><span class="bn">${esc(n)}</span>` +
    `<i class="bf" style="width:${Math.round((c / maxc) * 100)}%"></i><b>${c}</b></div>`
  )).join('') : '<p class="bhint">暂无数据</p>';

  const srcs = Object.entries(bysrc).sort((a, b) => b[1] - a[1]).slice(0, 8);
  const pal = ['#2fe6c8', '#4ea8ff', '#ffd95e', '#ff9f43', '#ff4d5e', '#a78bfa', '#63d2ff', '#9be15d'];
  $('#bSources').innerHTML = srcs.length ? srcs.map(([n, c], i) => (
    `<span class="sdot"><i style="background:${pal[i % pal.length]}"></i>${esc(shortSrc(n))}<b>${c}</b></span>`
  )).join('') : '<p class="bhint">暂无数据</p>';

  const list = items.slice(0, 10);
  $('#bRecent').innerHTML = list.length ? list.map((it) => (
    `<div class="bitem" data-uid="${esc(it.uid)}"><span class="bmag" style="color:${magColor(it.mag)}">` +
    (it.mag == null ? '—' : 'M' + it.mag.toFixed(1)) + `</span>` +
    `<span class="bpl">${esc(it.place || it.region)}${it.kind === 'eew' ? ' <i class="eewtag">预警</i>' : ''}</span>` +
    `<span class="btm">${esc(it.hm)}</span></div>`
  )).join('') : '<p class="bhint">暂无数据</p>';

  $('#bRecent').onclick = (e) => {
    const row = e.target.closest('.bitem');
    if (!row) return;
    const it = items.find((x) => x.uid === row.dataset.uid);
    if (!it || it.lat == null) return;
    B.sel = it;
    focusItem(it);
  };
}

function focusItem(it) {
  // 把该点移到画布中心并放大到 2.2 倍，方便看清周边
  const bx = baseX(it.lon), by = baseY(it.lat);
  const k2 = Math.max(B.k, 2.2);
  B.k = k2;
  B.tx = B.w / 2 - bx * k2;
  B.ty = B.h / 2 - by * k2;
  clampPan();
  updateZoomLabel();
  drawBoard();
  const tip = $('#bTip');
  tip.hidden = false;
  tip.innerHTML = `<div class="tm" style="color:${magColor(it.mag)}">` +
    `${it.mag == null ? '震级待定' : 'M ' + it.mag.toFixed(1)}</div>` +
    `<div><b>${esc(it.place || it.region)}</b></div>` +
    `<div class="tp">${esc(it.region)} · ${esc(it.local)}</div>` +
    `<div class="tp">${esc(it.source)}${it.printed ? ' · 已出票' : ''}</div>`;
  tip.style.left = '14px';
  tip.style.top = '52px';
}
boot();
