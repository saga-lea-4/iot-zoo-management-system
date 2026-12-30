/* Visitor guide. No login. Everything the page knows about the visitor stays in this browser. */
const M_PER_DEG = 111320;
const SAVE = {
  get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* storage may be blocked */ } },
  sget(k) { try { return sessionStorage.getItem(k); } catch (e) { return null; } },
  sset(k, v) { try { if (v === null) sessionStorage.removeItem(k); else sessionStorage.setItem(k, v); } catch (e) { /* ignore */ } },
};
const S = {
  cfg: null, crowd: {}, pos: null, demo: false, inside: false, gps: false,
  selected: null, route: null, follow: true, voice: false, walking: null, heading: null, tab: 'map', sosId: null, watch: null, lastCheck: 0,
};

function visitorId() {
  let id = SAVE.get('zoo-visitor');
  if (!id || !/^[A-Za-z0-9_-]{8,64}$/.test(id)) {
    const a = new Uint8Array(12); (crypto || window.msCrypto).getRandomValues(a);
    id = Array.from(a, b => b.toString(16).padStart(2, '0')).join('');
    SAVE.set('zoo-visitor', id);
  }
  return id;
}
const VID = visitorId();

/* ---------- map maths: metres from the zoo centre, x east and y north ---------- */
const toSvg = (x, y) => [(x + 200) * 2, (250 - y) * 2];          // the map is 800 wide and 1000 high
const fromSvg = (sx, sy) => [sx / 2 - 200, 250 - sy / 2];
function toMetres(lat, lng) {
  return [(lng - S.cfg.zoo.lng) * M_PER_DEG * Math.cos(S.cfg.zoo.lat * Math.PI / 180), (lat - S.cfg.zoo.lat) * M_PER_DEG];
}
function toLatLng(x, y) {
  return [S.cfg.zoo.lat + y / M_PER_DEG, S.cfg.zoo.lng + x / (M_PER_DEG * Math.cos(S.cfg.zoo.lat * Math.PI / 180))];
}
const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
const node = id => S.cfg.nodes.find(n => n.id === id);
const LEVEL_WORD = {low: 'Quiet', medium: 'Moderate', high: 'Busy'};

/* ---------- walking route: shortest path over the walkway graph ---------- */
function shortestFrom(targetId) {
  const d = {}, prev = {}, todo = new Set(S.cfg.nodes.map(n => n.id));
  S.cfg.nodes.forEach(n => { d[n.id] = Infinity; }); d[targetId] = 0;
  const adj = {};
  S.cfg.edges.forEach(([a, b]) => {
    const w = dist([node(a).x, node(a).y], [node(b).x, node(b).y]);
    (adj[a] = adj[a] || []).push([b, w]); (adj[b] = adj[b] || []).push([a, w]);
  });
  while (todo.size) {
    let u = null; todo.forEach(id => { if (u === null || d[id] < d[u]) u = id; });
    if (d[u] === Infinity) break;
    todo.delete(u);
    (adj[u] || []).forEach(([v, w]) => { if (d[u] + w < d[v]) { d[v] = d[u] + w; prev[v] = u; } });
  }
  return {d, prev};
}
function planRoute(targetId) {
  const {d, prev} = shortestFrom(targetId);
  // start from the walkway point closest to the visitor (people follow paths, not straight lines)
  let start = null, best = Infinity;
  S.cfg.nodes.forEach(n => {
    const t = dist(S.pos.m, [n.x, n.y]);
    if (t < best) { best = t; start = n.id; }
  });
  const ids = [start];
  while (ids[ids.length - 1] !== targetId) ids.push(prev[ids[ids.length - 1]]);
  const pts = ids.map(id => [node(id).x, node(id).y]);
  const cum = [0];
  for (let i = 1; i < pts.length; i++) cum.push(cum[i - 1] + dist(pts[i - 1], pts[i]));
  return {target: targetId, ids, pts, cum, total: cum[cum.length - 1], man: buildManeuvers(ids, pts, cum), off: 0, said: ''};
}
/* ---------- turn-by-turn instructions ---------- */
const COMPASS = ['north', 'north-east', 'east', 'south-east', 'south', 'south-west', 'west', 'north-west'];
const bearing = (a, b) => Math.atan2(b[0] - a[0], b[1] - a[1]) * 180 / Math.PI;      // 0 = north, 90 = east
const compass = b => COMPASS[Math.round(((b % 360) + 360) % 360 / 45) % 8];
function turnBetween(b1, b2) { let t = b2 - b1; while (t > 180) t -= 360; while (t < -180) t += 360; return t; }
function buildManeuvers(ids, pts, cum) {
  const man = [];
  if (pts.length > 1) man.push({at: 0, turn: 0, kind: 'start', text: 'Head ' + compass(bearing(pts[0], pts[1])), bearing: bearing(pts[0], pts[1])});
  for (let i = 1; i < pts.length - 1; i++) {
    const n = node(ids[i]), t = turnBetween(bearing(pts[i - 1], pts[i]), bearing(pts[i], pts[i + 1]));
    const at = n.kind === 'junction' ? 'at the ' + n.name.toLowerCase() : 'at ' + n.name;
    if (Math.abs(t) >= 25) {
      const side = t > 0 ? 'right' : 'left', a = Math.abs(t);
      const how = a < 60 ? 'Bear ' : (a > 135 ? 'Make a sharp ' : 'Turn ');
      man.push({at: cum[i], turn: t, kind: 'turn', text: how + side + ' ' + at});
    } else if (n.kind !== 'junction') {
      man.push({at: cum[i], turn: 0, kind: 'pass', text: 'Continue straight past ' + n.name});
    }
  }
  man.push({at: cum[cum.length - 1], turn: 0, kind: 'arrive', text: 'Arrive at ' + node(ids[ids.length - 1]).name});
  return man;
}
function pointAt(route, along) {
  for (let i = 1; i < route.pts.length; i++) {
    if (along <= route.cum[i] || i === route.pts.length - 1) {
      const a = route.pts[i - 1], b = route.pts[i], len = route.cum[i] - route.cum[i - 1] || 1;
      const t = Math.max(0, Math.min(1, (along - route.cum[i - 1]) / len));
      return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
    }
  }
  return route.pts[0].slice();
}
function headingAt(route, along) {
  for (let i = 1; i < route.pts.length; i++) if (along <= route.cum[i] || i === route.pts.length - 1) return bearing(route.pts[i - 1], route.pts[i]);
  return 0;
}
function fmtDist(d) { return d >= 1000 ? (d / 1000).toFixed(1) + ' km' : (d < 100 ? Math.max(5, Math.round(d / 5) * 5) : Math.round(d / 10) * 10) + ' m'; }

