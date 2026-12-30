// C-Drama Map: static data, Canvas 2D, quadtree hit-testing, no dependencies.
const COLORS = ["#338ced", "#e76624", "#00a888", "#d28e05", "#e24d8b", "#0aac23", "#9887ef", "#eb6263"];
const VOTE_STEPS = [1, 2, 3, 5, 10, 25, 50, 100, 250];
const $ = (id) => document.getElementById(id);
const canvas = $("map"), ctx = canvas.getContext("2d");
const fold = (s) => s.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "");
const el = (tag, props = {}, ...kids) => {
  const n = Object.assign(document.createElement(tag), props);
  n.append(...kids.filter((k) => k !== null && k !== undefined));
  return n;
};

let D = [], data, tree, W = 0, H = 0, dpr = 1;
let hover = -1, selected = -1, showLabels = true, matched = 0, queued = false, anim = null;
const view = { x: 0, y: 0, k: 300 }; // world centre + pixels per world unit
const home = { x: 0, y: 0, k: 300 };
const filter = { q: "", era: -1, region: -1, rating: 0, votes: 1, tags: new Set(), all: false };

// ---------- quadtree ----------
function buildTree(ids, x0, y0, x1, y1, depth = 0) {
  if (ids.length <= 12 || depth > 16) return { x0, y0, x1, y1, ids };
  const mx = (x0 + x1) / 2, my = (y0 + y1) / 2, q = [[], [], [], []];
  for (const i of ids) q[(D[i].mx > mx ? 1 : 0) + (D[i].my > my ? 2 : 0)].push(i);
  return { x0, y0, x1, y1, kids: [
    buildTree(q[0], x0, y0, mx, my, depth + 1), buildTree(q[1], mx, y0, x1, my, depth + 1),
    buildTree(q[2], x0, my, mx, y1, depth + 1), buildTree(q[3], mx, my, x1, y1, depth + 1)] };
}
function nearest(x, y, r) {
  let best = -1, bd = r * r;
  const stack = [tree];
  while (stack.length) {
    const n = stack.pop();
    const dx = Math.max(n.x0 - x, 0, x - n.x1), dy = Math.max(n.y0 - y, 0, y - n.y1);
    if (dx * dx + dy * dy > bd) continue;
    if (n.kids) { stack.push(...n.kids); continue; }
    for (const i of n.ids) {
      if (!D[i].on && !(selected >= 0 && (i === selected || D[selected].n.includes(i)))) continue;
      const d = (D[i].mx - x) ** 2 + (D[i].my - y) ** 2;
      if (d <= bd) { bd = d; best = i; }
    }
  }
  return best;
}

// ---------- view ----------
const sx = (x) => (x - view.x) * view.k + W / 2;
const sy = (y) => (y - view.y) * view.k + H / 2;
const wx = (x) => (x - W / 2) / view.k + view.x;
const wy = (y) => (y - H / 2) / view.k + view.y;
const narrow = () => innerWidth <= 760;
const radius = () => Math.min(7, Math.max(2.4, 2.9 * (view.k / home.k) ** 0.42));

function resize() {
  const atHome = Math.abs(view.k - home.k) < 1e-6 && view.x === home.x && view.y === home.y;
  W = innerWidth; H = innerHeight; dpr = Math.min(devicePixelRatio || 1, 2);
  canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  // Fit the map into the area the controls leave free.
  const left = narrow() ? 0 : 345, top = narrow() ? 110 : 0, w = W - left, h = H - top - 40;
  home.k = Math.max(60, Math.min(w, h) / 2 * 0.93);
  home.x = -left / 2 / home.k; home.y = -(top - 40) / 2 / home.k;
  if (atHome || !D.length) Object.assign(view, home);
  draw();
}
function zoomAt(px, py, f) {
  anim = null;
  const x = wx(px), y = wy(py);
  view.k = Math.min(home.k * 40, Math.max(home.k * 0.6, view.k * f));
  view.x = x - (px - W / 2) / view.k; view.y = y - (py - H / 2) / view.k;
  draw();
}
function flyTo(x, y, k) {
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) { Object.assign(view, { x, y, k }); return draw(); }
  anim = { from: { ...view }, to: { x, y, k }, t0: performance.now() };
  draw();
}