/* how far along the route the visitor is: the closest point on the route to their position */
function progressOn(route, m) {
  let best = Infinity, along = 0;
  for (let i = 1; i < route.pts.length; i++) {
    const a = route.pts[i - 1], b = route.pts[i], len = route.cum[i] - route.cum[i - 1];
    if (!len) continue;
    let t = ((m[0] - a[0]) * (b[0] - a[0]) + (m[1] - a[1]) * (b[1] - a[1])) / (len * len);
    t = Math.max(0, Math.min(1, t));
    const p = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
    const off = dist(m, p);
    if (off < best) { best = off; along = route.cum[i - 1] + t * len; }
  }
  return {along, off: best};
}

/* ---------- drawing the map ---------- */
const NS = 'http://www.w3.org/2000/svg';
function svgEl(name, attrs, text) {
  const el = document.createElementNS(NS, name);
  Object.entries(attrs || {}).forEach(([k, v]) => el.setAttribute(k, v));
  if (text != null) el.textContent = text;
  return el;
}
const GLYPH = {gate: 'G', restroom: 'WC', food: 'C', aid: '+'};
function crowdOf(id) { return S.crowd[id] || {level: null, percent: null}; }
function drawMap() {
  if (!LM.tried && S.cfg && S.cfg.map_style !== 'street') LM.tried = true;      // the zoo's own drawn map
  if (!LM.tried && S.inside && !$('#app').hidden) initRealMap();
  if (LM.ok) { drawReal(); return; }
  const svg = $('#map'); svg.textContent = '';
  svg.append(svgEl('rect', {class: 'land', x: 0, y: 0, width: 800, height: 1000}));
  svg.append(svgEl('ellipse', {class: 'pond', cx: 400, cy: 120, rx: 120, ry: 52}));
  [[60, 420], [90, 480], [740, 420], [720, 500], [60, 760], [740, 770], [300, 560], [500, 640], [330, 80], [60, 80], [740, 90]]
    .forEach(([x, y]) => svg.append(svgEl('circle', {class: 'tree', cx: x, cy: y, r: 34})));
  const g = svgEl('g');
  S.cfg.edges.forEach(([a, b]) => {
    const A = toSvg(node(a).x, node(a).y), B = toSvg(node(b).x, node(b).y);
    g.append(svgEl('line', {class: 'walk-edge', x1: A[0], y1: A[1], x2: B[0], y2: B[1]}));
  });
  S.cfg.edges.forEach(([a, b]) => {
    const A = toSvg(node(a).x, node(a).y), B = toSvg(node(b).x, node(b).y);
    g.append(svgEl('line', {class: 'walk', x1: A[0], y1: A[1], x2: B[0], y2: B[1]}));
  });
  svg.append(g);
  if (S.route) {
    const pts = S.route.pts.map(p => toSvg(p[0], p[1]).join(',')).join(' ');
    svg.append(svgEl('polyline', {class: 'route-all', points: pts}));
    if (S.route.left) svg.append(svgEl('polyline', {class: 'route-left', points: S.route.left.map(p => toSvg(p[0], p[1]).join(',')).join(' ')}));
  }
  S.cfg.nodes.filter(n => n.kind === 'enclosure' || n.kind === 'gate').forEach(n => {     // the buildings, drawn under the pins
    const [bx, by] = toSvg(n.x, n.y), gate = n.kind === 'gate';
    const w = gate ? 190 : 150, h = gate ? 40 : 104, y0 = gate ? by - 20 : by - 50;
    svg.append(svgEl('rect', {class: 'bldg-wall', x: bx - w / 2 + 6, y: y0 + 8, width: w, height: h, rx: 6}));
    svg.append(svgEl('rect', {class: 'bldg-roof', x: bx - w / 2, y: y0, width: w, height: h, rx: 8}));
  });
  S.cfg.nodes.filter(n => n.kind !== 'junction').forEach(n => {
    const [sx, sy] = toSvg(n.x, n.y);
    const c = crowdOf(n.id), isEnc = n.kind === 'enclosure';
    const cls = isEnc ? (c.level || 'none') : 'amenity';
    const word = isEnc ? (c.level ? LEVEL_WORD[c.level] : 'No data') : '';
    const p = svgEl('g', {class: 'pin ' + cls + (S.selected === n.id ? ' selected' : ''), tabindex: 0, role: 'button',
      'aria-label': n.name + (word ? ', ' + word : '')});
    // a transparent hit area from the dot down through the label, so a tap anywhere on the pin counts
    p.append(svgEl('rect', {x: sx - 78, y: sy - 40, width: 156, height: isEnc ? 150 : 110, rx: 14, fill: 'transparent', 'pointer-events': 'all'}));
    p.append(svgEl('circle', {class: 'ring', cx: sx, cy: sy, r: 36, fill: 'none'}));
    p.append(svgEl('circle', {class: 'disc', cx: sx, cy: sy, r: isEnc ? 26 : 21}));
    p.append(svgEl('text', {class: 'glyph', x: sx, y: sy + 8, style: n.kind === 'restroom' ? 'font-size:17px' : ''}, isEnc ? (c.level ? c.level[0].toUpperCase() : '?') : (GLYPH[n.kind] || '')));
    p.append(svgEl('text', {x: sx, y: sy + 66, 'text-anchor': 'middle'}, n.name));
    if (isEnc) p.append(svgEl('text', {class: 'sub', x: sx, y: sy + 96, 'text-anchor': 'middle'},
      c.level ? LEVEL_WORD[c.level] + (c.percent != null ? ' (' + c.percent + '%)' : '') : 'No recent data'));
    const open = () => selectPin(n.id);
    p.addEventListener('click', ev => { ev.stopPropagation(); open(); });
    p.addEventListener('keydown', ev => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); open(); } });
    svg.append(p);
  });
  if (S.pos) {
    const [sx, sy] = toSvg(S.pos.m[0], S.pos.m[1]);
    const me = svgEl('g', {class: 'me'});
    me.append(svgEl('circle', {class: 'halo', cx: sx, cy: sy, r: 32}));
    if (S.route && S.heading != null) {            // while navigating, the dot is an arrow that points along the path
      me.append(svgEl('polygon', {class: 'core', points: '0,-24 17,18 0,9 -17,18', transform: `translate(${sx} ${sy}) rotate(${S.heading.toFixed(0)})`}));
    } else me.append(svgEl('circle', {class: 'core', cx: sx, cy: sy, r: 13}));
    me.append(svgEl('title', {}, 'You are here'));
    svg.append(me);
  }
}


/* ---------- real map: OpenStreetMap through Leaflet. If it cannot load, the drawn map above is used. ---------- */
const LM = {map: null, ok: false, tried: false, pins: null, route: null, left: null, me: null, acc: null, sig: '', loads: 0, errs: 0};
const llOf = (x, y) => toLatLng(x, y);
function useDrawnMap(why) {
  if (!LM.ok) return;
  LM.ok = false; $('.mapwrap').classList.remove('real'); $('#loc-btn').hidden = true;
  if (why) snack(why);
  cam = {...FULL}; camTarget = {...FULL}; applyCam(); drawMap();
}
function initRealMap() {
  if (LM.tried) return; LM.tried = true;
  if (!window.L || !S.cfg) return;
  try {
    LM.map = L.map('lmap', {zoomControl: true, attributionControl: true, maxZoom: 19, minZoom: 15, zoomSnap: 0.5, tap: true});
    const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, maxNativeZoom: 19, attribution: '&copy; OpenStreetMap contributors'}).addTo(LM.map);
    tiles.on('tileload', () => { LM.loads++; });
    tiles.on('tileerror', () => { LM.errs++; if (LM.loads === 0 && LM.errs >= 4) useDrawnMap('The street map could not load, so the drawn map is shown instead.'); });
    LM.pins = L.layerGroup().addTo(LM.map);
    $('.mapwrap').classList.add('real'); LM.ok = true;
    LM.map.on('dragstart', () => { if (S.route && S.follow) { S.follow = false; $('#nav-view').textContent = 'Follow me'; } });
    LM.map.on('click', ev => {                                   // tap the map to move yourself, in demo mode only
      if (!S.demo) return;
      stopWalk(); setPosition(toMetres(ev.latlng.lat, ev.latlng.lng), 'demo');
    });
    $('#loc-btn').onclick = () => { if (S.pos) LM.map.setView(llOf(S.pos.m[0], S.pos.m[1]), Math.max(LM.map.getZoom(), 18)); };
    fitZoo(true);
  } catch (e) { LM.ok = false; $('.mapwrap').classList.remove('real'); }
}
function zooBounds() {
  const pts = S.cfg.nodes.map(n => llOf(n.x, n.y));
  return L.latLngBounds(pts).pad(0.15);
}
function fitZoo(instant) { if (LM.ok) LM.map.fitBounds(zooBounds(), {animate: !instant && !REDUCED, padding: [10, 10]}); }
function drawReal() {
  const map = LM.map; map.invalidateSize();
  const primary = (getComputedStyle(document.documentElement).getPropertyValue('--primary') || '').trim() || '#2563eb';
  // pins: rebuilt only when what they show has changed
  const sig = JSON.stringify([S.crowd, S.selected]);
  if (sig !== LM.sig) {
    LM.sig = sig; LM.pins.clearLayers();
    S.cfg.nodes.filter(n => n.kind !== 'junction').forEach(n => {
      const c = crowdOf(n.id), isEnc = n.kind === 'enclosure';
      const cls = isEnc ? (c.level || 'none') : 'amenity';
      const text = isEnc ? (c.level ? c.level[0].toUpperCase() : '?') : (GLYPH[n.kind] || '');
      const sub = isEnc ? (c.level ? LEVEL_WORD[c.level] + (c.percent != null ? ' (' + c.percent + '%)' : '') : 'No recent data') : '';
      const icon = L.divIcon({className: 'lpin ' + cls + (S.selected === n.id ? ' selected' : ''), iconSize: [110, isEnc ? 76 : 62], iconAnchor: [55, 19],
        html: `<div class="disc">${esc(text)}</div><div class="lab">${esc(n.name)}${sub ? `<small>${esc(sub)}</small>` : ''}</div>`});
      const mk = L.marker(llOf(n.x, n.y), {icon, keyboard: true, title: n.name + (sub ? ', ' + sub : ''), riseOnHover: true});
      mk.on('click', ev => { if (ev.originalEvent) L.DomEvent.stopPropagation(ev.originalEvent); selectPin(n.id); });
      mk.addTo(LM.pins);
    });
  }
  // the route
  if (S.route) {
    const all = S.route.pts.map(p => llOf(p[0], p[1]));
    const left = (S.route.left || S.route.pts).map(p => llOf(p[0], p[1]));
    if (!LM.route) {
      LM.route = L.polyline(all, {color: primary, weight: 9, opacity: 0.35, lineCap: 'round', lineJoin: 'round'}).addTo(map);
      LM.left = L.polyline(left, {color: primary, weight: 6, opacity: 0.95, dashArray: '1 11', lineCap: 'round', lineJoin: 'round'}).addTo(map);
    } else { LM.route.setLatLngs(all); LM.left.setLatLngs(left); }
  } else if (LM.route) { map.removeLayer(LM.route); map.removeLayer(LM.left); LM.route = LM.left = null; }
  // you
  if (S.pos) {
    const ll = llOf(S.pos.m[0], S.pos.m[1]);
    const arrow = S.route && S.heading != null;
    const html = arrow
      ? `<svg width="44" height="44" viewBox="-22 -22 44 44" style="transform:rotate(${S.heading.toFixed(0)}deg)"><circle r="20" fill="${primary}" opacity=".22"/><polygon points="0,-15 11,11 0,5 -11,11" fill="${primary}" stroke="#fff" stroke-width="3" stroke-linejoin="round"/></svg>`
      : `<svg width="44" height="44" viewBox="-22 -22 44 44"><circle r="20" fill="${primary}" opacity=".22"/><circle r="9" fill="${primary}" stroke="#fff" stroke-width="3.5"/></svg>`;
    const icon = L.divIcon({className: 'lme', iconSize: [44, 44], iconAnchor: [22, 22], html});
    if (!LM.me) { LM.me = L.marker(ll, {icon, interactive: false, keyboard: false, zIndexOffset: 1000}).addTo(map); } else { LM.me.setLatLng(ll); LM.me.setIcon(icon); }
    const acc = S.pos.source === 'gps' && S.pos.accuracy && S.pos.accuracy < 150 ? S.pos.accuracy : 0;
    if (acc) { if (!LM.acc) LM.acc = L.circle(ll, {radius: acc, color: primary, weight: 1, opacity: 0.5, fillColor: primary, fillOpacity: 0.1, interactive: false}).addTo(map); else { LM.acc.setLatLng(ll); LM.acc.setRadius(acc); } }
    else if (LM.acc) { map.removeLayer(LM.acc); LM.acc = null; }
    $('#loc-btn').hidden = false;
  }
}