// ---------- drawing ----------
function draw() { if (!queued) { queued = true; requestAnimationFrame(paint); } }

function paint(now) {
  queued = false;
  if (!D.length) return;
  if (anim) {
    const t = Math.min(1, Math.max(0, (now - anim.t0) / 420)), e = 1 - (1 - t) ** 3;
    for (const p of ["x", "y"]) view[p] = anim.from[p] + (anim.to[p] - anim.from[p]) * e;
    view.k = anim.from.k * (anim.to.k / anim.from.k) ** e;
    if (t < 1) draw(); else anim = null;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.fillStyle = "#101114";
  ctx.fillRect(0, 0, W, H);
  const r = radius(), sel = selected >= 0 ? D[selected] : null;

  // One path per cluster and state keeps this to a handful of fill calls.
  for (const on of [false, true]) {
    ctx.globalAlpha = on ? (sel ? 0.32 : 0.88) : 0.09;
    const rr = on ? r : r * 0.8;
    for (let c = 0; c < data.clusters.length; c++) {
      ctx.fillStyle = COLORS[c % COLORS.length];
      ctx.beginPath();
      for (const d of D) {
        if (d.c !== c || d.on !== on) continue;
        const x = sx(d.mx), y = sy(d.my);
        if (x < -9 || y < -9 || x > W + 9 || y > H + 9) continue;
        ctx.moveTo(x + rr, y); ctx.arc(x, y, rr, 0, 6.2832);
      }
      ctx.fill();
    }
  }
  ctx.globalAlpha = 1;

  const boxes = [];
  named.clear();
  // Panels cover the canvas, so treat them as occupied.
  for (const id of ["controls", "detail", "similar"]) {
    if ($(id).hidden) continue;
    const b = $(id).getBoundingClientRect();
    boxes.push([b.left, b.top, b.right, b.bottom]);
  }
  if (sel) {
    const x0 = sx(sel.mx), y0 = sy(sel.my);
    ctx.lineWidth = 1.25;
    ctx.strokeStyle = "#ececef";
    sel.n.forEach((j, i) => {
      ctx.globalAlpha = j === hover ? 1 : 0.75 - 0.5 * (i / sel.n.length);
      ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(sx(D[j].mx), sy(D[j].my)); ctx.stroke();
    });
    ctx.globalAlpha = 1;
    for (const j of sel.n) dot(D[j], r + 1.2);
    dot(sel, r + 4, "#ffffff", 2.5);
    title(sel, r + 4, boxes, true);
    const dots = [sel, ...sel.n.map((j) => D[j])].map((d) => {
      const x = sx(d.mx), y = sy(d.my), q = d === sel ? r + 4 : r + 1;
      return [x - q, y - q, x + q, y + q];
    });
    boxes.push(...dots);
    // Most similar first, each at the first free side of its dot; titles with no room are skipped.
    for (const j of sel.n) neighbourTitle(D[j], r + 1.2, boxes);
    if (hover >= 0 && sel.n.includes(hover) && !named.has(hover)) title(D[hover], r + 2.5, boxes, true);
  }
  if (hover >= 0 && hover !== selected) dot(D[hover], r + 2.5, "#ffffff", 2);
  if (showLabels) labels(boxes, r, !!sel);
}
function dot(d, r, ring = "#101114", w = 2) {
  ctx.beginPath(); ctx.arc(sx(d.mx), sy(d.my), r, 0, 6.2832);
  ctx.fillStyle = COLORS[d.c % COLORS.length]; ctx.fill();
  ctx.lineWidth = w; ctx.strokeStyle = ring; ctx.stroke();
}

const fontOf = (size, weight) => `${weight} ${size}px "Segoe UI", system-ui, "PingFang SC", "Microsoft YaHei", sans-serif`;
const widths = new Map();
function measure(text, font) {
  const key = font + text;
  if (!widths.has(key)) { ctx.font = font; widths.set(key, ctx.measureText(text).width); }
  return widths.get(key);
}
// Screen-space collision: a label is drawn only where its box is free.
function place(text, cx, cy, size, weight, color, boxes, force) {
  const font = fontOf(size, weight);
  const w = measure(text, font) + 12, h = size * 1.35 + 4;
  if (weight === 650 && !force && cx > 0 && cx < W) cx = Math.max(w / 2, Math.min(W - w / 2, cx));
  const b = [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2];
  if (!force && (b[2] < 0 || b[0] > W || b[3] < 0 || b[1] > H)) return false;
  if (!force && boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return false;
  boxes.push(b);
  ctx.font = font; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
  ctx.lineWidth = 4; ctx.strokeStyle = "rgba(16,17,20,.88)"; ctx.strokeText(text, cx, cy);
  ctx.fillStyle = color; ctx.fillText(text, cx, cy);
  return true;
}
const short = (s) => (s.length > 34 ? s.slice(0, 32).trimEnd() + "…" : s);
function title(d, r, boxes, force) {
  place(short(d.t), sx(d.mx), sy(d.my) - r - 11, force ? 14 : 12, force ? 650 : 450, "#ececef", boxes, force);
}
const named = new Set();
function neighbourTitle(d, r, boxes) {
  const x = sx(d.mx), y = sy(d.my), text = short(d.t);
  if (x < 0 || y < 0 || x > W || y > H) return;
  const half = measure(text, fontOf(12, 450)) / 2 + r + 8;
  for (const [cx, cy] of [[x, y - r - 11], [x, y + r + 11], [x + half, y], [x - half, y]]) {
    if (cx - half + r < 0 || cx + half - r > W) continue;
    if (place(text, cx, cy, 12, 450, "#ececef", boxes)) { named.add(d.i); return; }
  }
}
function labels(boxes, r, quiet) {
  const z = view.k / home.k;
  const ink = quiet ? "#8b8f99" : "#ffffff";
  for (const c of data.clusters) {
    const size = narrow() ? 13 : 16;
    for (const dy of [0, -22, 22, -44, 44]) if (place(c.label, sx(c.x), sy(c.y) + dy, size, 650, ink, boxes)) break;
  }
  if (quiet) return;
  if (z > 1.5) {
    for (const s of data.subclusters) {
      if (s.n < 45 / z) continue;
      for (const dy of [0, -18, 18]) if (place(s.label, sx(s.x), sy(s.y) + dy, 13, 550, "#c9ccd3", boxes)) break;
    }
  }
  if (z > 4) {
    let n = 0;
    for (const d of byVotes) {
      if (!d.on) continue;
      const x = sx(d.mx), y = sy(d.my);
      if (x < 0 || y < 0 || x > W || y > H) continue;
      if (place(short(d.t), x, y - r - 9, 12, 450, "#b9bdc6", boxes) && ++n > 70) break;
    }
  }
}
let byVotes = [];

// ---------- filtering (never moves a dot) ----------
function apply() {
  const words = fold(filter.q).split(/\s+/).filter(Boolean), tags = [...filter.tags];
  matched = 0;
  const perTag = new Array(data.tags.length).fill(0);
  for (const d of D) {
    const base = (filter.era < 0 || d.e === filter.era) &&
      (filter.region < 0 || d.reg === filter.region) && (d.r || 0) >= filter.rating &&
      d.v >= filter.votes && words.every((w) => d.hay.includes(w));
    if (base) for (const t of d.g) perTag[t]++;
    d.on = base && (!tags.length || (filter.all ? tags.every((t) => d.g.includes(t)) : tags.some((t) => d.g.includes(t))));
    if (d.on) matched++;
  }
  const active = words.length || tags.length || filter.era >= 0 || filter.region >= 0 || filter.rating > 0 || filter.votes > 1;
  $("count").textContent = `${matched.toLocaleString("en")} / ${D.length.toLocaleString("en")} dramas`;
  $("reset").hidden = !active;
  for (const b of $("tags").children) {
    b.setAttribute("aria-pressed", filter.tags.has(+b.dataset.t));
    b.lastChild.textContent = perTag[b.dataset.t];
  }
  if (hover >= 0 && !D[hover].on) setHover(-1);
  draw();
}
function toggleTag(t) { filter.tags.has(t) ? filter.tags.delete(t) : filter.tags.add(t); apply(); }

function suggest() {
  const q = fold(filter.q.trim()), box = $("results");
  if (!q) { box.hidden = true; return; }
  const hits = [];
  for (const d of D) {
    let s = 0;
    for (const n of d.names) s = Math.max(s, n === q ? 4 : n.startsWith(q) ? 3 : n.includes(q) ? 2 : 0);
    if (s) hits.push([s, d]);
  }
  hits.sort((a, b) => b[0] - a[0] || b[1].v - a[1].v);
  box.replaceChildren(...hits.slice(0, 8).map(([, d]) => el("li", {}, el("button", {
    type: "button", onclick: () => { box.hidden = true; $("q").value = filter.q = ""; apply(); select(d.i, true); },
  }, d.t, el("small", { textContent: [d.t !== d.z && d.z, d.y].filter(Boolean).join(", ") })))));
  box.hidden = !hits.length;
}

// ---------- selection ----------
const rate = (d) => `Bangumi ${d.r ? `${d.r.toFixed(1)} / 10` : "unrated"} · ${d.v.toLocaleString("en")} ${d.v === 1 ? "vote" : "votes"}`;

let hadFilters = false;
function foldedHeight() {
  const f = $("filters"), was = f.hidden;
  f.hidden = true;
  const h = $("controls").offsetHeight;
  f.hidden = was;
  return h;
}
function select(i, fly, push = true) {
  const wasOpen = selected >= 0;
  selected = i;
  setHover(-1);
  document.body.classList.toggle("selected", i >= 0);
  $("detail").hidden = $("similar").hidden = i < 0;
  // Filters fold away while a drama is open; reopening them overlays the details.
  if (i >= 0 && !wasOpen) { hadFilters = !$("filters").hidden; foldFilters(true); }
  if (i < 0 && hadFilters) { hadFilters = false; foldFilters(false); }
  if (i >= 0) $("detail").style.top = narrow() ? "" : `${$("controls").offsetTop + foldedHeight() + 8}px`;
  if (push) history.replaceState(null, "", i < 0 ? location.pathname : `#${D[i].id}`);
  if (i < 0) return draw();
  const d = D[i], color = COLORS[d.c % COLORS.length], ext = { target: "_blank", rel: "noopener" };
  const box = $("detail");
  box.style.setProperty("--c", color);
  const zh = (tag, props) => el(tag, { lang: "zh", ...props });
  box.replaceChildren(
    el("button", { className: "close", type: "button", ariaLabel: "Close details", textContent: "×", onclick: () => select(-1) }),
    el("div", { className: "card" },
      el("h2", { textContent: d.t }),
      d.t !== d.z ? zh("p", { className: "zh", textContent: d.z }) : null,
      el("p", { className: "where", textContent: data.clusters[d.c].label })),
    el("div", { className: "body" },
      el("div", { className: "facts" }, d.y ? el("span", { textContent: d.y }) : null,
        el("span", { className: "badge", textContent: data.eras[d.e] }), el("span", { textContent: rate(d) })),
      el("div", { className: "chips" }, ...d.g.map((t) => el("button", {
        type: "button", className: "chip", textContent: data.tags[t], title: "Filter the map by this tag",
        onclick: () => toggleTag(t) }))),
      d.oe ? el("p", { textContent: d.oe }) : zh("p", { textContent: d.o }),
      d.oe ? el("details", { className: "origin" }, el("summary", { textContent: "Original Chinese synopsis" }),
        zh("p", { textContent: d.o })) : null,
      d.mt ? el("p", { className: "note", textContent: "No official English title found; this one is a machine translation." }) : null,
      d.a.length ? el("p", { className: "alias", textContent: `Also known as: ${d.a.slice(0, 6).join(", ")}` }) : null,
      el("div", { className: "links" },
        el("a", { href: `https://bgm.tv/subject/${d.id}`, textContent: "Bangumi", ...ext }),
        el("a", { href: `https://mydramalist.com/search?q=${encodeURIComponent(d.mt ? d.z : d.t)}`, textContent: "Search MyDramaList", ...ext }))));
  box.scrollTop = 0;
  const list = el("ol", {}, ...d.n.map((j, k) => {
    const o = D[j];
    const b = el("button", { type: "button", onclick: () => select(j, true),
      onmouseenter: () => { hover = j; draw(); }, onmouseleave: () => { hover = -1; draw(); } },
      el("i"), el("span", {}, o.t, el("small", { textContent: [o.t !== o.z && o.z, o.y].filter(Boolean).join(", ") })),
      el("span", { className: "score", textContent: d.s[k].toFixed(2) }));
    b.style.setProperty("--c", COLORS[o.c % COLORS.length]);
    return el("li", {}, b);
  }));
  $("similar").replaceChildren(el("h2", { textContent: "Similar dramas" }), list);
  if (fly) {
    const k = Math.max(view.k, home.k * 1.6);
    flyTo(d.mx - (narrow() ? 0 : 20 / k), d.my + (narrow() ? H * 0.12 / k : 0), k);
  } else draw();
}

function setHover(i, px, py) {
  if (i !== hover) { hover = i; draw(); }
  const tip = $("tip");
  canvas.classList.toggle("over", i >= 0);
  tip.hidden = i < 0;
  if (i < 0) return;
  const d = D[i];
  tip.replaceChildren(el("b", { textContent: d.t }),
    d.t !== d.z ? el("span", { lang: "zh", textContent: d.z }) : "",
    el("div", { textContent: [d.y, data.eras[d.e], rate(d)].filter(Boolean).join(", ") }),
    el("div", { textContent: d.g.map((t) => data.tags[t]).join(", ") }));
  const b = tip.getBoundingClientRect();
  tip.style.left = `${px + 16 + b.width > W ? px - b.width - 12 : px + 16}px`;
  tip.style.top = `${Math.max(6, Math.min(py + 14, H - b.height - 6))}px`;
}

// ---------- input ----------
const pointers = new Map();
let moved = 0;
canvas.addEventListener("pointerdown", (e) => {
  canvas.setPointerCapture(e.pointerId);
  pointers.set(e.pointerId, [e.clientX, e.clientY]);
  if (pointers.size === 1) moved = 0;
  $("results").hidden = true;
});
canvas.addEventListener("pointermove", (e) => {
  const p = pointers.get(e.pointerId);
  if (!p) return setHover(nearest(wx(e.clientX), wy(e.clientY), (radius() + 6) / view.k), e.clientX, e.clientY);
  const before = [...pointers.values()].map((q) => [...q]);
  p[0] = e.clientX; p[1] = e.clientY;
  if (pointers.size === 1) {
    moved += Math.abs(p[0] - before[0][0]) + Math.abs(p[1] - before[0][1]);
    if (moved < 5) return;
    anim = null;
    canvas.classList.add("drag"); setHover(-1);
    view.x -= (p[0] - before[0][0]) / view.k; view.y -= (p[1] - before[0][1]) / view.k;
    draw();
  } else if (pointers.size === 2) {
    moved = 99;
    const now = [...pointers.values()], gap = (q) => Math.hypot(q[0][0] - q[1][0], q[0][1] - q[1][1]);
    const mid = (q, a) => (q[0][a] + q[1][a]) / 2;
    view.x -= (mid(now, 0) - mid(before, 0)) / view.k; view.y -= (mid(now, 1) - mid(before, 1)) / view.k;
    zoomAt(mid(now, 0), mid(now, 1), gap(now) / Math.max(1, gap(before)));
  }
});
const release = (e) => {
  const had = pointers.delete(e.pointerId);
  canvas.classList.remove("drag");
  if (e.type !== "pointerup" || !had || moved >= 5) return;
  const slack = e.pointerType === "touch" ? 16 : 6;
  const i = nearest(wx(e.clientX), wy(e.clientY), (radius() + slack) / view.k);
  if (i >= 0 || selected >= 0) select(i, false);
};
canvas.addEventListener("pointerup", release);
canvas.addEventListener("pointercancel", release);
canvas.addEventListener("pointerleave", () => { if (!pointers.size) setHover(-1); });
canvas.addEventListener("wheel", (e) => {
  e.preventDefault();
  const step = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
  zoomAt(e.clientX, e.clientY, Math.exp(-Math.max(-120, Math.min(120, step)) * (e.ctrlKey ? 0.01 : 0.0022)));
}, { passive: false });
addEventListener("keydown", (e) => {
  const typing = e.target.matches("input[type=search], select");
  if (e.key === "Escape") {
    if (!$("results").hidden) $("results").hidden = true;
    else if (selected >= 0) select(-1);
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "l" || e.key === "L") { showLabels = !showLabels; draw(); }
  else if (e.key === "/") { e.preventDefault(); $("q").focus(); }
  else if (e.key === "+" || e.key === "=") zoomAt(W / 2, H / 2, 1.4);
  else if (e.key === "-") zoomAt(W / 2, H / 2, 1 / 1.4);
  else if (e.key === "0") flyTo(home.x, home.y, home.k);
});
addEventListener("resize", resize);

$("q").addEventListener("input", (e) => { filter.q = e.target.value; suggest(); apply(); });
$("q").addEventListener("focus", suggest);
$("q").addEventListener("keydown", (e) => { if (e.key === "Enter") $("results").querySelector("button")?.click(); });
$("era").addEventListener("change", (e) => { filter.era = data.eras.indexOf(e.target.value); apply(); });
$("region").addEventListener("change", (e) => { filter.region = data.regions.indexOf(e.target.value); apply(); });
$("rating").addEventListener("input", (e) => {
  filter.rating = +e.target.value; $("ratingOut").textContent = filter.rating ? `${filter.rating}+` : "Any"; apply(); });
$("votes").addEventListener("input", (e) => {
  filter.votes = VOTE_STEPS[e.target.value]; $("votesOut").textContent = `${filter.votes}+`; apply(); });
for (const b of document.querySelectorAll(".seg button")) b.addEventListener("click", () => {
  filter.all = b.dataset.mode === "all";
  for (const o of document.querySelectorAll(".seg button")) o.setAttribute("aria-pressed", o === b);
  apply();
});
$("reset").addEventListener("click", () => {
  Object.assign(filter, { q: "", era: -1, region: -1, rating: 0, votes: 1 }); filter.tags.clear();
  $("q").value = ""; $("era").value = ""; $("region").value = ""; $("rating").value = 0; $("votes").value = 0;
  $("ratingOut").textContent = "Any"; $("votesOut").textContent = "1+"; $("results").hidden = true;
  apply();
});
$("collapse").addEventListener("click", () => foldFilters(!$("filters").hidden));
function foldFilters(hide) {
  $("filters").hidden = hide;
  $("collapse").textContent = hide ? "Show filters" : "Hide filters";
  $("collapse").setAttribute("aria-expanded", !hide);
  draw();
}

// ---------- start ----------
try {
  const res = await fetch("/dramas.json");
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  data = await res.json();
  D = data.dramas;
  D.forEach((d, i) => {
    d.i = i; d.mx = d.p[0]; d.my = d.p[1]; d.on = true;
    d.names = [d.t, d.z, ...d.a].map(fold);
    d.hay = [...d.names, ...d.g.map((t) => fold(data.tags[t])), fold(data.eras[d.e]), fold(d.o), fold(d.oe || "")].join("\n");
  });
  byVotes = [...D].sort((a, b) => b.v - a.v);
  tree = buildTree(D.map((d) => d.i), -1.01, -1.01, 1.01, 1.01);
  const freq = data.tags.map((_, t) => D.filter((d) => d.g.includes(t)).length);
  $("tags").append(...data.tags.map((t, i) => i).filter((i) => freq[i]).sort((a, b) => freq[b] - freq[a]).map((i) => {
    const b = el("button", { type: "button", className: "chip", onclick: () => toggleTag(i) }, data.tags[i], el("span"));
    b.dataset.t = i;
    return b;
  }));
  if (narrow()) foldFilters(true);
  Object.assign(view, home);
  resize();
  apply();
  const linked = D.findIndex((d) => `#${d.id}` === location.hash);
  if (linked >= 0) select(linked, true);
} catch (err) {
  $("count").textContent = "Couldn't load the drama data. Reload to try again.";
  console.error(err);
}