/* ---------- pin sheet ---------- */
function selectPin(id) {
  S.selected = id; const n = node(id);
  $('#sheet').hidden = false;
  $('#sheet-name').textContent = n.name;
  const isEnc = n.kind === 'enclosure';
  $('#sheet-sub').textContent = isEnc ? (n.species || '') : ({gate: 'Entrance and exit', restroom: 'Restrooms', food: 'Food and drink', aid: 'First aid point'}[n.kind] || '');
  renderSheetBody();
  $('#sheet-animals').hidden = !isEnc;
  $('#sheet-go').textContent = 'Show me the way';
  drawMap();
  $('#sheet').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}
function renderSheetBody() {
  const n = node(S.selected); if (!n) return;
  const body = $('#sheet-body');
  if (n.kind !== 'enclosure') { body.textContent = ''; return; }
  const c = crowdOf(n.id);
  body.innerHTML = c.level
    ? `<p class="level ${c.level}">${LEVEL_WORD[c.level]} right now</p><div class="meter ${c.level}" aria-hidden="true"><i style="width:${Math.min(100, c.percent)}%"></i></div>
       <p class="m">${c.percent}% of what this house comfortably holds</p>`
    : '<p class="m">No recent crowd data for this place.</p>';
}
function closeSheet() { S.selected = null; $('#sheet').hidden = true; drawMap(); }

/* ---------- map camera: follows the visitor while navigating ---------- */
const FULL = {x: 0, y: 0, w: 800, h: 1000}, REDUCED = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
let cam = {...FULL}, camTarget = {...FULL}, camRaf = 0;
function applyCam() { $('#map').setAttribute('viewBox', `${cam.x.toFixed(1)} ${cam.y.toFixed(1)} ${cam.w.toFixed(1)} ${cam.h.toFixed(1)}`); }
function setCam(t, instant) {
  camTarget = {...t};
  if (instant || REDUCED) { cam = {...t}; applyCam(); return; }
  if (camRaf) return;
  const step = () => {
    let done = true;
    for (const k of ['x', 'y', 'w', 'h']) { const d = camTarget[k] - cam[k]; if (Math.abs(d) > 0.4) { cam[k] += d * 0.22; done = false; } else cam[k] = camTarget[k]; }
    applyCam();
    camRaf = done ? 0 : requestAnimationFrame(step);
  };
  camRaf = requestAnimationFrame(step);
}
function followCam() {                      // a close-up around the visitor, kept inside the map
  if (LM.ok) { LM.map.setView(llOf(S.pos.m[0], S.pos.m[1]), 18.5, {animate: !REDUCED, duration: 0.5}); return; }
  const w = 380, h = 475, [sx, sy] = toSvg(S.pos.m[0], S.pos.m[1]);
  setCam({x: Math.max(0, Math.min(800 - w, sx - w / 2)), y: Math.max(0, Math.min(1000 - h, sy - h * 0.58)), w, h});
}
function routeCam() {                       // the whole route, with room around it
  if (LM.ok) { LM.map.fitBounds(L.latLngBounds(S.route.pts.map(p => llOf(p[0], p[1])).concat([llOf(S.pos.m[0], S.pos.m[1])])), {padding: [50, 50], maxZoom: 19, animate: !REDUCED}); return; }
  const xs = S.route.pts.map(p => toSvg(p[0], p[1])[0]).concat(toSvg(S.pos.m[0], S.pos.m[1])[0]);
  const ys = S.route.pts.map(p => toSvg(p[0], p[1])[1]).concat(toSvg(S.pos.m[0], S.pos.m[1])[1]);
  let x0 = Math.min(...xs) - 150, x1 = Math.max(...xs) + 150, y0 = Math.min(...ys) - 170, y1 = Math.max(...ys) + 190;
  let w = x1 - x0, h = y1 - y0; if (w / h > 0.8) h = w / 0.8; else w = h * 0.8;
  w = Math.min(800, w); h = Math.min(1000, h);
  setCam({x: Math.max(0, Math.min(800 - w, (x0 + x1) / 2 - w / 2)), y: Math.max(0, Math.min(1000 - h, (y0 + y1) / 2 - h / 2)), w, h});
}

/* ---------- navigation ---------- */
function startRoute(targetId) {
  if (!S.pos) return;
  stopWalk();
  S.route = planRoute(targetId); S.route.left = S.route.pts; S.follow = true;
  S.heading = headingAt(S.route, 0);
  $('#sheet').hidden = true; $('#app').classList.add('navigating');
  S.tab !== 'map' && showTab('map');
  $('#nav-walk').hidden = !S.demo;
  $('#nav-view').textContent = 'Show whole route';
  updateNav(); drawMap();
  $('.mapwrap').scrollIntoView({block: 'nearest'});
}
function stopRoute() {
  stopWalk(); S.route = null; S.heading = null;
  $('#nav-card').hidden = true; $('#nav-banner').hidden = true; $('#app').classList.remove('navigating');
  if ('speechSynthesis' in window) speechSynthesis.cancel();
  if (LM.ok) fitZoo(); else setCam(FULL);
  drawMap();
}
function speak(text) {
  if (!S.voice || !('speechSynthesis' in window)) return;
  speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text));
}
const ARROW_PATH = 'M12 3l7 8h-4.5v10h-5V11H5z';
const PIN_PATH = 'M12 2C8.1 2 5 5.1 5 9c0 5.2 7 13 7 13s7-7.8 7-13c0-3.9-3.1-7-7-7zm0 9.500a2.500 2.500 0 110-5 2.500 2.500 0 010 5z';
function updateNav() {
  const r = S.route; if (!r || !S.pos) return;
  const {along, off} = progressOn(r, S.pos.m);
  // far off the path for two readings in a row: plan again from where the visitor is
  r.off = off > 30 ? r.off + 1 : 0;
  if (r.off >= 2 && !S.walking) {
    const keep = r.target; S.route = planRoute(keep); S.route.left = S.route.pts; snack('Rerouting from where you are.');
    return updateNav();
  }
  const left = Math.max(0, r.total - along);
  S.heading = headingAt(r, along);
  const rest = [S.pos.m];
  for (let i = 1; i < r.pts.length; i++) if (r.cum[i] > along) rest.push(r.pts[i]);
  r.left = rest.length > 1 ? rest : [S.pos.m, r.pts[r.pts.length - 1]];
  const dest = node(r.target);
  const near = dist(S.pos.m, [dest.x, dest.y]) < 30;
  const idx = Math.max(0, r.man.findIndex(m => m.at > along + 2));
  let next = near ? r.man[r.man.length - 1] : r.man[idx === -1 ? r.man.length - 1 : idx];
  let dNext = Math.max(0, next.at - along);
  if (!near && along < 3 && r.man.length > 1 && r.man[0].kind === 'start') { next = r.man[0]; dNext = Math.max(0, r.man[1].at - along); }   // at the start: which way to head

  $('#nav-card').hidden = false; $('#nav-banner').hidden = false;
  const arrow = $('#nb-arrow');
  arrow.dataset.kind = next.kind;
  arrow.firstElementChild.firstElementChild.setAttribute('d', next.kind === 'arrive' ? PIN_PATH : ARROW_PATH);
  arrow.firstElementChild.style.transform = next.kind === 'arrive' ? 'none' : 'rotate(' + Math.round(next.kind === 'start' ? 0 : next.turn) + 'deg)';
  $('#nb-dist').textContent = near ? 'You are here' : (next.kind === 'start' && dNext < 2 ? 'Start walking' : fmtDist(dNext));
  $('#nb-text').textContent = near ? 'Arrived at ' + dest.name : next.text;
  $('#nav-title').textContent = near ? 'You have arrived at ' + dest.name : dest.name;
  const mins = Math.max(1, Math.round(left / 1.3 / 60));
  const eta = new Date(Date.now() + left / 1.3 * 1000);
  $('#nav-sub').textContent = near ? 'Enjoy your visit.' :
    mins + ' min, ' + fmtDist(left) + ', arrive ' + eta.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'}) +
    (off > 25 ? '. You are off the path, follow the dotted line back.' : '');
  const pct = near ? 100 : Math.max(0, Math.min(100, Math.round(100 * along / Math.max(1, r.total))));
  $('#nav-fill').style.width = pct + '%'; $('#nav-bar').setAttribute('aria-valuenow', pct);
  $('#nav-stop').textContent = near ? 'Done' : 'Stop';
  if (near) { stopWalk(); }

  const key = (near ? 'arrived' : idx + (dNext <= 40 ? ':near' : ':far'));
  if (r.said !== key) { r.said = key; speak(near ? 'You have arrived at ' + dest.name : (dNext <= 40 ? next.text : 'In ' + Math.round(dNext / 10) * 10 + ' metres, ' + next.text)); }
  if (S.follow) followCam();
}

/* demo: the dot walks the route by itself, like a visitor strolling along */
function stopWalk() { if (S.walking) { clearInterval(S.walking); S.walking = null; } const b = $('#nav-walk'); if (b) b.textContent = 'Walk the route (demo)'; }
function startWalk() {
  if (!S.route || S.walking) return;
  S.follow = true; $('#nav-view').textContent = 'Show whole route';
  $('#nav-walk').textContent = 'Pause walking';
  S.walking = setInterval(() => {
    if (!S.route) { stopWalk(); return; }
    const {along} = progressOn(S.route, S.pos.m);
    if (along >= S.route.total - 1) { stopWalk(); return; }
    setPosition(pointAt(S.route, Math.min(S.route.total, along + 2.4)), 'demo');
  }, 150);
}

/* ---------- position and geofence ---------- */
function setPosition(m, source, accuracy) {
  S.pos = {m, source, accuracy};
  if (S.route) updateNav();
  drawMap();
  const ll = toLatLng(m[0], m[1]); S.pos.ll = ll;
  updateReportLocation();
}
async function checkInside(lat, lng) {
  try { const r = await post('/api/public/geofence', {lat, lng}); return r; } catch (e) { return null; }
}
function chip(text, cls) { const c = $('#where-chip'); c.textContent = text; c.className = 'chip ' + (cls || ''); }
function enterZoo(demo) {
  S.inside = true; S.demo = demo;
  $('#gate').hidden = true; $('#app').hidden = false; $('#tabs').hidden = false;
  $('#demo-hint').hidden = !demo;
  chip(demo ? 'Demo location' : 'At the zoo', demo ? 'warn' : 'good');
  drawMap(); refreshCrowd(); maybeCheckin();
}
function showGate(text) {
  S.inside = false;
  $('#gate').hidden = false; $('#app').hidden = true; $('#tabs').hidden = true;
  $('#gate-text').textContent = text; chip('Not at the zoo yet');
}
function startGps() {
  if (!navigator.geolocation) { showGate('This browser cannot share your location. You can still try the guide with the demo location.'); return; }
  chip('Finding you');
  if (S.watch != null) navigator.geolocation.clearWatch(S.watch);
  S.watch = navigator.geolocation.watchPosition(async p => {
    if (S.demo) return;
    const m = toMetres(p.coords.latitude, p.coords.longitude);
    const now = Date.now();
    if (!S.inside || now - S.lastCheck > 8000) {
      S.lastCheck = now;
      const r = await checkInside(p.coords.latitude, p.coords.longitude);
      if (r && !r.inside) { showGate('You are about ' + (r.distance_m >= 1000 ? (r.distance_m / 1000).toFixed(1) + ' km' : r.distance_m + ' m') + ' from the zoo. Your live map opens when you arrive.'); return; }
      if (r && !S.inside) enterZoo(false);
    }
    if (S.inside) setPosition(m, 'gps', p.coords.accuracy);
  }, err => {
    if (S.demo) return;
    showGate(err.code === 1 ? 'Location is switched off for this page. Allow location in your browser, or use the demo location.'
                            : 'We could not find your location yet. Move near a window or try again.');
  }, {enableHighAccuracy: true, maximumAge: 5000, timeout: 20000});
}
function useDemo() {
  S.demo = true; SAVE.sset('zoo-demo', '1');
  if (S.watch != null) { navigator.geolocation.clearWatch(S.watch); S.watch = null; }
  enterZoo(true);
  const gate = node('gate'); setPosition([gate.x, gate.y - 8], 'demo');
}

/* ---------- crowd data ---------- */
async function refreshCrowd() {
  let fresh;
  try { fresh = (await api('/api/public/status')).crowd; } catch (e) { return; }
  if (JSON.stringify(fresh) === JSON.stringify(S.crowd)) return;       // nothing changed: leave the page alone
  S.crowd = fresh;
  drawMap(); renderSheetBody(); renderCrowds();
}
function renderCrowds() {
  const encs = S.cfg.nodes.filter(n => n.kind === 'enclosure');
  const order = {low: 0, medium: 1, high: 2};
  encs.sort((a, b) => (order[crowdOf(a.id).level] ?? 1.5) - (order[crowdOf(b.id).level] ?? 1.5) || a.name.localeCompare(b.name));
  const quiet = encs.find(n => crowdOf(n.id).level === 'low');
  $('#crowd-tip').textContent = quiet ? quiet.name + ' is quiet right now' : 'Quietest places first';
  $('#crowd-list').innerHTML = encs.map(n => {
    const c = crowdOf(n.id);
    return `<div class="crow"><div class="crow-top"><b>${esc(n.name)}</b>
      ${c.level ? `<span class="level ${c.level}">${LEVEL_WORD[c.level]}</span>` : '<span class="m">No recent data</span>'}</div>
      ${c.level ? `<div class="meter ${c.level}" aria-hidden="true"><i style="width:${Math.min(100, c.percent)}%"></i></div>` : ''}
      <button type="button" class="btn small go" data-go-to="${esc(n.id)}">Show me the way</button></div>`;
  }).join('');
  $$('[data-go-to]').forEach(b => b.onclick = () => { selectPin(b.dataset.goTo); startRoute(b.dataset.goTo); });
}

/* ---------- animals ---------- */
function fmtDate(iso) {
  const d = new Date(iso + 'T00:00:00');
  return isNaN(d) ? iso : d.toLocaleDateString([], {day: 'numeric', month: 'short', year: 'numeric'});
}
function renderHouses() {
  const encs = S.cfg.nodes.filter(n => n.kind === 'enclosure');
  $('#animal-houses').innerHTML = encs.map(n => `<div class="house" data-house="${esc(n.id)}">
    <button type="button" aria-expanded="false"><span><b>${esc(n.name)}</b><br><span class="species">${esc(n.species || '')}</span></span><span aria-hidden="true">+</span></button>
    <div class="animals" hidden></div></div>`).join('');
  $$('.house > button').forEach(b => b.onclick = () => toggleHouse(b.parentElement.dataset.house));
}
async function toggleHouse(id) {
  const box = $(`.house[data-house="${CSS.escape(id)}"]`), btn = $('button', box), list = $('.animals', box);
  const open = list.hidden; list.hidden = !open; btn.setAttribute('aria-expanded', open); $('span[aria-hidden]', btn).textContent = open ? '-' : '+';
  if (!open || list.dataset.loaded) return;
  list.innerHTML = '<p class="m">Loading</p>';
  try {
    const rows = await api('/api/public/enclosures/' + encodeURIComponent(id) + '/animals');
    list.dataset.loaded = '1';
    list.innerHTML = rows.length ? rows.map(a => `<div class="animal">
      ${a.photo_url ? `<img class="ph" src="${esc(a.photo_url)}" alt="${esc(a.name)}" loading="lazy">` : '<div class="ph empty">No photo</div>'}
      <div><b>${esc(a.name)}</b>${a.species ? `<div class="m">${esc(a.species)}</div>` : ''}
      ${a.scientific_name ? `<div class="sci">${esc(a.scientific_name)}</div>` : ''}
      <dl class="facts">
        <div><dt>Age</dt><dd>${esc(a.age || 'Not known')}</dd></div>
        <div><dt>At the zoo since</dt><dd>${a.arrived_on ? esc(fmtDate(a.arrived_on)) + (a.time_at_zoo ? ' (' + esc(a.time_at_zoo) + ')' : '') : 'Not known'}</dd></div>
        ${a.sex && a.sex !== 'unknown' ? `<div><dt>Sex</dt><dd>${esc(a.sex[0].toUpperCase() + a.sex.slice(1))}</dd></div>` : ''}
        ${a.origin ? `<div><dt>Came from</dt><dd>${esc(a.origin)}</dd></div>` : ''}
      </dl>
      ${a.fun_fact ? `<div class="fact">${esc(a.fun_fact)}</div>` : ''}</div></div>`).join('')
      : '<p class="m">No animals to show here yet.</p>';
  } catch (e) { list.innerHTML = '<p class="m">Could not load the animals. Try again in a moment.</p>'; }
}

/* ---------- report a problem ---------- */
function nearestEnclosureName() {
  if (!S.pos) return null;
  let best = null, bd = Infinity;
  S.cfg.nodes.filter(n => n.kind !== 'junction').forEach(n => { const d = dist(S.pos.m, [n.x, n.y]); if (d < bd) { bd = d; best = n; } });
  return best ? best.name : null;
}
function updateReportLocation() {
  const el = $('#report-loc'); if (!el || !S.cfg) return;
  const near = nearestEnclosureName();
  el.textContent = near ? 'Your location: near ' + near + '. It is sent with the report.' : '';
}
function setupReport() {
  $('#report-types').innerHTML = S.cfg.report_types.map((t, i) =>
    `<label><input type="radio" name="rtype" value="${esc(t.id)}" ${i === 0 ? 'checked' : ''}><span>${esc(t.label)}</span></label>`).join('');
  S.cfg.nodes.filter(n => n.kind === 'enclosure').forEach(n => {
    const o = document.createElement('option'); o.value = n.id; o.textContent = n.name; $('#report-enc').append(o);
  });
}
function shrinkPhoto(file) {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file), img = new Image();
    img.onload = () => {
      const k = Math.min(1, 1280 / Math.max(img.width, img.height));
      const c = document.createElement('canvas'); c.width = Math.round(img.width * k); c.height = Math.round(img.height * k);
      c.getContext('2d').drawImage(img, 0, 0, c.width, c.height); URL.revokeObjectURL(url);
      c.toBlob(b => b ? resolve(b) : reject(new Error('photo')), 'image/jpeg', 0.82);
    };
    img.onerror = () => { URL.revokeObjectURL(url); reject(new Error('That file is not a readable photo')); };
    img.src = url;
  });
}
async function submitReport(ev) {
  ev.preventDefault();
  const err = $('#report-err'), done = $('#report-done'); err.hidden = true; done.hidden = true;
  const type = (document.querySelector('input[name=rtype]:checked') || {}).value;
  const msg = $('#report-msg').value.trim();
  if (!type) { err.textContent = 'Choose what kind of problem it is.'; err.hidden = false; return; }
  if (type === 'other' && !msg) { err.textContent = 'Please describe the problem.'; err.hidden = false; return; }
  const fd = new FormData();
  fd.append('visitor_id', VID); fd.append('category', type); fd.append('message', msg);
  if ($('#report-enc').value) fd.append('enclosure_id', $('#report-enc').value);
  if (S.pos && S.pos.ll) { fd.append('lat', S.pos.ll[0]); fd.append('lng', S.pos.ll[1]); }
  const f = $('#report-photo').files[0];
  const btn = $('#report-send'); btn.disabled = true;
  try {
    if (f) fd.append('photo', await shrinkPhoto(f), 'photo.jpg');
    const r = await fetch('/api/public/reports', {method: 'POST', body: fd});
    const body = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(body.error || 'Could not send the report');
    done.textContent = body.urgent ? 'Sent. Staff have been alerted and will come as soon as they can.' : 'Sent. Thank you, staff will take a look.';
    done.hidden = false; $('#report-msg').value = ''; $('#report-photo').value = '';
  } catch (e) { err.textContent = e.message; err.hidden = false; }
  btn.disabled = false;
}

/* ---------- first-visit check-in ---------- */
const GROUPS = [['children', 'Children', 'Under 13', 0], ['teens', 'Teens', '13 to 17', 0], ['adults', 'Adults', '18 to 59', 1], ['seniors', 'Seniors', '60 and over', 0]];
function today() { return new Date().toISOString().slice(0, 10); }
function maybeCheckin() {
  if (SAVE.get('zoo-checkin') === today()) return;
  $('#steppers').innerHTML = GROUPS.map(([k, name, ages, def]) => `<div class="step"><div><b>${name}</b><small>${ages}</small></div>
    <div class="ctl"><button type="button" data-dec="${k}" aria-label="Fewer ${name.toLowerCase()}">-</button><output id="n-${k}" aria-live="polite">${def}</output>
    <button type="button" data-inc="${k}" aria-label="More ${name.toLowerCase()}">+</button></div></div>`).join('');
  const bump = (k, d) => { const o = $('#n-' + k); o.textContent = Math.max(0, Math.min(60, +o.textContent + d)); };
  $$('[data-inc]').forEach(b => b.onclick = () => bump(b.dataset.inc, 1));
  $$('[data-dec]').forEach(b => b.onclick = () => bump(b.dataset.dec, -1));
  $('#checkin').hidden = false;
}
async function submitCheckin(ev) {
  ev.preventDefault();
  const data = {visitor_id: VID}; GROUPS.forEach(([k]) => { data[k] = +$('#n-' + k).textContent; });
  const err = $('#ci-err'); err.hidden = true;
  try { await post('/api/public/checkin', data); SAVE.set('zoo-checkin', today()); $('#checkin').hidden = true; }
  catch (e) { err.textContent = e.message; err.hidden = false; }
}

/* ---------- SOS ---------- */
function showSosBanner(status) {
  const b = $('#sos-banner'); b.hidden = false; b.classList.toggle('seen', status !== 'open');
  b.textContent = status === 'open' ? 'Help has been requested. Staff are being alerted. Please stay where you are.'
                                    : 'Staff have seen your SOS and are on their way. Please stay where you are.';
}
async function sendSos() {
  const err = $('#sos-err'); err.hidden = true; $('#sos-send').disabled = true;
  const body = {visitor_id: VID}; if (S.pos && S.pos.ll) { body.lat = S.pos.ll[0]; body.lng = S.pos.ll[1]; }
  try {
    const r = await post('/api/public/sos', body);
    S.sosId = r.event_id; SAVE.sset('zoo-sos', String(r.event_id));
    $('#sos-confirm').hidden = true; showSosBanner('open'); pollSos();
  } catch (e) { err.textContent = e.message + ' If this keeps failing, find a staff member or call 112.'; err.hidden = false; }
  $('#sos-send').disabled = false;
}
async function pollSos() {
  clearTimeout(pollSos.t);
  if (!S.sosId) return;
  try {
    const r = await api('/api/public/sos/' + S.sosId + '?visitor_id=' + encodeURIComponent(VID));
    if (r.status === 'resolved') { S.sosId = null; SAVE.sset('zoo-sos', null); $('#sos-banner').hidden = true; snack('Your SOS has been closed by staff.'); return; }
    showSosBanner(r.status);
  } catch (e) { if (e.message === 'unknown SOS') { S.sosId = null; SAVE.sset('zoo-sos', null); $('#sos-banner').hidden = true; return; } }
  pollSos.t = setTimeout(pollSos, 5000);
}

/* ---------- tabs and start-up ---------- */
function showTab(name) {
  S.tab = name;
  $$('.panel').forEach(p => { p.hidden = p.dataset.tab !== name; });
  $$('#tabs button').forEach(b => { if (b.dataset.go === name) b.setAttribute('aria-current', 'page'); else b.removeAttribute('aria-current'); });
  if (name === 'map' && LM.ok) setTimeout(() => LM.map.invalidateSize(), 0);
  if (name === 'crowds') { renderCrowds(); }
}
async function init() {
  try { S.cfg = await api('/api/public/config'); }
  catch (e) { showGate('The guide could not load. Check your connection and refresh the page.'); return; }
  setupReport(); renderHouses();
  $$('#tabs button').forEach(b => b.onclick = () => showTab(b.dataset.go));
  $('#sheet-close').onclick = closeSheet;
  $('#sheet-go').onclick = () => startRoute(S.selected);
  $('#sheet-animals').onclick = () => { showTab('animals'); toggleHouse(S.selected); };
  $('#nav-stop').onclick = stopRoute;
  $('#nav-view').onclick = () => {
    S.follow = !S.follow;
    $('#nav-view').textContent = S.follow ? 'Show whole route' : 'Follow me';
    if (S.route) { if (S.follow) followCam(); else routeCam(); }
  };
  $('#nav-voice').onclick = () => {
    S.voice = !S.voice; $('#nav-voice').textContent = 'Voice: ' + (S.voice ? 'on' : 'off'); $('#nav-voice').setAttribute('aria-pressed', S.voice);
    if (S.voice && S.route) { S.route.said = ''; updateNav(); } else if ('speechSynthesis' in window) speechSynthesis.cancel();
  };
  $('#nav-walk').onclick = () => { if (S.walking) stopWalk(); else startWalk(); };
  $('#gate-retry').onclick = () => { S.demo = false; SAVE.sset('zoo-demo', null); startGps(); };
  $('#gate-demo').onclick = useDemo;
  $('#report-form').addEventListener('submit', submitReport);
  $('#checkin-form').addEventListener('submit', submitCheckin);
  $('#ci-skip').onclick = () => { SAVE.set('zoo-checkin', today()); $('#checkin').hidden = true; };
  $('#sos-open').onclick = () => { $('#sos-err').hidden = true; $('#sos-confirm').hidden = false; $('#sos-cancel').focus(); };
  $('#sos-cancel').onclick = () => { $('#sos-confirm').hidden = true; };
  $('#sos-send').onclick = sendSos;
  document.addEventListener('keydown', ev => { if (ev.key === 'Escape') { $('#sos-confirm').hidden = true; } });
  // tap the map to move yourself, in demo mode only
  $('#map').addEventListener('click', ev => {
    if (!S.demo) return;
    stopWalk();
    const svg = $('#map'), r = svg.getBoundingClientRect();
    const sx = cam.x + (ev.clientX - r.left) / r.width * cam.w, sy = cam.y + (ev.clientY - r.top) / r.height * cam.h;   // the map may be zoomed in
    setPosition(fromSvg(sx, sy), 'demo');
  });
  const saved = SAVE.sget('zoo-sos');
  if (saved) { S.sosId = +saved; showSosBanner('open'); pollSos(); }
  setInterval(() => { if (S.inside) refreshCrowd(); }, 5000);
  const params = new URLSearchParams(location.search);
  if (params.get('demo') === '1' || SAVE.sget('zoo-demo') === '1') useDemo(); else startGps();
}
window.addEventListener('DOMContentLoaded', init);
