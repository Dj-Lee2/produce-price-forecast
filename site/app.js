"use strict";
// 농산물 시세 예측 — 결과 JSON을 받아 화면에서 바로 집계한다(서버 계산 없음).

const COLORS = {
  last: "#9aa3b5", median7: "#5d6882", seasonal: "#8c6d1f", analog: "#b0569c", ets: "#2a8fbd",
  ridge_vol: "#6b8e23", lgbm_price: "#e07b39", lgbm_vol: "#c0392b", lgbm_phase: "#7b2cbf",
  ens_mean: "#1d7a46", dow: "#e11d48", ens_gate: "#e08a2e", ens_final: "#b45309",
  decomp: "#0f766e", lgbm_global: "#d946ef", lgbm_daily: "#ca8a04", ens_median: "#65a30d", chronos: "#ea580c", hybrid: "#0891b2",
};
// 기본으로 보이는 모델: 기준선 + 단일 모델 12개 + 최종 예측(과 그 구성 조합 2개). 단순 평균 조합·직전 값은 모델 고르기에서 켠다.
const DEFAULT_ON = ["median7", "dow", "seasonal", "analog", "ets", "decomp", "ridge_vol", "lgbm_price", "lgbm_vol", "lgbm_phase", "lgbm_global", "lgbm_daily", "hybrid", "chronos", "ens_gate", "ens_median", "ens_final"];
// 최종 예측을 이루는 조합(표에서 최종 예측 바로 아래 구성 행으로 둔다)
const PARTS = ["ens_gate", "ens_median"];
// 화면 묶음(위 탭) → 보기
const GROUPS = { today: ["today"], eco: ["eco"], perf: ["live", "board", "horizon", "time", "cover"], explore: ["explore"], lab: ["lab"], notes: ["method", "phase"] };
const VIEW_NAME = { live: "발표 예측 성적표", board: "품목별 순위", horizon: "기간별 오차", time: "시기별 오차", cover: "예측구간", method: "공부 노트", phase: "작형별 반입" };
const AVG_NAME = () => `${S.meta.items.length}품목 평균`;
const groupOf = (v) => Object.keys(GROUPS).find((g) => GROUPS[g].includes(v));
const PHASE_NAMES = {
  cabbage_highland: "고냉지배추", cabbage_winter: "월동배추", cabbage_spring: "봄배추", cabbage_autumn: "김장(가을)배추",
  cabbage_summer: "여름배추", cabbage_stored: "저장배추",
  radish_highland: "고냉지무", radish_winter: "월동무", radish_spring: "봄무", radish_autumn: "가을무", radish_summer: "여름무", radish_stored: "저장무",
  onion_early: "조생양파", onion_midlate: "중만생양파", onion_stored: "저장양파", onion_general: "양파(일반)", onion_import: "양파(수입)",
  garlic_peeled_namdo: "깐마늘 남도", garlic_peeled_daeseo: "깐마늘 대서", garlic_peeled_hanji: "깐마늘 한지", garlic_peeled_import: "깐마늘(수입)",
  pepper_dried_import: "건고추(수입)",
};
const PHASE_COLORS = ["#4f79b7", "#9db8e0", "#d9894a", "#f0c08f", "#5f9a6e", "#a7cfa5", "#9a8bc4"];
const HG = {
  short: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], mid: [10, 11], all: [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11],
  h1: [0], h5: [4], h10: [9], s2: [10], s3: [11],
};


// 품목 선택은 사이트 전체가 함께 쓴다: item = 품목 하나만 보는 화면, itemAll = '전체 품목 평균'도 고를 수 있는 화면
const S = { meta: null, items: {}, today: {}, todayInfo: null, models: new Set(DEFAULT_ON), tab: "today", explore: { idx: null },
  item: "cabbage", itemAll: "__all", lastView: {}, boardSort: -1 };
const $ = (id) => document.getElementById(id);
const fmt = (x, d = 1) => (x == null || !isFinite(x) ? "–" : x.toFixed(d));
const won = (x) => (x == null || !isFinite(x) ? "–" : Math.round(x).toLocaleString("ko-KR"));

// ------------------------------------------------------------------ 불러오기
// 첫 화면(가격 예측)은 작은 today.json만 받는다(build_today.py: 품목마다 최신 기준일 + 미리 계산한 정확도).
// 품목별 전체 결과(item_*.json, 품목당 약 1.7MB 압축)는 그 자료가 필요한 화면을 처음 열 때 받는다.
const getJson = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(`${u} ${r.status}`); return r.json(); });

// 오류 안내: 브라우저 원문(Failed to fetch 등)은 보이지 않고, 무엇이 안 됐는지 + 왜 + 다시 시도 단추
function errReason(e) {
  const m = String((e && e.message) || "");
  const st = (m.match(/ (\d{3})$/) || [])[1];
  if (st === "404") return "자료 파일을 찾지 못했습니다.";
  if (st) return `서버가 잠시 응답하지 않습니다(오류 ${st}).`;
  if (/failed to fetch|networkerror|load failed|network/i.test(m)) return "인터넷 연결이 불안정합니다.";
  if (e instanceof SyntaxError) return "서버가 잠시 응답하지 않습니다.";
  return /[가-힣]/.test(m) ? m : "";
}
function showError(el, what, e, retry) {
  el.innerHTML = `<span>${esc([what, e && errReason(e), e && "잠시 뒤 다시 시도해 주세요."].filter(Boolean).join(" "))}</span>` +
    (retry ? ' <button type="button" class="btn gray sm retry">다시 시도</button>' : "");
  el.hidden = false;
  if (retry) el.querySelector(".retry").addEventListener("click", retry, { once: true });
}

async function boot() {
  const ld = $("loading");
  ld.textContent = "자료를 불러오는 중…"; ld.hidden = false;
  const [meta, today] = await Promise.all([getJson("data/meta.json"), getJson("data/today.json")]);
  getJson("data/kamis_recent.json").then((k) => { S.kamis = k; if (S.tab === "today") renderChain(); }).catch(() => {});  // 참고 정보: 없어도 첫 화면은 뜬다
  S.meta = meta;
  S.todayInfo = today;
  today.items.forEach((x) => { S.today[x.key] = x; });
  const h = today.header;
  $("dataNote").innerHTML = [`농넷 전국 도매시장 평균 경락가(원/kg)`, `${h.start} ~ ${h.end}`,
    `평가 ${S.meta.eval_start}부터`, `${term("이상치")} ${h.removed}일 제외`, `계산 ${S.meta.generated}`].map((x) => `<span>${x}</span>`).join(" · ");
  if (!S.controlsReady) { setupControls(today.years); S.controlsReady = true; }
  ld.hidden = true;
  render();
}
function start() {
  boot().catch((e) => {
    document.querySelectorAll(".tab").forEach((t) => { t.hidden = true; });
    showError($("loading"), "첫 화면 자료를 받지 못했습니다.", e, start);
  });
}

const LOADS = {};
function loadItem(k) {
  if (!LOADS[k]) {
    LOADS[k] = getJson(`data/item_${k}.json`).then((it) => {
      it.mask = buildMask(it);
      it.originDate = it.origins.map((s) => new Date(s + "T00:00:00"));
      S.items[it.key] = it;
      return it;
    }).catch((e) => { delete LOADS[k]; throw e; });
  }
  return LOADS[k];
}
const ALL_ITEMS = () => S.meta.items.map((x) => x.key);
// 화면마다 필요한 품목별 전체 결과(가격 예측·모델 실험·공부 노트는 없음)
const NEEDS = { board: ALL_ITEMS, horizon: ALL_ITEMS, time: ALL_ITEMS, cover: ALL_ITEMS, explore: () => [S.item], phase: () => [phaseKey()], live: () => [S.item] };
// 작형별 반입: 작형(품종) 비중 자료가 있는 품목만(추가 품목은 한 품종 계열이라 없음) — 고른 품목에 없으면 첫 품목을 보여 준다
const phaseKey = () => ((S.meta.items.find((x) => x.key === S.item) || {}).phase === false ? S.meta.items.find((x) => x.phase !== false).key : S.item);

function buildMask(it) {
  // 모든 모형이 예측을 냈고 정답이 확정된 칸만 비교한다(모형마다 다른 칸을 세지 않게).
  const ms = S.meta.models.map((m) => m.id).filter((m) => it.pred[m]);
  return it.target.map((row, i) => row.map((t, j) => t != null && t > 0 && ms.every((m) => it.pred[m][i][j] != null)));
}

// ------------------------------------------------------------------ 조건
function setupControls(years) {
  const p = $("period");
  p.innerHTML = `<option value="all">전체 (${S.meta.eval_start.slice(0, 7)}~)</option><option value="last12">최근 12개월</option>` +
    years.map((y) => `<option value="${y}">${y}년</option>`).join("");
  const box = $("modelChecks");
  box.innerHTML = S.meta.models.map((m) =>
    `<label title="${esc(m.desc || "")}"><input type="checkbox" value="${m.id}" ${S.models.has(m.id) ? "checked" : ""}${m.desc ? ` aria-describedby="md-${m.id}"` : ""}>` +
    `<span class="swatch" style="background:${COLORS[m.id]}"></span>${nbHy(esc(m.name))}</label>${m.desc ? `<span id="md-${m.id}" hidden>${esc(m.desc)}</span>` : ""}`).join("");
  box.addEventListener("change", (e) => {
    if (e.target.checked) S.models.add(e.target.value); else S.models.delete(e.target.value);
    render();
  });
  // 품목 고르기: 회색 알약 묶음(.seg[data-item]) — 고른 품목은 모든 화면이 함께 쓴다
  document.querySelectorAll(".seg[data-item]").forEach((seg) => {
    const opts = (seg.dataset.noall ? [] : [{ key: "__all", name: AVG_NAME() }]).concat(S.meta.items.filter((x) => seg.dataset.item !== "pItem" || x.phase !== false));
    seg.innerHTML = opts.map((x) => `<button type="button" data-v="${x.key}" aria-pressed="false">${x.name}</button>`).join("");
    seg.addEventListener("click", (e) => {
      const b = e.target.closest("button[data-v]");
      if (!b) return;
      const v = b.dataset.v;
      if (v !== S.item && v !== "__all") S.explore.idx = null;
      S.itemAll = v;
      if (v !== "__all") S.item = v;
      writeHash();
      render();
    });
  });
  $("ecoItem").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (!b) return;
    if (S.meta.items.some((x) => x.key === b.dataset.v)) { if (b.dataset.v !== S.item) S.explore.idx = null; S.item = S.itemAll = b.dataset.v; }
    writeHash(); render();
  });
  $("ecoRank").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (!b || b.disabled) return;
    ECO.rank = b.dataset.v; render();
  });
  ["period", "hgroup", "metric", "moves", "tWin", "pYears"].forEach((id) => $(id).addEventListener("change", render));
  $("eSlider").addEventListener("input", () => { S.explore.idx = +$("eSlider").value; render(); });
  $("eDateIn").addEventListener("change", () => {  // 날짜 직접 입력: 그 날짜 이후 첫 기준일(없으면 가장 최근)
    const it = S.items[S.item], v = $("eDateIn").value; if (!it || !v) return;
    let k = it.origins.findIndex((d) => d >= v); if (k < 0) k = it.origins.length - 1;
    S.explore.idx = k; render();
  });
  $("ePrev").addEventListener("click", () => { S.explore.idx = Math.max(0, (S.explore.idx ?? 0) - 1); render(); });
  $("eNext").addEventListener("click", () => { S.explore.idx = Math.min(+$("eSlider").max, (S.explore.idx ?? 0) + 1); render(); });
  $("eLatest").addEventListener("click", () => { S.explore.idx = +$("eSlider").max; render(); });
  $("bCols").querySelectorAll("button").forEach((b) => b.addEventListener("click", () => {  // 휴대폰 순위 표: 요약(전체 품목 평균·기준선 대비) / 품목별 열
    $("bCols").querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    $("boardTable").classList.toggle("items-on", b.dataset.v === "items");
  }));
  $("boardTable").addEventListener("click", (e) => {  // 순위 표 머리글: 품목 이름을 누르면 그 품목 오차가 낮은 순, '전체 품목 평균'을 누르면 원래 순서
    const b = e.target.closest("button[data-sort]"); if (!b) return;
    S.boardSort = +b.dataset.sort; renderBoard();
    const nb = $("boardTable").querySelector(`button[data-sort="${S.boardSort}"]`); if (nb) nb.focus();
  });
  $("eMode").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (!b) return;
    S.explore.mode = b.dataset.v; render();
  });
  $("eTools").addEventListener("click", (e) => {
    const b = e.target.closest("[data-pick]"); if (!b) return;
    const it = S.items[S.item];
    const { rows } = rankModels(it, S.explore.idx, selectedModels());
    const ids = rows.map((r) => r.m.id);
    S.explore.checked = new Set(b.dataset.pick === "all" ? ids : b.dataset.pick === "top3" ? ids.slice(0, 3) : []);
    saveChecked(); render();
  });
  document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    const g = b.dataset.group;
    setView(S.lastView[g] || GROUPS[g][0], false, true);
  }));
  // 위 탭: 화살표·Home·End로 옮기면 바로 그 화면을 연다(선택된 탭만 Tab 순서에 들어감)
  document.querySelector(".tabs [role=tablist]").addEventListener("keydown", (e) => {
    const tabs = [...document.querySelectorAll('.tabs [role="tab"]')];
    const i = tabs.indexOf(document.activeElement);
    const k = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: tabs.length - 1 }[e.key];
    if (i < 0 || k == null || e.altKey || e.ctrlKey || e.metaKey) return;
    e.preventDefault();
    const t = tabs[(k + tabs.length) % tabs.length];
    t.focus(); t.click();
  });
  $("subSeg").addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (b) setView(b.dataset.v, false, true);
  });
  // 모델 실험 단추는 설정(api/schema)을 못 받아도 눌리게 바로 연결한다 — 누르면 설정부터 다시 받는다
  $("labRun").addEventListener("click", labRun);
  $("labReset").addEventListener("click", () => { if (!LAB.schema) return; LAB.params = labDefaults(LAB.model); drawParams(); });
  $("labClear").addEventListener("click", () => {
    const n = JSON.parse(localStorage.getItem(RUNS_KEY) || "[]").length;
    if (!confirm(`실행 기록 ${n}건을 지울까요? 지운 기록은 되돌릴 수 없습니다.`)) return;
    localStorage.removeItem(RUNS_KEY); drawHistory();
  });
  // 주소: #보기?item=품목&avg=1  (예전 주소 #horizon 등도 그대로 열린다)
  // 탭·보기를 옮길 때만 방문 기록을 남기고(뒤로 가기 = 앞 화면), 품목·조건은 주소만 바꾼다
  applyHash(true);
  addEventListener("popstate", () => applyHash());
  addEventListener("hashchange", () => applyHash());
}

let lastHash = "";
function applyHash(first) {
  if (!first && location.hash === lastHash) return;  // popstate·hashchange가 함께 오면 한 번만
  const [hv, q] = location.hash.slice(1).split("?");
  const qs = new URLSearchParams(q || "");
  const it = qs.get("item");
  if (S.meta.items.some((x) => x.key === it)) {
    if (it !== S.item) S.explore.idx = null;
    S.item = it; S.itemAll = qs.get("avg") === "1" ? "__all" : S.item;
  }
  setView(groupOf(hv) ? hv : "today", first);
}

function writeHash(push) {
  const q = new URLSearchParams({ item: S.item });
  if (S.itemAll === "__all") q.set("avg", "1");
  const h = `#${S.tab}?${q}`;
  if (location.hash !== h) history[push ? "pushState" : "replaceState"](null, "", h);
  lastHash = location.hash;
}

function setView(v, quiet, push) {
  push = push && v !== S.tab;
  S.tab = v;
  const g = groupOf(v);
  S.lastView[g] = v;
  document.querySelectorAll('.tabs [role="tab"]').forEach((x) => {
    const xg = x.dataset.group, on = xg === g;
    x.setAttribute("aria-selected", on ? "true" : "false");
    x.tabIndex = on ? 0 : -1;
    x.setAttribute("aria-controls", `tab-${on ? v : S.lastView[xg] || GROUPS[xg][0]}`);
  });
  const views = GROUPS[g];
  $("subnav").hidden = views.length < 2;
  $("subSeg").setAttribute("aria-label", g === "perf" ? "모델 성능 보기" : "자료·노트 보기");
  $("subSeg").innerHTML = views.length < 2 ? "" : views.map((x) => `<button type="button" data-v="${x}" aria-pressed="${x === v}">${VIEW_NAME[x]}</button>`).join("");
  document.querySelectorAll(".tab").forEach((t) => { t.hidden = t.id !== `tab-${v}`; });
  writeHash(push);
  if (!quiet) render();
}

function syncItemSegs() {
  document.querySelectorAll(".seg[data-item]").forEach((seg) => {
    const cur = seg.dataset.noall ? S.item : S.itemAll;
    seg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === cur)));
  });
}

function periodFilter(it) {
  const v = $("period").value;
  if (v === "all") return () => true;
  if (v === "last12") {
    const end = it.originDate.at(-1);
    const start = new Date(end); start.setFullYear(start.getFullYear() - 1);
    return (i) => it.originDate[i] > start;
  }
  return (i) => it.origins[i].startsWith(v);
}

function selectedModels() {
  return S.meta.models.filter((m) => S.models.has(m.id));
}

// ------------------------------------------------------------------ 집계
function moveThresholds(it) {
  // 품목·기간별로 '기준일 가격 대비 실제 변동폭'의 상위 20% 경계(평가 기간 전체 기준)
  if (it.moveQ) return it.moveQ;
  it.moveQ = S.meta.horizons.map((_, j) => {
    const v = [];
    for (let i = 0; i < it.target.length; i++) if (it.mask[i][j]) v.push(Math.abs(Math.log(it.target[i][j] / it.history.price[it.origin_idx[i]])));
    v.sort((a, b) => a - b);
    return v.length ? v[Math.floor(v.length * 0.8)] : Infinity;
  });
  return it.moveQ;
}

function moveOk(it, i, j, mode) {
  if (mode === "all") return true;
  const big = Math.abs(Math.log(it.target[i][j] / it.history.price[it.origin_idx[i]])) >= moveThresholds(it)[j];
  return mode === "big" ? big : !big;
}

function errors(it, model, hs, filt, metric, mode = $("moves").value) {
  // 칸마다 절대 백분율 오차 |예측/실제-1|
  const out = [];
  const P = it.pred[model];
  for (let i = 0; i < it.target.length; i++) {
    if (!filt(i)) continue;
    for (const j of hs) {
      if (!it.mask[i][j] || !moveOk(it, i, j, mode)) continue;
      out.push(Math.abs(P[i][j] / it.target[i][j] - 1));
    }
  }
  return out;
}

function summarize(e, metric) {
  if (!e.length) return NaN;
  if (metric === "mdape") {
    const s = [...e].sort((a, b) => a - b);
    return 100 * s[Math.floor(s.length / 2)];
  }
  if (metric === "rmspe") return 100 * Math.sqrt(e.reduce((a, b) => a + b * b, 0) / e.length);
  return (100 * e.reduce((a, b) => a + b, 0)) / e.length;
}

function score(itemKey, model, hs, metric) {
  if (itemKey === "__all") {
    const v = S.meta.items.map((x) => score(x.key, model, hs, metric));
    return v.reduce((a, b) => a + b, 0) / v.length;
  }
  const it = S.items[itemKey];
  return summarize(errors(it, model, hs, periodFilter(it), metric), metric);
}

function coverage(model, hs) {
  let hit = 0, n = 0, width = 0;
  const mode = $("moves").value;
  for (const x of S.meta.items) {
    const it = S.items[x.key];
    const f = periodFilter(it);
    for (let i = 0; i < it.target.length; i++) {
      if (!f(i)) continue;
      for (const j of hs) {
        const lo = it.lo[model][i][j], hi = it.hi[model][i][j], t = it.target[i][j], p = it.pred[model][i][j];
        if (!it.mask[i][j] || lo == null || hi == null || !moveOk(it, i, j, mode)) continue;
        n++; if (t >= lo && t <= hi) hit++;
        width += (hi - lo) / p;
      }
    }
  }
  return { cov: n ? (100 * hit) / n : NaN, width: n ? (100 * width) / n : NaN, n };
}

function fixedCover(model) {
  // 전체 평가 기간·12개 기간 기준(서버 계산), 전체 품목 표본 가중 평균
  let hit = 0, n = 0;
  S.meta.items.forEach((x) => { const v = (S.items[x.key].cover_fixed || {})[model]; if (v) { hit += v[0] * v[1]; n += v[1]; } });
  return n ? hit / n : NaN;
}

// ------------------------------------------------------------------ 그리기 도구
function scale(d0, d1, r0, r1) {
  const k = (r1 - r0) / (d1 - d0 || 1);
  return (x) => r0 + (x - d0) * k;
}
function niceTicks(lo, hi, n = 5) {
  const span = hi - lo || 1;
  const step0 = span / n;
  const mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= step0) || step0;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}
// 차트 색·축 — '여러 방법은 어떻게 보나요?' 카드의 말투: 남색 하나로 강조, 옅은 남색 띠, 회색 트랙, 나머지는 옅게
// 10-16 대비 강화: 옅은 선·판·눈금 글자를 한 단계씩 진하게
// 차트 색(10-18 C안): navy = 예측·예측구간·강조(호박색 #b45309, 이름은 유지), navy2 = 지난 예측·둘째 강조, ink = 실제 가격 선. style.css --navy·--navy-2·--navy-soft·--ink와 같은 값.
const CH = { navy: "#b45309", navy2: "#c9731a", soft: "rgba(180,83,9,.18)", ink: "#1d2433", axis: "#5f6879", grid: "#e1e6ed", base: "#7d879a", mute: "#8a94a6", track: "#f2f4f8", track2: "#e1e6ee" };
// 값 범위에 위아래 여유(8%)를 주고 눈금 간격에 맞춰 넓힌 축
function niceDomain(lo, hi, n = 5, opts = {}) {
  if (opts.zero) lo = 0;
  const span = (hi - lo) || Math.abs(hi) || 1;
  let a = opts.zero ? 0 : lo - span * 0.03, b = hi + span * 0.03;
  const step0 = (b - a) / n, mag = 10 ** Math.floor(Math.log10(step0));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((x) => x >= step0) || step0;
  a = Math.floor(a / step) * step; b = Math.ceil(b / step) * step;
  if (opts.zero || lo >= 0) a = Math.max(0, a);
  const ticks = []; for (let v = a; v <= b + step * 1e-6; v += step) ticks.push(+v.toFixed(10));
  return { lo: a, hi: b, ticks };
}
// 세로축 글자 폭에 맞춘 왼쪽 여백
const padLeft = (labels, fs = 14) => Math.ceil(Math.max(...labels.map((l) => String(l).length)) * fs * 0.6) + 22;
function yAxis(pad, W, y, ticks, f) {
  return ticks.map((t) => `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(t)}" y2="${y(t)}" stroke="${CH.grid}"/><text x="${pad.l - 12}" y="${y(t) + 5}" text-anchor="end" font-size="14" fill="${CH.axis}">${f(t)}</text>`).join("");
}
const xLabel = (x, yy, t, anchor = "middle") => `<text x="${x}" y="${yy}" text-anchor="${anchor}" font-size="14" fill="${CH.axis}">${t}</text>`;

function svgSize(svg) {
  const r = svg.getBoundingClientRect();
  return { W: Math.max(320, r.width), H: Math.max(240, r.height) };
}
const hasJong = (w) => { const ch = String(w).replace(/[^가-힣]/g, "").slice(-1); return ch ? (ch.charCodeAt(0) - 0xac00) % 28 > 0 : false; };
const iga = (w) => w + (hasJong(w) ? "이" : "가");
const REDUCED = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
const esc = (s) => String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

function legend(el, ms) {
  el.innerHTML = ms.map((m) => `<span><span class="swatch" style="background:${COLORS[m.id] || m.color}"></span>${nbHy(esc(m.name))}</span>`).join("");
}



// ------------------------------------------------------------------ 용어 풀이: 밑줄 점선 낱말을 누르면 짧은 설명
const GLOSS = {
  "평년": "최근 5년(올해 제외) 같은 순의 물량 가중 평균 경락가 가운데 가장 높은 해와 가장 낮은 해를 뺀 3년 평균. 농넷·KAMIS와 같은 방식이며, 이 사이트는 이상치 날을 빼고 계산해 농넷 화면 값과 다를 수 있습니다.",
  "기준가격": "직전 7거래일 경락가의 중앙값. 이 값을 그대로 앞으로의 가격으로 쓰는 것이 기준선 예측입니다.",
  "7일 중앙값": "기준선 예측. 직전 7거래일 경락가의 중앙값을 모든 예측 기간에 그대로 쓰는 단순 예측으로, 다른 모델은 이보다 MAPE가 낮아야 의미가 있습니다.",
  "성과 기반 예측 조합": "매달, 지난 12개월 MAPE가 가장 낮은 모델 3개를 골라 오차 역수 가중과 균등 가중을 반씩(수축 λ=0.5) 섞은 예측 조합(상위 선택·수축: Timmermann 2006; 성과 기반 가중의 국내 사례: 한은수 외 2025).",
  "예측 조합": "여러 모델의 예측치를 가중 결합해 하나의 예측치를 만드는 방법(forecast combination). 개별 모델의 오차가 서로 상쇄되어 평균 오차가 줄어드는 경우가 많습니다.",
  "MAPE": "평균 절대 백분율 오차. |예측 − 실제| ÷ 실제의 평균이며 낮을수록 정확합니다.",
  "80% 예측구간": "실제 가격이 80% 확률로 들어오도록 만든 하한~상한. 지난 12개월 오차의 분위수로 폭을 정하고, 적응형 컨포멀 추론(ACI)으로 매일 보정합니다.",
  "거래일": "도매시장 경매가 열린 날. 일요일·명절 휴장은 빠집니다. 10거래일 ≈ 달력으로 12일 안팎.",
  "순": "한 달을 셋으로 나눈 것: 상순(1~10일)·중순(11~20일)·하순(21일~말일). '2순 후'는 지금 순의 두 순 뒤입니다.",
  "기준일": "예측을 하는 날. 그날까지 공개된 자료만 썼다고 치고 예측합니다.",
  "백테스트": "과거 날짜로 돌아가 그때 알던 자료만으로 예측해 보고, 나중에 실제 가격과 맞춰 보는 시험.",
  "단기": "기준일 다음 1~10거래일 각각의 가격.",
  "최종 예측": "1~10일은 성과 기반 예측 조합, 2·3순은 중앙값 조합. 예측 기간별로 2022~2026 백테스트 MAPE가 더 낮았던 쪽을 씁니다(규칙·후보 구성은 전 기간 성적을 보고 정함). 기준일까지 최근 3주 화·목·토 가격 중앙값과 월·수·금 가격 중앙값의 비가 0.7 미만이고 두 요일군이 자기 잡음보다 뚜렷이 갈라지면 요일 교대 국면으로 보고 1~10일을 요일 기준선으로 바꿉니다.",
  "중앙값 조합": "기준선(7일 중앙값)·요일 기준선을 뺀 12개 모델 예측치의 중앙값. 가중치를 추정하지 않는 단순 조합으로, 2·3순 예측의 MAPE가 가장 낮았습니다.",
  "LightGBM": "'예/아니오' 질문을 이어 가는 작은 결정나무 수백 그루를 차례로 쌓아, 앞 나무가 틀린 만큼을 뒤 나무가 고치게 하는 학습 방법.",
  "중기": "2순 후·3순 후의 순 평균 가격.",
  "요일 기준선": "예측할 날과 같은 요일의 최근 3주 경락가 중앙값. 요일마다 거래 구성이 달라 값이 번갈아 나오는 계열(깐마늘 대서)을 위해 둔 후보 모델입니다.",
  "이상치": "그날 경락가가 직전 10거래일 경락가 중앙값의 1/2 미만이거나 2배를 넘는 날(규격·단위가 다른 거래가 섞인 날 등). 그날까지의 자료로만 판정하며, 입력과 정답에서 모두 뺍니다.",
};
function term(word, label) {
  return `<button type="button" class="term" data-term="${esc(word)}" aria-expanded="false">${esc(label || word)}</button>`;
}
(function setupGloss() {
  const pop = document.createElement("div");
  pop.className = "gloss-pop"; pop.id = "glossPop"; pop.setAttribute("role", "tooltip"); pop.hidden = true;
  document.body.appendChild(pop);
  // 화면 낭독기: 열 때 단추에 aria-expanded·aria-describedby를 걸고, 풀이 문장을 라이브 영역으로 읽어 준다
  const live = document.createElement("div");
  live.className = "sr-only"; live.setAttribute("role", "status");
  document.body.appendChild(live);
  let cur = null;
  const release = (b) => { if (b) { b.setAttribute("aria-expanded", "false"); b.removeAttribute("aria-describedby"); } };
  const close = () => { if (pop.hidden && !cur) return; release(cur); pop.hidden = true; cur = null; live.textContent = ""; };
  document.addEventListener("click", (e) => {
    const b = e.target.closest(".term");
    if (!b) { if (!e.target.closest(".gloss-pop")) close(); return; }
    e.stopPropagation();
    if (cur === b) return close();
    release(cur);
    cur = b;
    let say;
    if (b.dataset.model) {
      const m = (S.meta && S.meta.models || []).find((x) => x.id === b.dataset.model) || {};
      pop.innerHTML = `<b>${esc(m.name || b.dataset.model)}</b>${m.group ? ` <span style="opacity:.7">· ${esc(m.group)}</span>` : ""}<br>${esc(m.desc || "")}`;
      say = `${m.name || b.dataset.model}${m.group ? `, ${m.group}` : ""}. ${m.desc || ""}`;
    } else {
      pop.innerHTML = `<b>${esc(b.dataset.term)}</b><br>${esc(GLOSS[b.dataset.term] || "")}`;
      say = `${b.dataset.term}. ${GLOSS[b.dataset.term] || ""}`;
    }
    pop.hidden = false;
    b.setAttribute("aria-expanded", "true"); b.setAttribute("aria-describedby", "glossPop");
    live.textContent = "";
    setTimeout(() => { if (cur === b) live.textContent = say; }, 60);
    const r = b.getBoundingClientRect(), w = Math.min(320, innerWidth - 24);
    pop.style.width = w + "px";
    pop.style.left = Math.max(12, Math.min(innerWidth - w - 12, r.left + scrollX)) + "px";
    pop.style.top = (r.bottom + scrollY + 8) + "px";
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
  addEventListener("resize", close);
})();



// ------------------------------------------------------------------ 탭: 앞으로 가격(처음 온 사람의 첫 화면)
const TODAY_MODEL = "ens_final";
const SINGLES = ["dow", "seasonal", "analog", "ets", "decomp", "ridge_vol", "lgbm_price", "lgbm_vol", "lgbm_phase", "lgbm_global", "lgbm_daily", "hybrid", "chronos"];

// '2026.11 상순' → '11월 상순', '11/1~11/10'
const soonName = (lab) => { const [ym, k] = lab.split(" "); return `${+ym.slice(5)}월 ${k}`; };
const soonText = (lab) => { const [a, b] = soonRange(lab); return `${a.getMonth() + 1}/${a.getDate()}~${b.getMonth() + 1}/${b.getDate()}`; };

// 자료 기준일: 지금(KST) 들어와 있어야 할 마지막 거래일과 자료 끝 사이 거래일 수(일요일 제외).
// 매일 08:00~08:30 KST에 전날 자료로 갱신하므로 09시 전에는 그 전날까지를 기준으로 본다.
const WD = "일월화수목금토";
// 날짜 표기는 사이트 전체에서 '9/30' 또는 '9/30(수)' 한 가지로(앞자리 0 없음, 브라우저 시간대와 무관하게 자료 날짜 그대로)
const mdOf = (s) => { const d = typeof s === "number" ? new Date(s) : new Date(s + "T00:00:00"); return `${d.getMonth() + 1}/${d.getDate()}`; };
const mdwOf = (s) => { const d = typeof s === "number" ? new Date(s) : new Date(s + "T00:00:00"); return `${d.getMonth() + 1}/${d.getDate()}(${WD[d.getDay()]})`; };
const mdw = (s) => { const d = new Date(s + "T00:00:00Z"); return `${d.getUTCMonth() + 1}/${d.getUTCDate()}(${WD[d.getUTCDay()]})`; };
function missingDays(end) {
  const k = new Date(Date.now() + 9 * 3600e3);
  const exp = Date.UTC(k.getUTCFullYear(), k.getUTCMonth(), k.getUTCDate() - (k.getUTCHours() < 9 ? 2 : 1));
  let n = 0;
  for (let t = Date.parse(end + "T00:00:00Z") + 86400e3; t <= exp; t += 86400e3) if (new Date(t).getUTCDay() !== 0) n++;
  return n;
}

// 평년 대비: 반올림한 %가 0이면 '비슷'
const vsNormal = (p, n) => { const r = 100 * (p / n - 1), a = Math.round(Math.abs(r)); return { a, up: r > 0 }; };
function normalPhrase(p, nr) {
  if (!nr || !nr.value) return "";
  const { a, up } = vsNormal(p, nr.value);
  return ` · ${soonName(nr.label)} ${term("평년")} ${won(nr.value)}원${a === 0 ? "과 비슷" : `보다 ${a}% ${up ? "높음" : "낮음"}`}`;
}
function normalLine(p, nr) {
  if (!nr || !nr.value) return "";
  const { a, up } = vsNormal(p, nr.value);
  return `<div class="nrm">${term("평년")} ${won(nr.value)}원${a === 0 ? "과 비슷" : ` 대비 ${up ? "+" : "−"}${a}%`}</div>`;
}

// 첫 화면: 유통 단계별 시세(경락 → 중도매 → 소매). aT 도·소매 조사(kamis_recent.json)는 참고 정보이고 예측에는 쓰지 않는다.
function renderChain() {
  const el = $("tdChain"), it = S.todayInfo && S.todayInfo.items.find((x) => x.key === S.item);
  const k = S.kamis && S.kamis.items[S.item];
  el.hidden = !(it && k);
  if (el.hidden) return;
  const n = it.history.price.length - 1, auc = it.history.price[n], md = (d) => `${+d.slice(5, 7)}/${+d.slice(8)}`;
  let w = k.wholesale;
  if (w && (w.price / auc > 3 || w.price / auc < 0.7)) w = null;  // 단위·규격이 경락가와 달라 보이면 빼기
  const r = k.retail, part = (name, x) => `<span><span class="st">${name}</span>${won(x.price)}원/${esc(x.unit)}</span>`;
  const items = [`<span><span class="st">경락</span>${won(auc)}원/kg</span>`].concat(w ? [part("중도매", w)] : [], r ? [part("소매", r)] : []);
  const ref = r || w;
  if ((new Date(it.history.dates[n]) - new Date(ref.date)) / 864e5 > 14) { el.hidden = true; return; }  // 수집이 멈춰 오래된 값이면 숨김
  const yr = r && r.y1 ? ` · 소매 1년 전 ${won(r.y1)}원` : "";
  el.innerHTML = items.map((x, j) => (j ? x.replace("<span>", '<span><span class="sep">›</span> ') : x)).join("") + `<small>경락 ${md(it.history.dates[n])} · ${[w && "중도매", r && "소매"].filter(Boolean).join("·")} aT 조사 ${md(ref.date)}${yr}</small>`;
}

function renderToday() {
  const it = S.today[S.item];
  const i = it.origins.length - 1;
  const hi0 = it.origin_idx[i];
  const now = it.history.price.slice(Math.max(0, hi0 - 6), hi0 + 1).slice().sort((a, b) => a - b);
  const anchor = now[Math.floor(now.length / 2)];
  const P = it.pred[TODAY_MODEL][i], L = it.lo[TODAY_MODEL][i], U = it.hi[TODAY_MODEL][i];
  const g = fcGeom(it, i, 60);
  const d10 = new Date(g.fdates[9]);
  const st = it.stats.item;
  const end = S.todayInfo.header.end, miss = missingDays(end);
  const asof = $("tdAsOf");
  asof.classList.toggle("warn", miss >= 2);
  asof.textContent = miss >= 2 ? `자료가 ${mdw(end)}까지라 그 뒤 ${miss}거래일이 반영되지 않았습니다` : `${mdw(it.origins[i])} 경매 자료까지 반영`;
  $("tdTitle").innerHTML = `${esc(it.name)}, ${d10.getMonth() + 1}월 ${d10.getDate()}일 무렵 예상 가격은<br><span class="price">${won(P[9])}원</span><span class="unit">/kg</span>`;
  const hz = it.stats.hz;
  const wt = it.wait, tw = $("tdWait");
  tw.hidden = !wt;
  if (wt) {
    const pc = (x) => (x > 0 ? "+" : x < 0 ? "−" : "") + fmt(Math.abs(x), Math.abs(x) < 10 ? 1 : 0) + "%";
    tw.innerHTML = `<b>10일 기다리면?</b> 지금(${won(wt.now)}원) 대비 예측 변화 ${pc(wt.r_pred)}. 과거에 비슷한 예측을 낸 ${wt.n}번 가운데 실제로 더 높게 받은 때는 <b>${wt.p_higher}%</b>, 실제 변화는 보통 ${pc(wt.med)}(10번 중 8번은 ${pc(wt.q10)}~${pc(wt.q90)}). <small>회고 백테스트 참고값 · 보관비·감모 미반영</small>`;
  }
  renderChain();
  $("tdSub").innerHTML = `80% 예측구간 <b>${won(L[9])}~${won(U[9])}원</b>${normalPhrase(P[9], (it.normal || [])[0])}`;
  // 전문가용 정보(MAE·기준가격·국면 판정)는 '모델 정확도' 카드 머리로(첫 화면 부제는 예측구간·평년만)
  $("tdTrustSub").innerHTML = `지난 4년 백테스트 성적(낮을수록 좋음). 10일 뒤 MAE <b>±${won(hz[2].won)}원</b>(MAPE ${fmt(hz[2].mape, 1)}%) · ${term("기준가격")} ${won(anchor)}원${it.regime ? ` · 요일 교대 국면 판정: 1~10일은 ${term("요일 기준선")}` : ""}`;
  const card = (k, sub, j) => `<div class="tcard"><div class="k">${k}<small>${sub}</small></div>
      <div class="v">${won(P[j])}<small>원</small></div>
      <div class="rng">80% 예측구간 ${won(L[j])}~${won(U[j])}원</div>${normalLine(P[j], (it.normal || [])[j - 9])}</div>`;
  $("tdCards").innerHTML = card(soonName(it.soon_labels[i][0]) + " 평균", soonText(it.soon_labels[i][0]) + " · 2순 후", 10) + card(soonName(it.soon_labels[i][1]) + " 평균", soonText(it.soon_labels[i][1]) + " · 3순 후", 11);
  // 기준일 앞: 그날을 10거래일 뒤로 두고 낸 최종 예측(10거래일 전 예측)을 같은 날 실제 가격과 함께
  const past = [];
  if (it.past) for (let k = g.from; k <= g.hi0; k++) { const v = it.past.pred[k]; if (v != null) past.push([k, v]); }
  const dom = domainFor(it, i, g, [TODAY_MODEL], [TODAY_MODEL]);
  past.forEach(([, v]) => { dom[0] = Math.min(dom[0], v); dom[1] = Math.max(dom[1], v); });
  drawFc($("tdChart"), it, i, g, { dom, bands: [TODAY_MODEL], bandColor: CH.navy, lines: [{ id: TODAY_MODEL, color: CH.navy, width: 3, label: true }], annotate: true, past });
  const pk = $("tdPastKey");
  if (past.length) {
    const mape = (100 * past.reduce((acc, [k, v]) => acc + Math.abs(v / it.history.price[k] - 1), 0)) / past.length;
    pk.innerHTML = `<span class="swatch sw-past"></span>${it.past.h}거래일 전 시점의 예측(백테스트 재현) · 이 구간 MAPE ${fmt(mape, 1)}%`;
    pk.hidden = false;
  } else pk.hidden = true;
  // 날짜별 예측 숫자(CSV 내려받기와 같은 값)
  const dd = (t) => { const d = new Date(t); return `${d.getMonth() + 1}/${d.getDate()}(${"일월화수목금토"[d.getDay()]})`; };
  const trs = g.fdates.map((t, j) => [`${j + 1}거래일 뒤`, dd(t), j]).concat([10, 11].map((j) => [`${j - 8}순 후`, `${soonName(it.soon_labels[i][j - 10])} 평균`, j]));
  $("tdTable").innerHTML = `<thead><tr><th>예측 기간</th><th>날짜</th><th>예측(원/kg)</th><th>80% 예측구간</th></tr></thead><tbody>` +
    trs.map(([a, b, j]) => `<tr><td>${a}</td><td>${b}</td><td><b>${won(P[j])}</b></td><td>${won(L[j])}~${won(U[j])}</td></tr>`).join("") + "</tbody>";
  // 같은 모양의 줄: 기간별 MAPE(남색 점 = 최종 예측, 회색 눈금 = 기준선) + 구간 포함률·고변동 구간
  const emax = Math.max(...hz.map((r) => Math.max(r.mape, r.base))) * 1.12;
  const trow = (nm, pct, ref, val, fill) => `<div class="mrow"><span class="nm"><span>${nm}</span></span>
      <span class="pbar">${fill ? `<b class="fill" style="width:${pct}%"></b>` : `<i style="left:${pct}%"></i>`}${ref != null ? `<b class="ref" style="left:${ref}%"></b>` : ""}</span>
      <span class="val">${val}</span></div>`;
  $("tdTrust").innerHTML = `<div class="mrow head"><span>예측 기간</span><span>● 최종 예측 · │ 기준선(7일 중앙값) · 왼쪽일수록 좋음</span><span>MAE · MAPE</span></div>` +
    hz.map((r) => trow(r.name, (100 * r.mape) / emax, (100 * r.base) / emax, `±${won(r.won)}원<small>${fmt(r.mape, 1)}%</small>`)).join("") +
    `<div class="mrow head sep"><span>예측구간·고변동 구간</span><span></span><span></span></div>` +
    trow("구간 포함률", st.cover, 80, `${fmt(st.cover, 1)}%<small>목표 80%</small>`, true) +
    trow("고변동 구간 MAPE", Math.min(100, (100 * st.big) / Math.max(emax, st.big * 1.1)), (100 * st.mape) / Math.max(emax, st.big * 1.1), `${fmt(st.big, 1)}%<small>│ 전체 ${fmt(st.mape, 1)}%</small>`);
  // 여러 방법의 예상 가격(가격 눈금 위에 점)
  const name = (id) => (S.meta.models.find((x) => x.id === id) || {}).name || id;
  const rows = SINGLES.filter((m) => it.pred[m]).map((m) => ({ m, v: it.pred[m][i][9] })).sort((a, b) => a.v - b.v);
  const vs = rows.map((r) => r.v), med = vs[Math.floor(vs.length / 2)];
  $("tdAgreeSub").textContent = `모델 ${rows.length}개가 본 10거래일 뒤 가격: ${won(vs[0])}~${won(vs.at(-1))}원`;
  const lo = Math.min(vs[0], L[9]) * 0.97, hi = Math.max(vs.at(-1), U[9]) * 1.03;
  const pos = (v) => (100 * (v - lo)) / (hi - lo);
  $("tdAgree").innerHTML = `<div class="mrow head"><span>모델</span><span>● 모델 예측 · │ 최종 예측 · 띠 80% 예측구간</span><span>10일 뒤</span></div>` + rows.map((r) => `<div class="mrow agree-row"><span class="nm"><span class="swatch" style="background:${COLORS[r.m]}"></span>${mterm(r.m, name(r.m))}</span>
      <span class="pbar"><b class="band" style="left:${pos(L[9])}%;width:${pos(U[9]) - pos(L[9])}%"></b><b class="mid" style="left:${pos(P[9])}%"></b><i style="left:${pos(r.v)}%;background:${COLORS[r.m]}"></i></span>
      <span class="val">${won(r.v)}원</span></div>`).join("");
}


// ------------------------------------------------------------------ 탭: 친환경 — KAMIS 친환경 소매가격(주 1회) 1~4주 예측(eco_forecast.py → data/eco.json)
const ECO = { data: null, load: null, rank: "08" };
function loadEco() {
  if (!ECO.load) ECO.load = getJson("data/eco.json").then((d) => { ECO.data = d; return d; }).catch((e) => { ECO.load = null; throw e; });
  return ECO.load;
}
// 소매 단위('100g'·'1kg'·'10개') → kg(무게 단위가 아니면 null)
function unitKg(u) {
  const m = String(u || "").match(/^([\d.]+)\s*(kg|g)$/i);
  return m ? (+m[1]) * (m[2].toLowerCase() === "g" ? 0.001 : 1) : null;
}
const ecoItems = () => ECO.data.items.filter((x) => Object.keys(x.series).length);
function ecoPick() {
  const its = ecoItems();
  const it = its.find((x) => x.key === S.item) || its[0];
  const ranks = Object.keys(it.series);
  const rank = it.series[ECO.rank] ? ECO.rank : ranks[ranks.length - 1];
  return { it, rank, s: it.series[rank] };
}
function renderEco() {
  const D = ECO.data;
  const { it, rank, s } = ecoPick();
  $("ecoItem").innerHTML = ecoItems().map((x) => `<button type="button" data-v="${x.key}" aria-pressed="${x.key === it.key}">${esc(x.name)}</button>`).join("");
  $("ecoRank").innerHTML = Object.entries(D.ranks).map(([r, nm]) => `<button type="button" data-v="${r}" aria-pressed="${r === rank}" ${it.series[r] ? "" : "disabled title=\"조사가 자주 끊겨 예측하지 않음\""}>${nm}</button>`).join("");
  const f = s.forecast, unit = s.unit || "";
  const md = (x) => { const d = new Date(x + "T00:00:00"); return `${d.getMonth() + 1}월 ${d.getDate()}일`; };
  $("ecoAsOf").textContent = `${md(s.origin)} 조사까지 반영 · 다음 조사는 대개 1주 뒤`;
  const j4 = f.pred.length - 1;
  $("ecoTitle").innerHTML = f.pred[j4] == null ? `${esc(it.name)}(${s.rank_name}) 예측을 낼 수 없습니다` :
    `${esc(it.name)}(${s.rank_name}), ${md(f.dates[j4])} 무렵 예상 소매가격은<br><span class="price">${won(f.pred[j4])}원</span><span class="unit">/${esc(unit)}</span>`;
  $("ecoSub").innerHTML = f.pred[j4] == null ? "" : `80% 예측구간 <b>${won(f.lo[j4])}~${won(f.hi[j4])}원</b> · 지금 ${won(s.price.at(-1))}원 · 조사 품종 ${esc(it.kind)}`;
  $("ecoCards").innerHTML = f.pred.map((v, j) => `<div class="tcard"><div class="k">${j + 1}주 뒤<small>${md(f.dates[j])} 무렵</small></div>
      <div class="v">${won(v)}<small>원</small></div><div class="rng">80% 예측구간 ${won(f.lo[j])}~${won(f.hi[j])}원</div></div>`).join("");
  // 그림: 최근 2년 친환경 소매가격(왼쪽) + 일반 도매가 주평균(오른쪽, 회색) + 예측·띠
  const svg = $("ecoChart"); const { W, H } = svgSize(svg); const c = W < 640;
  const T = (x) => new Date(x + "T00:00:00").getTime();
  const t1 = T(f.dates.at(-1)), t0 = T(s.origin) - 730 * 86400000;
  const ed = s.dates.map((d, k) => [T(d), s.price[k]]).filter(([t]) => t >= t0);
  const wd = it.wholesale.dates.map((d, k) => [T(d), it.wholesale.price[k]]).filter(([t]) => t >= t0);
  const fv = f.pred.map((v, j) => [T(f.dates[j]), v, f.lo[j], f.hi[j]]).filter((r) => r[1] != null);
  const ev = ed.map((r) => r[1]).concat(fv.flatMap((r) => [r[2], r[3]]).filter((v) => v != null));
  const nd = niceDomain(Math.min(...ev), Math.max(...ev), c ? 3 : 5);
  const wv = wd.map((r) => r[1]);
  const nw = niceDomain(Math.min(...wv), Math.max(...wv), c ? 3 : 5);
  const pad = { l: padLeft(nd.ticks.map(won)), r: c ? 52 : padLeft(nw.ticks.map(won)), t: 16, b: c ? 28 : 40 };
  const x = scale(t0, t1, pad.l, W - pad.r), y = scale(nd.lo, nd.hi, H - pad.b, pad.t), y2 = scale(nw.lo, nw.hi, H - pad.b, pad.t);
  let g = yAxis(pad, W, y, nd.ticks, won);
  g += nw.ticks.map((t) => `<text x="${W - pad.r + 10}" y="${y2(t) + 5}" font-size="${c ? 12 : 14}" fill="${CH.base}">${won(t)}</text>`).join("");
  const y0 = new Date(t0).getFullYear();
  for (let yy = y0; yy <= new Date(t1).getFullYear(); yy++) [0, 3, 6, 9].forEach((mm) => {
    const t = new Date(yy, mm, 1).getTime(); if (t < t0 || t > t1 || (c && mm % 6)) return;
    g += `<line x1="${x(t)}" x2="${x(t)}" y1="${pad.t}" y2="${H - pad.b}" stroke="${CH.grid}"/>` + xLabel(x(t), H - pad.b + (c ? 20 : 26), `${String(yy).slice(2)}.${String(mm + 1).padStart(2, "0")}`);
  });
  g += `<polyline fill="none" stroke="${CH.base}" stroke-width="1.6" stroke-dasharray="5 4" points="${wd.map(([t, v]) => `${x(t)},${y2(v)}`).join(" ")}"/>`;
  const last = ed.at(-1);
  const band = fv.filter((r) => r[2] != null);
  if (band.length) g += `<polygon fill="${CH.navy}" opacity="0.16" points="${[[last[0], last[1], last[1]], ...band.map((r) => [r[0], r[3], r[2]])].map((r) => `${x(r[0])},${y(r[1])}`).join(" ")} ${[[last[0], last[1], last[1]], ...band.map((r) => [r[0], r[3], r[2]])].reverse().map((r) => `${x(r[0])},${y(r[2])}`).join(" ")}"/>`;
  // 공백(3주 넘게 조사 없음)은 선을 끊는다
  let seg = [], segs = [];
  ed.forEach((r, k) => { if (k && r[0] - ed[k - 1][0] > 21 * 86400000) { segs.push(seg); seg = []; } seg.push(r); }); segs.push(seg);
  segs.forEach((sg) => { g += `<polyline fill="none" stroke="${CH.ink}" stroke-width="${c ? 1.8 : 2.4}" stroke-linejoin="round" points="${sg.map(([t, v]) => `${x(t)},${y(v)}`).join(" ")}"/>`; });
  g += `<polyline fill="none" stroke="${CH.navy}" stroke-width="3" stroke-linejoin="round" points="${[last, ...fv].map((r) => `${x(r[0])},${y(r[1])}`).join(" ")}"/>`;
  fv.forEach((r) => { g += `<circle cx="${x(r[0])}" cy="${y(r[1])}" r="3.5" fill="${CH.navy}"><title>${md(new Date(r[0]).toISOString().slice(0, 10))} ${won(r[1])}원</title></circle>`; });
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = g;
  $("ecoChartSub").textContent = `왼쪽 눈금: ${it.name} ${s.rank_name} 소매가격(원/${unit}) · 오른쪽 눈금: 같은 품목 일반 도매가(원/kg, 주 평균) · 최근 2년`;
  $("ecoTable").innerHTML = `<thead><tr><th>예측 기간</th><th>날짜(무렵)</th><th>예측(원/${esc(unit)})</th><th>80% 예측구간</th></tr></thead><tbody>` +
    f.pred.map((v, j) => `<tr><td>${j + 1}주 뒤</td><td>${f.dates[j]}</td><td><b>${won(v)}</b></td><td>${won(f.lo[j])}~${won(f.hi[j])}</td></tr>`).join("") + "</tbody>";
  // 모델 정확도: 1~4주 MAPE(2023~ 백테스트), 최종 예측 굵게, 기준선보다 낮으면 표시
  const base = s.scores.median4;
  $("ecoTrustSub").textContent = `${D.eval_start.slice(0, 4)}년부터 매주 그때까지의 자료로만 예측해 본 평균 오차(MAPE, 낮을수록 좋음). 80% 예측구간 포함률 ` +
    s.cover.map((c_, j) => `${j + 1}주 ${c_ ? fmt(c_[0], 0) + "%" : "–"}`).join(" · ");
  $("ecoScore").innerHTML = `<thead><tr><th>모델</th>${D.horizons.map((h) => `<th>${h}주 뒤</th>`).join("")}</tr></thead><tbody>` +
    D.models.slice().reverse().map((m) => `<tr class="${m.id === "ens" ? "on" : ""}"><td title="${esc(m.desc)}">${m.id === "ens" ? `<b>${esc(m.name)}</b>` : esc(m.name)}</td>` +
      (s.scores[m.id] || []).map((v, j) => `<td class="${v && base[j] && m.id !== "median4" && v[0] < base[j][0] ? "best" : ""}">${v ? fmt(v[0], 1) + "%" : "–"}</td>`).join("") + "</tr>").join("") + "</tbody>";
  // 친환경과 일반: 최근 조사 기준 원/kg 환산(무게 단위만) — 소매(친환경)와 도매(일반)라 유통 비용이 포함된 배수
  const rows = ecoItems().map((x) => {
    const w = x.wholesale.price.at(-1);
    const per = (r) => { const q = x.series[r]; if (!q) return null; const kg = unitKg(q.unit); return kg ? q.price.at(-1) / kg : null; };
    return { x, w, o: per("07"), n: per("08") };
  });
  $("ecoCmpSub").textContent = "가장 최근 조사값을 원/kg으로 환산(무게로 파는 품목만). 친환경은 소매, 일반은 도매 가격이라 배수에는 유통 비용이 함께 들어 있습니다.";
  $("ecoCmp").innerHTML = `<thead><tr><th>품목</th><th>유기농</th><th>무농약</th><th>일반 도매</th><th>무농약÷도매</th></tr></thead><tbody>` +
    rows.map((r) => `<tr class="${r.x.key === it.key ? "on" : ""}"><td>${esc(r.x.name)}</td><td>${r.o ? won(r.o) : "–"}</td><td>${r.n ? won(r.n) : "–"}</td><td>${won(r.w)}</td><td>${r.n && r.w ? fmt(r.n / r.w, 1) + "배" : "–"}</td></tr>`).join("") + "</tbody>";
}

// ------------------------------------------------------------------ 탭: 모델 성능 — 품목별 순위·예측구간
// 정렬한 행에서 최종 예측의 구성 조합을 최종 예측 바로 아래로 옮긴다(순위 번호 없음)
function withParts(rows, id = (r) => r.m.id) {
  const fin = rows.findIndex((r) => id(r) === "ens_final");
  if (fin < 0) return rows.map((r) => ({ r, part: false }));
  const main = rows.filter((r) => !PARTS.includes(id(r)));
  const parts = rows.filter((r) => PARTS.includes(id(r)));
  const out = [];
  main.forEach((r) => { out.push({ r, part: false }); if (id(r) === "ens_final") parts.forEach((p) => out.push({ r: p, part: true })); });
  return out;
}
// 모델 이름 단추: 누르면 전체 이름과 한 줄 설명(meta.models desc)이 말풍선으로 — 좁은 칸에서 말줄임으로 잘려도 읽을 수 있게
// 좁은 칸: 'LightGBM(+반입량)'처럼 띄어쓰기 없는 이름은 '(' '+' 앞에서만 줄을 바꿀 수 있게(영문 단어 가운데는 끊지 않음)
const nbHy = (h) => h.replace(/[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+/g, '<span class="nb">$&</span>');  // k-NN 같은 영문 하이픈 낱말은 줄바꿈하지 않음
const mterm = (id, label) => `<button type="button" class="term mterm" data-model="${esc(id)}" aria-expanded="false">${nbHy(esc(label)).replace(/(\(\+?|\+)/g, "<wbr>$1").replace(/·/g, "·<wbr>")}</button>`;
const mcell = (m, part) => `<span class="mname"><span class="swatch" style="background:${COLORS[m.id]}"></span>${mterm(m.id, m.name)}</span>${part ? '<span class="tag">최종 예측 구성</span>' : `<span class="tag">${m.group}</span>`}`;

function renderBoard() {
  const hs = HG[$("hgroup").value];
  const metric = $("metric").value;
  const ms = selectedModels();
  const items = S.meta.items;
  const rows = ms.map((m) => {
    const per = items.map((x) => score(x.key, m.id, hs, metric));
    return { m, per, avg: per.reduce((a, b) => a + b, 0) / per.length };
  });
  const base = items.map((x) => score(x.key, "median7", hs, metric));
  const baseAvg = base.reduce((a, b) => a + b, 0) / base.length;
  rows.sort((a, b) => a.avg - b.avg);
  if (S.boardSort >= items.length) S.boardSort = -1;
  const sk = S.boardSort;
  const main = rows.filter((r) => !PARTS.includes(r.m.id) || !ms.some((m) => m.id === "ens_final"));
  const best = items.map((_, k) => Math.min(...main.map((r) => r.per[k])));
  const bestAvg = Math.min(...main.map((r) => r.avg));
  const maxAvg = Math.max(...rows.map((r) => r.avg));
  {
    const fin = rows.find((r) => r.m.id === "ens_final");
    const top = main.find((r) => r.m.id !== "median7" && r.m.id !== "ens_final");
    const ref = fin || main[0];
    const bi = items.map((x, k) => ({ x, v: ref.per[k] })).sort((a, b) => a.v - b.v);
    $("bConc").innerHTML = `${esc(ref.m.name)}: ${AVG_NAME()} <b>${fmt(ref.avg, 1)}%</b>(기준선 ${fmt(baseAvg, 1)}%, ${fmt(baseAvg - ref.avg, 1)}%p 낮음). 품목별 최저 ${esc(bi[0].x.name)} ${fmt(bi[0].v, 1)}%, 최고 ${esc(bi.at(-1).x.name)} ${fmt(bi.at(-1).v, 1)}%.` +
      (fin && top ? ` 단일 모델 중 최저: ${esc(top.m.name)} ${fmt(top.avg, 1)}%.` : "");
  }
  let rank = 0;
  // 막대: 기준선(7일 중앙값)을 가운데 눈금으로 두고 왼쪽(낮음 = 좋음)·오른쪽(높음)으로 — 0부터 그리면 10.8과 14.2가 거의 같은 길이로 보인다
  const span = Math.max(0.1, ...rows.map((r) => Math.abs(r.avg - baseAvg)));
  const tbar = (avg) => { const d = avg - baseAvg, w = Math.round(50 * Math.abs(d) / span); return `<span class="tbar ${d < 0 ? "lo" : "hi"}"><b style="${d < 0 ? `right:50%` : `left:50%`};width:${w}%"></b><i></i></span>`; };
  const cols = $("boardTable").classList.contains("items-on") ? "items-on" : "";
  $("boardTable").className = `grid board ${cols}`;
  // 줄 세우기: 기본은 전체 품목 평균, 품목 머리글을 누르면 그 품목 오차 낮은 순(같으면 평균 순)
  const shown = sk < 0 ? rows : rows.slice().sort((a, b) => a.per[sk] - b.per[sk] || a.avg - b.avg);
  const sth = (k, label, cls, sub = "") => `<th class="${cls}" aria-sort="${sk === k ? "ascending" : "none"}"><button type="button" class="sortbtn${sk === k ? " on" : ""}" data-sort="${k}">${label}<span class="sort-ic" aria-hidden="true">${sk === k ? "↓" : ""}</span></button>${sub}</th>`;
  $("boardTable").innerHTML =
    `<thead><tr><th>모델</th>${sth(-1, AVG_NAME(), "", "<small>낮을수록 좋음 · │ 기준선</small>")}<th>기준선 대비<small>−&nbsp;좋음 · +&nbsp;나쁨</small></th>${items.map((x, k) => sth(k, esc(x.name), "col-item")).join("")}</tr></thead><tbody>` +
    withParts(shown).map(({ r, part }) => {
      const delta = r.avg - baseAvg;
      if (!part) rank++;
      return `<tr class="${part ? "part" : ""}"><td><span class="rank">${part ? "" : rank}</span>${mcell(r.m, part)}</td>` +
        `<td class="${!part && r.avg === bestAvg ? "best" : ""}">${fmt(r.avg, 1)}${tbar(r.avg)}</td>` +
        `<td class="${delta < -0.05 ? "delta-good" : delta > 0.05 ? "delta-bad" : ""}">${r.m.id === "median7" ? "기준" : (delta > 0 ? "+" : "") + fmt(delta, 1) + "%p"}</td>` +
        r.per.map((v, j) => `<td class="col-item ${!part && v === best[j] ? "best" : ""}">${fmt(v, 1)}</td>`).join("") + "</tr>";
    }).join("") + "</tbody>";
}

// ------------------------------------------------------------------ 탭: 모델 성능 — 발표 예측 성적표(매일 발표한 예측 vs 실제)
function renderLive() {
  const T = S.track;
  if (!T || T.error) { $("lvConc").textContent = "발표 예측 성적표를 불러오지 못했습니다."; $("lvMeta").textContent = ""; return; }
  const tot = T.total, tf = T.track_from, fz = `${+tf.slice(5, 7)}월 ${+tf.slice(8, 10)}일`;
  const pct = (x) => (x == null ? "–" : fmt(x, 1) + "%");
  // 첫 문장은 쉬운 말로 한 가지만: 얼마나 빗나갔나(기준선과 비교) → 구간 안에 들었나. 건수·칸 수는 아래 작은 줄로.
  const gap = tot.mape_short != null && tot.base_short != null ? tot.base_short - tot.mape_short : null;
  $("lvConc").innerHTML = tot.n_scored
    ? `${fz}부터 매일 발표한 예측을 실제 가격과 맞춰 보면, 1~10일 예측은 평균 <b>${pct(tot.mape_short)}</b> 빗나갔습니다(${term("MAPE")}). ` +
      `요즘 가격을 그대로 쓴 ${term("7일 중앙값", "기준선")}(${pct(tot.base_short)})보다 ${gap == null ? "" : Math.abs(gap) < 0.05 ? "차이가 없습니다" : `${fmt(Math.abs(gap), 1)}%p ${gap > 0 ? "덜 빗나갔습니다" : "더 빗나갔습니다"}`}.` +
      (tot.cover_short != null ? ` 실제 가격이 ${term("80% 예측구간")} 안에 든 비율은 <b>${pct(tot.cover_short)}</b>입니다(목표 80%).` : "")
    : `${fz}부터 매일 발표한 예측을 실제 가격과 맞춰 봅니다. 아직 실제 가격이 나온 날이 없어 채점 전입니다.`;
  $("lvMeta").textContent = `발표 ${tot.n_origins}건(품목×기준일) · 채점 ${tot.n_scored}칸` +
    (tot.n_mid ? ` · 2·3순 ${tot.n_mid}칸 MAPE ${pct(tot.mape_mid)}(기준선 ${pct(tot.base_mid)}), 포함률 ${pct(tot.cover_mid)}` : " · 2·3순은 아직 끝난 순이 없습니다") +
    ` · 실제 가격이 아직 안 나온 ${tot.n_pending}칸은 날짜가 지나면 자동으로 채점합니다(${T.generated.slice(0, 16).replace("T", " ")} 기준)`;
  $("lvTable").innerHTML = `<thead><tr><th>품목</th><th>발표 기준일</th><th>채점 칸</th><th>1~10일 MAPE</th><th>기준선</th><th>80% 구간 포함률</th><th>2·3순 MAPE</th><th>대기</th></tr></thead><tbody>` +
    Object.entries(T.items).map(([k, v]) => { const s = v.summary; return `<tr class="${k === S.item ? "on" : ""}"><td>${esc(v.name)}</td><td>${v.n_origins}</td><td>${s.n_scored}</td><td class="${s.mape_short != null && s.base_short != null && s.mape_short < s.base_short ? "best" : ""}">${pct(s.mape_short)}</td><td>${pct(s.base_short)}</td><td>${pct(s.cover_short)}</td><td>${pct(s.mape_mid)}</td><td>${s.n_pending}</td></tr>`; }).join("") + "</tbody>";
  // 그림: 고른 품목의 실제 가격 + 발표별 1~10일 예측 경로(최근 발표 진하게·띠)
  const it = S.items[S.item], tv = T.items[S.item];
  const svg = $("lvChart"); const { W, H } = svgSize(svg);
  const c = W < 640;
  const hist = it.history, D = (x) => new Date(x + "T00:00:00").getTime();
  const origins = tv.origins;
  if (!origins.length) { svg.innerHTML = ""; $("lvChartSub").textContent = "아직 발표한 예측이 없습니다."; $("lvRows").innerHTML = ""; return; }
  const firstO = D(origins[0].origin);
  let from = hist.dates.findIndex((x) => D(x) >= firstO) - 15; if (from < 0) from = 0;
  const pts = []; // [t, 값] 모으기(축 범위)
  for (let k = from; k < hist.dates.length; k++) pts.push(hist.price[k]);
  let x1 = D(hist.dates.at(-1));
  origins.forEach((og) => og.rows.forEach((r) => { if (r.date) { x1 = Math.max(x1, D(r.date)); pts.push(r.pred); if (og === origins.at(-1)) pts.push(r.lo, r.hi); } }));
  const nd = niceDomain(Math.min(...pts), Math.max(...pts), c ? 3 : 5);
  const pad = { l: padLeft(nd.ticks.map(won)), r: c ? 8 : 24, t: c ? 10 : 24, b: c ? 24 : 40 };
  const x0 = D(hist.dates[from]);
  const x = scale(x0, x1, pad.l, W - pad.r), y = scale(nd.lo, nd.hi, H - pad.b, pad.t);
  let s = yAxis(pad, W, y, nd.ticks, won);
  const step = c ? 14 : 7;
  for (let t = x0; t <= x1; t += 86400000) { const d = new Date(t); if (d.getDay() === 1 && Math.round((t - x0) / 86400000) % step < 7) s += xLabel(x(t), H - pad.b + (c ? 17 : 24), `${d.getMonth() + 1}/${d.getDate()}`); }
  const last = origins.at(-1);
  // 최근 발표 띠
  const bpts = last.rows.filter((r) => r.date).map((r) => [x(D(r.date)), y(r.hi), y(r.lo)]);
  const oi = hist.dates.indexOf(last.origin);
  if (oi >= 0) bpts.unshift([x(D(last.origin)), y(hist.price[oi]), y(hist.price[oi])]);
  if (bpts.length > 1) s += `<polygon fill="${CH.navy}" opacity="0.16" points="${bpts.map((p) => `${p[0]},${p[1]}`).join(" ")} ${bpts.slice().reverse().map((p) => `${p[0]},${p[2]}`).join(" ")}"/>`;
  // 발표별 예측 경로(옛 것은 옅은 점선, 최근 것은 진하게)
  let lastLx = -1e9;
  origins.forEach((og, k) => {
    const o = hist.dates.indexOf(og.origin);
    const path = (o >= 0 ? [`${x(D(og.origin))},${y(hist.price[o])}`] : []).concat(og.rows.filter((r) => r.date).map((r) => `${x(D(r.date))},${y(r.pred)}`));
    const latest = og === last;
    s += `<polyline fill="none" stroke="${latest ? CH.navy : CH.navy2}" stroke-width="${latest ? 3 : 1.6}" ${latest ? "" : 'stroke-dasharray="5 4" opacity="0.8"'} stroke-linejoin="round" points="${path.join(" ")}"/>`;
    if (!c && x(D(og.origin)) - lastLx >= 40) { s += `<text x="${x(D(og.origin))}" y="${pad.t - 6}" text-anchor="middle" font-size="12" fill="${CH.axis}">${mdOf(og.origin)}</text>`; lastLx = x(D(og.origin)); }
  });
  // 실제 가격(진한 선) + 채점된 점
  const act = []; for (let k = from; k < hist.dates.length; k++) act.push(`${x(D(hist.dates[k]))},${y(hist.price[k])}`);
  s += `<polyline fill="none" stroke="${CH.ink}" stroke-width="${c ? 1.8 : 2.4}" stroke-linejoin="round" points="${act.join(" ")}"/>`;
  svg.innerHTML = s;
  const sm = tv.summary;
  $("lvChartTitle").textContent = `${it.name}: 발표한 예측과 실제 가격`;
  $("lvChartSub").textContent = sm.n_scored ? `발표 ${tv.n_origins}건 · 채점 ${sm.n_scored}칸 · 1~10일 MAPE ${pct(sm.mape_short)}(기준선 ${pct(sm.base_short)}) · 포함률 ${pct(sm.cover_short)} · 자료 ${tv.data_until}까지` : `발표 ${tv.n_origins}건 · 아직 채점된 칸이 없습니다(자료 ${tv.data_until}까지)`;
  // 발표별 숫자표
  $("lvRows").innerHTML = `<thead><tr><th>발표 기준일</th><th>대상</th><th>예측</th><th>80% 구간</th><th>실제</th><th>오차</th><th>구간 안</th></tr></thead><tbody>` +
    origins.slice().reverse().map((og) => og.rows.map((r, j) => `<tr>${j === 0 ? `<td rowspan="12">${og.origin}${og.regime ? "<br><small>요일 교대 국면</small>" : ""}</td>` : ""}<td>${esc(r.label)}</td><td><b>${won(r.pred)}</b></td><td>${won(r.lo)}~${won(r.hi)}</td><td>${r.actual == null ? "<span class=\"muted\">대기</span>" : won(r.actual)}</td><td>${r.ape == null ? "–" : fmt(r.ape, 1) + "%"}</td><td>${r.inside == null ? "–" : r.inside ? "○" : "✕"}</td></tr>`).join("")).join("") + "</tbody>";
}

function renderCover() {
  const hs = HG[$("hgroup").value];
  const ms = selectedModels();
  const cv = ms.map((m) => ({ m, ...coverage(m.id, hs), fixed: fixedCover(m.id) }));
  const fin = cv.find((c) => c.m.id === "ens_final");
  $("cConc").innerHTML = fin ? `최종 예측: 구간 포함률 <b>${fmt(fin.cov, 1)}%</b>(목표 80%), 평균 구간 폭 예측값의 ${fmt(fin.width, 1)}%. 고정 분위수 구간을 쓰면 ${fmt(fin.fixed, 1)}%.` : "";
  $("coverTable").innerHTML = `<thead><tr><th>모델</th><th>구간 포함률(목표 80%)</th><th>평균 구간 폭(예측값 대비 %)</th><th>고정 분위수 구간 포함률</th></tr></thead><tbody>` +
    withParts(cv).map(({ r: c, part }) => `<tr class="${part ? "part" : ""}"><td>${mcell(c.m, part)}</td><td class="${!part && Math.abs(c.cov - 80) <= 3 ? "best" : ""}">${fmt(c.cov, 1)}%</td><td>${fmt(c.width, 1)}%</td><td>${fmt(c.fixed, 1)}%</td></tr>`).join("") + "</tbody>";
}

// 그림에서 진하게 그릴 두 모델: 최종 예측(있으면) + 오차가 가장 낮은 단일 모델. 구성 조합은 옅게.
function emphasis(orderedIds) {
  const singles = orderedIds.filter((id) => id !== "median7" && !id.startsWith("ens_") && id !== "last");
  const first = orderedIds.includes("ens_final") ? "ens_final" : orderedIds.find((id) => id !== "median7");
  return [first, singles.find((id) => id !== first)].filter(Boolean);
}

// ------------------------------------------------------------------ 탭: 기간별 오차
function renderHorizon() {
  const svg = $("hChart");
  const { W, H } = svgSize(svg);
  const metric = $("metric").value;
  const key = S.itemAll;
  const ms = selectedModels();
  const labels = S.meta.horizons;
  const series = ms.map((m) => ({ m, v: labels.map((_, j) => score(key, m.id, [j], metric)) }));
  const all = series.flatMap((s) => s.v).filter(isFinite);
  const avg = (sr) => sr.v.slice(0, 10).reduce((a, b) => a + b, 0) / 10;
  const order = series.slice().sort((a, b) => avg(a) - avg(b));
  const top = emphasis(order.map((x) => x.m.id));
  const hl = S.hHover;
  const nd = niceDomain(Math.min(...all), Math.max(...all), 5);
  const pad = { l: padLeft(nd.ticks.map((t) => t + "%")), r: 24, t: 16, b: 44 };
  const x = scale(0, labels.length - 1, pad.l + 16, W - pad.r - 16);
  const y = scale(nd.lo, nd.hi, H - pad.b, pad.t);
  let g = yAxis(pad, W, y, nd.ticks, (t) => t + "%");
  // 2·3순 구간은 회색 판으로 따로
  g += `<rect x="${(x(9) + x(10)) / 2}" y="${pad.t}" width="${W - pad.r - (x(9) + x(10)) / 2}" height="${H - pad.b - pad.t}" rx="8" fill="${CH.track}"/>`;
  const narrow = x(1) - x(0) < 40;
  labels.forEach((lab, j) => { if (!narrow || [0, 4, 9].includes(j)) g += xLabel(x(j), H - pad.b + 26, lab); });
  if (narrow) g += xLabel((x(10) + x(11)) / 2, H - pad.b + 26, "2·3순");
  const style = (id) => {
    if (hl) return id === hl ? { c: CH.navy, w: 3.2, o: 1 } : { c: CH.mute, w: 1.4, o: 1 };
    if (id === top[0]) return { c: CH.navy, w: 3.2, o: 1 };
    if (id === top[1]) return { c: CH.navy2, w: 2.6, o: 1 };
    if (id === "median7") return { c: CH.base, w: 2, o: 1, dash: "6 5" };
    return { c: CH.mute, w: 1.4, o: 1 };
  };
  const draw = (sr) => {
    const st = style(sr.m.id);
    const pts = sr.v.map((v, j) => `${x(j)},${y(v)}`);
    let o = `<g><polyline fill="none" stroke="${st.c}" stroke-width="${st.w}" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""} stroke-linejoin="round" points="${pts.slice(0, 10).join(" ")}"/>`;
    o += `<polyline fill="none" stroke="${st.c}" stroke-width="${st.w}" ${st.dash ? `stroke-dasharray="${st.dash}"` : ""} points="${pts.slice(10).join(" ")}"/>`;
    sr.v.forEach((v, j) => { o += `<circle cx="${x(j)}" cy="${y(v)}" r="${st.w > 2 ? 4 : 2.5}" fill="${st.w > 2 ? "#fff" : st.c}" stroke="${st.c}" stroke-width="${st.w > 2 ? 2 : 0}"><title>${esc(sr.m.name)} · ${labels[j]} · ${fmt(v, 2)}%</title></circle>`; });
    return o + "</g>";
  };
  // 옅은 선을 먼저, 강조 선을 나중에
  const strong = (id) => style(id).c !== CH.mute;
  series.filter((sr) => !strong(sr.m.id)).forEach((sr) => { g += draw(sr); });
  series.filter((sr) => strong(sr.m.id)).forEach((sr) => { g += draw(sr); });
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = g;
  // 오른쪽 순위 줄: 1~10일 평균(남색 점)과 2·3순 평균(회색 눈금)
  const rows = series.map((sr) => ({ sr, s: sr.v.slice(0, 10).reduce((a, b) => a + b, 0) / 10, m: (sr.v[10] + sr.v[11]) / 2 })).sort((a, b) => a.s - b.s);
  const vv = rows.flatMap((r) => [r.s, r.m]), vlo = Math.min(...vv), vhi = Math.max(...vv), vsp = (vhi - vlo) || 1;
  const P = (v) => 6 + (88 * (v - vlo)) / vsp;
  $("hLegend").innerHTML = `<div class="mrow head"><span>모델 · 낮은 순</span><span>● 1~10일 · │ 2·3순</span><span>1~10일</span></div>` + rows.map((r) => {
    const st = style(r.sr.m.id), col = st.c;
    return `<div class="mrow" data-id="${r.sr.m.id}"><span class="nm"><span class="swatch" style="background:${col}"></span><span>${nbHy(esc(r.sr.m.name))}</span></span>
      <span class="pbar"><b class="ref" style="left:${P(r.m)}%"></b><i style="left:${P(r.s)}%;background:${col}"></i></span>
      <span class="val">${fmt(r.s, 1)}%</span></div>`;
  }).join("");
  $("hLegend").querySelectorAll(".mrow[data-id]").forEach((el) => {
    el.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") { S.hHover = el.dataset.id; renderHorizon(); } });
    el.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") { S.hHover = null; renderHorizon(); } });
  });
  {
    const iname = key === "__all" ? AVG_NAME() : S.items[key].name;
    const base = series.find((x) => x.m.id === "median7");
    const b = series.find((x) => x.m.id === top[0]) || series[0];
    $("hConc").innerHTML = `${esc(iname)}: ${esc(b.m.name)}의 MAPE는 1일 뒤 <b>${fmt(b.v[0], 1)}%</b>에서 10일 뒤 <b>${fmt(b.v[9], 1)}%</b>로 증가하며, 2순·3순은 <b>${fmt(b.v[10], 1)}%·${fmt(b.v[11], 1)}%</b>입니다.` +
      (base ? ` 기준선(7일 중앙값)은 10일 뒤 ${fmt(base.v[9], 1)}%.` : "");
  }
}

// ------------------------------------------------------------------ 탭: 예측 살펴보기
function soonRange(label) {
  // "2026.10 중순"
  const [ym, s] = label.split(" ");
  const [y, m] = ym.split(".").map(Number);
  const k = "상중하".indexOf(s[0]);
  const start = new Date(y, m - 1, 1 + 10 * k);
  const end = k < 2 ? new Date(y, m - 1, 10 * (k + 1)) : new Date(y, m, 0);
  return [start, end];
}

function exploreIndex(it) {
  const sl = $("eSlider");
  sl.max = it.origins.length - 1;
  if (S.explore.idx == null || S.explore.idx > +sl.max) {
    let k = it.origins.length - 1;
    while (k > 0 && !it.mask[k][11]) k--;
    S.explore.idx = k;
  }
  sl.value = S.explore.idx;
  const di = $("eDateIn"); di.min = it.origins[0]; di.max = it.origins.at(-1); di.value = it.origins[S.explore.idx];
  return S.explore.idx;
}

function fcGeom(it, i, back = 30) {
  const hist = it.history, hi0 = it.origin_idx[i];
  const D = (s) => new Date(s + "T00:00:00").getTime();
  const fdates = [];
  let guess = D(hist.dates[hi0]);
  for (let h = 1; h <= 10; h++) {
    if (hi0 + h < hist.dates.length) { fdates.push(D(hist.dates[hi0 + h])); guess = fdates.at(-1); continue; }
    do { guess += 86400000; } while (new Date(guess).getDay() === 0);
    fdates.push(guess);
  }
  const soons = it.soon_labels[i].map((l) => soonRange(l).map((d) => d.getTime()));
  const from = Math.max(0, hi0 - back);
  const x1 = Math.max(soons[1][1], fdates[9]);
  let to = hi0;
  while (to + 1 < hist.dates.length && D(hist.dates[to + 1]) <= x1) to++;
  return { hist, hi0, D, fdates, soons, from, to, x0: D(hist.dates[from]), x1 };
}

function dayErrors(it, i, id) {
  const P = it.pred[id][i], T = it.target[i];
  const e = (j) => (T[j] != null && P[j] != null ? Math.abs(P[j] / T[j] - 1) * 100 : null);
  const sh = []; for (let j = 0; j < 10; j++) { const v = e(j); if (v != null) sh.push(v); }
  return { short: sh.length ? sh.reduce((a, b) => a + b, 0) / sh.length : null, s2: e(10), s3: e(11), n: sh.length };
}

function rankModels(it, i, ms) {
  const rows = ms.map((m) => ({ m, ...dayErrors(it, i, m.id) }));
  const known = rows.some((r) => r.short != null);
  // 그날 1~10일 평균 오차순(아직 실제가 없으면 전체 평가 기간 단기 성적순)
  // 조건 바꾸기(평가 기간·평가 대상)와 상관없이 전체 평가 기간·모든 경우로 — 이 화면에선 그 조건을 보여 주지 않는다
  const key = (r) => (known ? (r.short ?? 1e9) : summarize(errors(it, r.m.id, HG.short, () => true, "mape", "all"), "mape"));
  rows.forEach((r) => { r.key = key(r); });
  rows.sort((a, b) => a.key - b.key);
  return { rows, known };
}

function domainFor(it, i, g, ids, bands) {
  const v = [];
  for (let k = g.from; k <= g.to; k++) v.push(g.hist.price[k]);
  ids.forEach((id) => it.pred[id][i].forEach((x) => x != null && v.push(x)));
  bands.forEach((id) => { it.lo[id][i].forEach((x) => x != null && v.push(x)); it.hi[id][i].forEach((x) => x != null && v.push(x)); });
  it.target[i].forEach((x) => x != null && v.push(x));
  return [Math.min(...v), Math.max(...v)];
}

function drawFc(svg, it, i, g, spec) {
  const { W, H } = svgSize(svg);
  const c = spec.compact;
  const nd = niceDomain(spec.dom[0], spec.dom[1], c ? 3 : 5);
  const pad = { l: padLeft(nd.ticks.map(won)), r: c ? 8 : 56, t: c ? 10 : 34, b: c ? 24 : 40 };
  const x = scale(g.x0, g.x1, pad.l, W - pad.r);
  const y = scale(nd.lo, nd.hi, H - pad.b, pad.t);
  let s = yAxis(pad, W, y, nd.ticks, won);
  // 미래 구간 바탕 + 순 구간(둥근 회색 판)과 이름(그림 위쪽 바깥)
  const xo = x(g.D(g.hist.dates[g.hi0]));
  s += `<rect x="${xo}" y="${pad.t}" width="${W - pad.r - xo}" height="${H - pad.b - pad.t}" fill="${CH.track}"/>`;
  g.soons.forEach(([a, b], k) => {
    s += `<rect x="${x(a) + 2}" y="${pad.t}" width="${Math.max(1, x(b) - x(a) - 4)}" height="${H - pad.b - pad.t}" rx="8" fill="${CH.track2}"/>`;
    const wv = x(b) - x(a), nm = soonName(it.soon_labels[i][k]);
    if (!c && wv >= 34) s += `<text x="${(x(a) + x(b)) / 2}" y="${pad.t - 12}" text-anchor="middle" font-size="14" font-weight="700" fill="${CH.axis}">${wv >= 76 ? nm : nm.split(" ")[1]}</text>`;
  });
  // 날짜 눈금
  const step = c || W < 640 ? (W < 480 ? 21 : 14) : 7;
  for (let t = g.x0; t <= g.x1; t += 86400000) {
    const d = new Date(t);
    if (d.getDay() === 1 && Math.round((t - g.x0) / 86400000) % step < 7) s += xLabel(x(t), H - pad.b + (c ? 17 : 24), `${d.getMonth() + 1}/${d.getDate()}`);
  }
  s += `<line x1="${xo}" x2="${xo}" y1="${pad.t}" y2="${H - pad.b}" stroke="${CH.base}" stroke-width="1"/>`;
  if (!c) s += `<text x="${W < 640 ? xo - 6 : xo}" y="${pad.t - 12}" text-anchor="${W < 640 ? "end" : "middle"}" font-size="14" font-weight="700" fill="${CH.ink}">기준일 ${mdwOf(g.hist.dates[g.hi0])}</text>`;
  // 범위
  (spec.bands || []).forEach((bid) => {
    const L = it.lo[bid][i], U = it.hi[bid][i], col = spec.bandColor || COLORS[bid] || CH.navy;
    const pts = [[xo, y(g.hist.price[g.hi0]), y(g.hist.price[g.hi0])]];
    g.fdates.forEach((t, j) => { if (L[j] != null) pts.push([x(t), y(U[j]), y(L[j])]); });
    if (pts.length > 2) s += `<polygon fill="${col}" opacity="0.18" points="${pts.map((p) => `${p[0]},${p[1]}`).join(" ")} ${pts.slice().reverse().map((p) => `${p[0]},${p[2]}`).join(" ")}"/>`;
    g.soons.forEach(([a, b], k) => { const j = 10 + k; if (L[j] != null) s += `<rect x="${x(a) + 2}" width="${Math.max(2, x(b) - x(a) - 4)}" y="${y(U[j])}" height="${y(L[j]) - y(U[j])}" rx="6" fill="${col}" opacity="0.18"/>`; });
  });
  // 지난 예측(첫 화면): 실제 선 아래에 둘째 남색 점선
  if (spec.past && spec.past.length > 1) {
    s += `<polyline fill="none" stroke="${CH.navy2}" stroke-width="2" stroke-dasharray="6 4" stroke-linejoin="round" data-past="1" points="${spec.past.map(([k, v]) => `${x(g.D(g.hist.dates[k]))},${y(v)}`).join(" ")}"/>`;
  }
  // 실제
  const past = [], fut = [];
  for (let k = g.from; k <= g.to; k++) (k <= g.hi0 ? past : fut).push(`${x(g.D(g.hist.dates[k]))},${y(g.hist.price[k])}`);
  s += `<polyline fill="none" stroke="${CH.ink}" stroke-width="${c ? 1.6 : 2}" stroke-linejoin="round" points="${past.join(" ")}"/>`;
  if (fut.length) {
    s += `<polyline fill="none" stroke="${CH.ink}" stroke-width="${c ? 1.4 : 1.6}" stroke-dasharray="4 4" points="${past.at(-1)} ${fut.join(" ")}"/>`;
    if (!c) fut.forEach((p) => { const [px, py] = p.split(","); s += `<circle cx="${px}" cy="${py}" r="3" fill="#fff" stroke="${CH.ink}" stroke-width="1.6"/>`; });
  }
  g.soons.forEach(([a, b], k) => { const t = it.target[i][10 + k]; if (t != null) s += `<line x1="${x(a) + 6}" x2="${x(b) - 6}" y1="${y(t)}" y2="${y(t)}" stroke="${CH.ink}" stroke-width="${c ? 2 : 2.4}" stroke-dasharray="4 4"/>`; });
  // 모형 선
  const pillBoxes = [];
  (spec.lines || []).forEach((ln) => {
    const Pp = it.pred[ln.id][i];
    const pts = [`${xo},${y(g.hist.price[g.hi0])}`];
    g.fdates.forEach((t, j) => { if (Pp[j] != null) pts.push(`${x(t)},${y(Pp[j])}`); });
    const attr = `stroke="${ln.color}" stroke-width="${ln.width}" opacity="${ln.opacity ?? 1}" stroke-linecap="round" stroke-linejoin="round"`;
    s += `<g data-mid="${ln.id}"><polyline fill="none" ${attr} points="${pts.join(" ")}"/>`;
    g.soons.forEach(([a, b], k) => { const v = Pp[10 + k]; if (v != null) s += `<line x1="${x(a) + 6}" x2="${x(b) - 6}" y1="${y(v)}" y2="${y(v)}" ${attr}/>`; });
    if (ln.label && !c) {
      // 흰 알약 + 진한 글자(선·띠와 같은 남색이면 묻힌다). 2·3순 알약 자리를 먼저 잡고,
      // 10일 뒤 알약은 점 오른쪽 → 아래 → 위 → 왼쪽 가운데 순 알약과 6px 넘게 떨어진 첫 자리에 둔다(값이 급히 바뀌면 붙는다)
      const box = { l: pad.l + 2, r: W - 4, t: pad.t + 2, b: H - pad.b - 2 };
      const clampY = (yy, bh) => Math.max(box.t, Math.min(box.b - bh, yy));
      const clampX = (xx, bw) => Math.max(box.l, Math.min(box.r - bw, xx));
      const GAP = 6, hit = (p, q) => p.x < q.x + q.w + GAP && q.x < p.x + p.w + GAP && p.y < q.y + q.h + GAP && q.y < p.y + p.h + GAP;
      const taken = [];
      let pills = "";
      g.soons.forEach(([a0, b0], k) => {
        const sv = Pp[10 + k], wv = x(b0) - x(a0);
        if (sv == null) return;
        const lab = won(sv), bw = Math.round(lab.length * 9.6 + 16), bh = 26;
        if (wv < bw + 8) return;
        const cx = (x(a0) + x(b0)) / 2, by = clampY(y(sv) - bh / 2, bh);
        taken.push({ x: cx - bw / 2, y: by, w: bw, h: bh });
        pills += `<rect x="${cx - bw / 2}" y="${by}" width="${bw}" height="${bh}" rx="8" fill="#fff" stroke="${ln.color}" stroke-width="2"/>` +
          `<text x="${cx}" y="${by + 18}" text-anchor="middle" font-size="14" font-weight="800" fill="${CH.ink}">${lab}</text>`;
      });
      const v = Pp[9];
      if (v != null) {
        const lab = `${won(v)}원`, bw = Math.round(lab.length * 9.6 + 20), bh = 28;
        const px = x(g.fdates[9]), py = y(v);
        const spots = [[px + 10, py - bh / 2], [px - bw / 2, py + 12], [px - bw / 2, py - 12 - bh], [px - 10 - bw, py - bh / 2],
          [px - bw / 2, py + 48], [px - bw / 2, py - 48 - bh]]
          .map(([bx, by]) => ({ x: clampX(bx, bw), y: clampY(by, bh), w: bw, h: bh }));
        // 모두 막히면 순 알약과 가장 덜 겹치는 자리
        const area = (q) => taken.reduce((a, t) => a + Math.max(0, Math.min(q.x + q.w, t.x + t.w) - Math.max(q.x, t.x)) * Math.max(0, Math.min(q.y + q.h, t.y + t.h) - Math.max(q.y, t.y)), 0);
        const r = spots.find((q) => !taken.some((t) => hit(q, t))) || spots.reduce((a, q) => (area(q) < area(a) ? q : a));
        pillBoxes.push(r);
        pills = `<circle cx="${px}" cy="${py}" r="5" fill="${ln.color}" stroke="#fff" stroke-width="2"/>` +
          `<rect x="${r.x}" y="${r.y}" width="${bw}" height="${bh}" rx="8" fill="#fff" stroke="${ln.color}" stroke-width="2" data-pill="d10"/>` +
          `<text x="${r.x + bw / 2}" y="${r.y + 19}" text-anchor="middle" font-size="15" font-weight="800" fill="${CH.ink}">${lab}</text>` + pills;
      }
      s += pills;
      pillBoxes.push(...taken);
    }
    s += `</g>`;
  });
  if (spec.annotate && !c && W >= 640) {
    const bid = (spec.bands || [])[0];
    if (bid && it.hi[bid][i][4] != null) {
      // 띠 이름은 가격 알약과 겹치면 뺀다(범례에 같은 이름이 있다)
      const tx = x(g.fdates[4]), ty = Math.max(pad.t + 16, y(it.hi[bid][i][4]) - 10);
      const ctx = (drawFc.ctx ||= document.createElement("canvas").getContext("2d"));
      ctx.font = `14px ${getComputedStyle(svg).fontFamily}`;
      const tw = ctx.measureText("80% 예측구간").width;
      const tb = { x: tx - tw / 2, y: ty - 14, w: tw, h: 18 };
      const clash = pillBoxes.some((q) => tb.x < q.x + q.w + 4 && q.x < tb.x + tb.w + 4 && tb.y < q.y + q.h + 4 && q.y < tb.y + tb.h + 4);
      if (!clash) s += `<text x="${tx}" y="${ty}" text-anchor="middle" font-size="14" fill="${CH.navy}" data-band-label="1">80% 예측구간</text>`;
    }
  }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = s;
}

const fmtE = (v) => (v == null ? "–" : fmt(v, 1) + "%");


// 예측 살펴보기: 하나씩 보기(고른 모형만 진하게 + 범위, 나머지 회색) / 전체 보기(체크한 모형을 모두 색으로)
const EV_KEY = "cost-ev-checked";
function evChecked(ms) {
  if (!S.explore.checked) {
    const saved = JSON.parse(localStorage.getItem(EV_KEY) || "null");
    S.explore.checked = new Set(saved || ms.map((m) => m.id));
  }
  return S.explore.checked;
}
function saveChecked() { localStorage.setItem(EV_KEY, JSON.stringify([...S.explore.checked])); }

function renderExplore() {
  const it = S.items[S.item];
  const i = exploreIndex(it);
  const narrow = innerWidth < 640;  // 휴대폰: 과거 20거래일만, 하나씩 보기에선 다른 모델 옅은 선 생략(미래 12칸이 눌려 덩어리로 보이던 것)
  const g = fcGeom(it, i, narrow ? 20 : 30);
  const ms = selectedModels();
  const { rows, known } = rankModels(it, i, ms);
  const mode = S.explore.mode || "focus";
  $("eMode").querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === mode)));
  $("eTools").hidden = mode !== "all";
  $("eNote").hidden = known;
  $("eNote").textContent = known ? "" : "이 기준일은 아직 실제 가격이 다 나오지 않아, 전체 평가 기간 단기 성적순으로 놓았습니다.";
  if (!S.explore.focus || !ms.some((m) => m.id === S.explore.focus)) S.explore.focus = ms.some((m) => m.id === "ens_final") ? "ens_final" : rows[0].m.id;
  const checked = evChecked(ms);
  const ids = rows.map((r) => r.m.id);

  const draw = (hover) => {
    let lines, bands, dom;
    if (mode === "focus") {
      const fid = hover || S.explore.focus;
      lines = narrow ? [] : rows.filter((r) => r.m.id !== fid).map((r) => ({ id: r.m.id, color: CH.mute, width: 1.4 }));
      lines.push({ id: fid, color: CH.navy, width: 3, label: true });
      bands = [fid];
      dom = domainFor(it, i, g, ids, bands);
    } else {
      const on = ids.filter((id) => checked.has(id));
      lines = on.filter((id) => id !== hover).map((id) => ({ id, color: COLORS[id], width: hover ? 1.6 : 2.2, opacity: hover ? 0.25 : 1 }));
      if (hover && on.includes(hover)) lines.push({ id: hover, color: COLORS[hover], width: 3.4, label: true });
      bands = hover && on.includes(hover) ? [hover] : [];
      dom = domainFor(it, i, g, on.length ? on : [], bands);
    }
    drawFc($("eChart"), it, i, g, { dom, bands, lines, bandColor: mode === "focus" ? CH.navy : null });
    // 차트 아래 한 줄: 지금 굵게 그린 모델의 설명(터치·키보드에서도 보임)
    const did = hover || (mode === "focus" ? S.explore.focus : null);
    const dm = did && rows.find((r) => r.m.id === did);
    const html = dm ? `<b>${esc(dm.m.name)}</b>${dm.m.group ? ` · ${esc(dm.m.group)}` : ""}${dm.m.desc ? ` — ${esc(dm.m.desc)}` : ""}`
      : "행에 마우스를 올리거나 키보드로 옮기면 그 모델의 선이 굵어지고 설명이 여기에 나옵니다.";
    if ($("eDesc").innerHTML !== html) $("eDesc").innerHTML = html;
  };

  const rank = $("eRank");
  rank.classList.toggle("checks-on", mode === "all");
  rank.innerHTML = `<li class="ev-rank-head"><span>${known ? "그날 성적(1~10일 오차)" : "10일 뒤 예측"}</span><span>${known ? "2순 / 3순 오차" : ""}</span></li>` + rows.map((r, k) => {
    const id = r.m.id;
    const on = checked.has(id);
    const vals = `<span class="v">${known ? fmtE(r.short) : won(it.pred[id][i][9])}</span><span class="vh">${known ? `${fmtE(r.s2)} / ${fmtE(r.s3)}` : "10일 뒤"}</span>`;
    // 행 전체가 단추라 말풍선을 못 넣는다 → 설명은 차트 아래 줄(#eDesc)에 보이고, 낭독기에는 aria-describedby로 전한다
    const name = `<span class="nm"><span class="swatch" style="background:${COLORS[id]}"></span><span>${nbHy(esc(r.m.name))}</span></span>`;
    const dsc = r.m.desc ? `<span id="ed-${id}" hidden>${esc(r.m.desc)}</span>` : "";
    const db = r.m.desc ? ` aria-describedby="ed-${id}"` : "";
    return mode === "all"
      ? `<li><button type="button" class="rowb ${on ? "" : "off"}" data-id="${id}" role="checkbox" aria-checked="${on}"${db}><span class="rk">${k + 1}</span><input class="ck" type="checkbox" tabindex="-1" aria-hidden="true" ${on ? "checked" : ""}>${name}${vals}</button>${dsc}</li>`
      : `<li><button type="button" class="rowb" data-id="${id}" aria-pressed="${id === S.explore.focus}"${db}><span class="rk">${k + 1}</span>${name}${vals}</button>${dsc}</li>`;
  }).join("");
  rank.querySelectorAll(".rowb").forEach((b) => {
    const id = b.dataset.id;
    b.addEventListener("click", () => {
      if (mode === "all") {
        if (checked.has(id)) checked.delete(id); else checked.add(id);
        saveChecked();
        b.classList.toggle("off", !checked.has(id));
        b.setAttribute("aria-checked", String(checked.has(id)));
        b.querySelector(".ck").checked = checked.has(id);
        draw(null);
      } else {
        S.explore.focus = id;
        rank.querySelectorAll(".rowb").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        draw(null);
      }
    });
    b.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse" && (mode === "focus" || checked.has(id))) draw(id); });
    b.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") draw(null); });
    b.addEventListener("focus", () => { if (b.matches(":focus-visible") && (mode === "focus" || checked.has(id))) draw(id); });
    b.addEventListener("blur", () => { if (!b.matches(":hover")) draw(null); });
  });
  draw(null);
  renderExploreTable(it, i, g, rows.map((r) => r.m));
}

function renderExploreTable(it, i, g, ms) {
  const labs = S.meta.horizons.map((h, j) => (j < 10 ? `${h} 뒤 ${mdwOf(g.fdates[j])}` : `${h} (${it.soon_labels[i][j - 10]})`));
  $("eTable").innerHTML = `<thead><tr><th>예측 대상</th><th>실제</th>${ms.map((m) => `<th><span class="mname"><span class="swatch" style="background:${COLORS[m.id]}"></span>${mterm(m.id, m.name)}</span></th>`).join("")}</tr></thead><tbody>` +
    labs.map((lab, j) => {
      const t = it.target[i][j];
      return `<tr><td>${lab}</td><td>${won(t)}</td>` + ms.map((m) => {
        const p = it.pred[m.id][i][j];
        const e = t && p ? 100 * (p / t - 1) : null;
        return `<td>${won(p)} <span class="tag">${e == null ? "" : (e > 0 ? "+" : "") + fmt(e, 1) + "%"}</span></td>`;
      }).join("") + "</tr>";
    }).join("") + "</tbody>";
}

// ------------------------------------------------------------------ 탭: 시기별 오차
function renderTime() {
  const svg = $("tChart");
  const { W, H } = svgSize(svg);
  const key = S.itemAll;
  const win = +$("tWin").value;
  const hs = HG[$("hgroup").value];
  const metric = $("metric").value;
  const ms = selectedModels();
  const keys = key === "__all" ? S.meta.items.map((x) => x.key) : [key];
  const months = [...new Set(S.items[keys[0]].origins.map((d) => d.slice(0, 7)))];
  const series = ms.map((m) => ({
    m,
    v: months.map((_, k) => {
      const lo = months[Math.max(0, k - win + 1)], hiM = months[k];
      const per = keys.map((kk) => {
        const it = S.items[kk];
        return summarize(errors(it, m.id, hs, (i) => { const mm = it.origins[i].slice(0, 7); return mm >= lo && mm <= hiM; }, metric), metric);
      });
      return per.reduce((a, b) => a + b, 0) / per.length;
    }),
  }));
  const all = series.flatMap((s) => s.v).filter(isFinite);
  const nd = niceDomain(0, Math.max(...all), 5, { zero: true });
  const pad = { l: padLeft(nd.ticks.map((t) => t + "%")), r: 24, t: 24, b: 44 };
  const x = scale(0, months.length - 1, pad.l + 8, W - pad.r);
  const y = scale(nd.lo, nd.hi, H - pad.b, pad.t);
  let g = yAxis(pad, W, y, nd.ticks, (t) => t + "%");
  months.forEach((m, k) => {
    if (m.endsWith("-01")) g += `<line x1="${x(k)}" x2="${x(k)}" y1="${pad.t}" y2="${H - pad.b}" stroke="${CH.grid}"/>` + xLabel(x(k), H - pad.b + 26, m.slice(0, 4) + "년");
  });
  // 선이 많으면 안 보이니: 기준(점선) + 이 기간 평균이 가장 낮은 2개만 진하게, 나머지는 흐리게
  const avgOf = (x) => { const v = x.v.filter(isFinite); return v.reduce((a, b) => a + b, 0) / v.length; };
  const keep = new Set(["median7", ...emphasis(series.slice().sort((a, b) => avgOf(a) - avgOf(b)).map((x) => x.m.id))]);
  const bestTwo = [...keep].filter((id) => id !== "median7");
  const tcol = (id) => (id === bestTwo[0] ? CH.navy : id === bestTwo[1] ? CH.navy2 : id === "median7" ? CH.base : CH.mute);
  const line = (s) => `<polyline fill="none" stroke="${tcol(s.m.id)}" stroke-width="${keep.has(s.m.id) ? (s.m.id === bestTwo[0] ? 2.8 : 2.2) : 1.2}" stroke-linejoin="round" ${s.m.id === "median7" ? 'stroke-dasharray="6 5"' : ""} points="${s.v.map((v, k) => (isFinite(v) ? `${x(k)},${y(v)}` : "")).join(" ")}"><title>${esc(s.m.name)}</title></polyline>`;
  series.filter((s) => !keep.has(s.m.id)).forEach((s) => { g += line(s); });
  series.filter((s) => keep.has(s.m.id)).forEach((s) => { g += line(s); });
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = g;
  $("tLegend").innerHTML = [...bestTwo, "median7"].filter((id) => keep.has(id)).map((id) => `<span><span class="swatch" style="background:${tcol(id)}"></span>${nbHy(esc(ms.find((m) => m.id === id).name))}</span>`).join("") +
    `<span><span class="swatch" style="background:${CH.mute}"></span>나머지 모델</span>`;
  {
    // 모든 방법 평균이 가장 높았던 때 = 누구도 못 맞힌 때
    const avg = months.map((_, k) => { const v = series.map((x) => x.v[k]).filter(isFinite); return v.length ? v.reduce((a, b) => a + b, 0) / v.length : NaN; });
    let km = 0; avg.forEach((v, k) => { if (v > avg[km]) km = k; });
    const calm = avg.filter(isFinite).sort((a, b) => a - b)[Math.floor(avg.filter(isFinite).length / 2)];
    const iname = key === "__all" ? AVG_NAME() : S.items[key].name;
    $("tConc").innerHTML = `${esc(iname)}: 오차가 가장 높았던 시기는 <b>${months[km].slice(0, 4)}년 ${+months[km].slice(5)}월</b>(모델 평균 <b>${fmt(avg[km], 0)}%</b>, 전체 기간 중앙값 ${fmt(calm, 0)}%)이며, 이 시기에는 대부분 모델의 오차가 함께 컸습니다.`;
    const xk = x(km), yk = y(avg[km]);
    svg.insertAdjacentHTML("beforeend", `<circle cx="${xk}" cy="${yk}" r="7" fill="none" stroke="${CH.ink}" stroke-width="2"/><text x="${Math.min(W - 190, xk + 14)}" y="${Math.max(pad.t + 14, yk - 12)}" font-size="14" font-weight="700" fill="${CH.ink}">최대 오차 시기 ${months[km].slice(0, 4)}.${months[km].slice(5)}</text>`);
  }
}

// ------------------------------------------------------------------ 탭: 작형별 반입
function renderPhase() {
  const it = S.items[phaseKey()];
  document.querySelectorAll('.seg[data-item="pItem"] button').forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.v === it.key)));
  const svg = $("pChart");
  const { W, H } = svgSize(svg);
  const years = +$("pYears").value;
  const hist = it.history;
  const endD = new Date(hist.dates.at(-1) + "T00:00:00");
  const startD = new Date(endD); startD.setFullYear(startD.getFullYear() - years);
  let a = hist.dates.findIndex((d) => new Date(d + "T00:00:00") >= startD);
  if (a < 0) a = 0;
  const cols = Object.keys(it.phase_share);
  const D = (s) => new Date(s + "T00:00:00").getTime();
  const pad = { l: 72, r: 24, t: 16, b: 44 };
  const mid = Math.round(H * 0.55);
  const x = scale(D(hist.dates[a]), D(hist.dates.at(-1)), pad.l, W - pad.r);
  const y1 = scale(0, 1, mid - 18, pad.t);
  let g = "";
  g += yAxis(pad, W, y1, [0, 0.25, 0.5, 0.75, 1], (t) => t * 100 + "%");
  const step = Math.max(1, Math.floor((hist.dates.length - a) / 600));
  const idx = [];
  for (let k = a; k < hist.dates.length; k += step) idx.push(k);
  let base = idx.map(() => 0);
  const legendItems = [];
  cols.forEach((c, ci) => {
    const v = idx.map((k) => it.phase_share[c][k] ?? 0);
    if (Math.max(...v) < 0.02) return;
    const top = v.map((vv, n) => base[n] + vv);
    const color = PHASE_COLORS[ci % PHASE_COLORS.length];
    const pts = idx.map((k, n) => `${x(D(hist.dates[k]))},${y1(Math.min(1, top[n]))}`).join(" ") + " " +
      idx.map((k, n) => `${x(D(hist.dates[k]))},${y1(Math.min(1, base[n]))}`).reverse().join(" ");
    g += `<polygon points="${pts}" fill="${color}" stroke="#fff" stroke-width="0.6"><title>${PHASE_NAMES[c] || c}</title></polygon>`;
    base = top;
    legendItems.push({ id: c, name: PHASE_NAMES[c] || c, color });
  });
  if (legendItems.length) {
    // 품종(작형)으로 나뉘지 않은 반입량(규격 미표기 등)
    const pts = idx.map((k, n) => `${x(D(hist.dates[k]))},${y1(1)}`).join(" ") + " " + idx.map((k, n) => `${x(D(hist.dates[k]))},${y1(Math.min(1, base[n]))}`).reverse().join(" ");
    g += `<polygon points="${pts}" fill="${CH.track2}" stroke="#fff" stroke-width="0.6"><title>작형 미구분</title></polygon>`;
    legendItems.push({ id: "_etc", name: "작형 미구분", color: CH.track2 });
  }
  if (!legendItems.length) g += `<text x="${pad.l + 10}" y="${pad.t + 30}" font-size="14" fill="#5d6882">이 품목은 작형(품종)별 반입 비중을 쓰지 않습니다(한 품종 계열).</text>`;
  const pv = idx.map((k) => hist.price[k]);
  const nd2 = niceDomain(Math.min(...pv), Math.max(...pv), 4);
  const y2 = scale(nd2.lo, nd2.hi, H - pad.b, mid + 16);
  g += yAxis(pad, W, y2, nd2.ticks, won);
  g += `<polyline fill="none" stroke="${CH.navy}" stroke-width="1.6" stroke-linejoin="round" points="${idx.map((k) => `${x(D(hist.dates[k]))},${y2(hist.price[k])}`).join(" ")}"/>`;
  for (let yy = startD.getFullYear(); yy <= endD.getFullYear(); yy++) {
    [0, 6].forEach((mm) => {
      const t = new Date(yy, mm, 1).getTime();
      if (t < D(hist.dates[a]) || t > D(hist.dates.at(-1))) return;
      g += `<line x1="${x(t)}" x2="${x(t)}" y1="${pad.t}" y2="${H - pad.b}" stroke="${mm ? CH.grid : "#dfe3ea"}"/>` + xLabel(x(t), H - pad.b + 26, `${yy}.${String(mm + 1).padStart(2, "0")}`);
    });
  }
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = g;
  legend($("pLegend"), [...legendItems, { id: "_p", name: "평균 경락가", color: CH.navy }]);
}


// ------------------------------------------------------------------ 탭: 직접 돌려보기
const LAB = { schema: null, model: "analog", params: {}, target: "ens_gate", polling: null, last: null };
const RUNS_KEY = "cost-lab-runs";

async function labSchema() {
  if (LAB.schema) return LAB.schema;
  const r = await fetch("api/schema");
  if (!r.ok) throw new Error(`api/schema ${r.status}`);
  LAB.schema = await r.json();
  return LAB.schema;
}
function labError(what, e, retry) {
  const el = $("labStatus");
  showError(el, what, e, retry);
  el.className = "lab-status err";
}

function labDefaults(model) {
  const o = {};
  LAB.schema.models[model].params.forEach((p) => { o[p.key] = p.default; });
  return o;
}

function fmtParam(p, v) {
  if (p.type === "choice") return (p.options.find((o) => o[0] === v) || [v, v])[1];
  if (p.type === "int") return String(v);
  return Number(v).toLocaleString("ko-KR", { maximumFractionDigits: 3 });
}


// 파라미터 설명과 예시
const PARAM_FX = {
  median7: { window: "늘리면 더 차분해져 급변에 늦게 반응, 줄이면 최근 값에 민감해집니다.", agg: "평균은 하루 튀는 값에 끌려가고, 중앙값은 덜 끌려갑니다." },
  seasonal: { years: "늘리면 여러 해 평균이라 안정적, 줄이면 작년 흐름을 그대로 따릅니다." },
  analog: { k: "늘리면 무난한(평균에 가까운) 예측, 줄이면 가장 닮은 몇 사례에 크게 좌우됩니다.", season_days: "넓히면 다른 계절 사례까지 섞이고, 좁히면 같은 철 사례만 봅니다.", combine: "평균은 극단 사례에 끌려가고, 중앙값은 덜 끌려갑니다." },
  ets: { window: "짧으면 최근 추세를 강하게 따라가고, 길면 오랜 평균 흐름을 봅니다.", trend: "감쇠 추세는 추세가 점점 약해진다고 봐 보통 가장 안전합니다. 직선은 추세를 끝까지 이어 그립니다." },
  decomp: { window: "짧으면 최근 움직임 중심, 길면 오랜 흐름 중심.", smooth: "크면 계절 모양을 매끈하게(큰 흐름만), 작으면 날짜별 굴곡을 살립니다." },
  ridge_vol: { alpha: "크게 하면 단순한 규칙(과거를 덜 외움), 작게 하면 복잡한 규칙.", half_life: "값을 주면 최근 자료를 더 무겁게 봅니다(예: 2년이면 2년 전 자료는 절반 무게)." },
  lgbm_vol: { features: "사용할 특징 변수. 반입량·작형 비중을 넣어도 백테스트 MAPE 차이는 작았습니다.", n_estimators: "나무를 늘리면 더 세밀하게 배우지만 오래 걸리고 외우기 쉬워집니다.", learning_rate: "낮추면 조금씩 신중하게 배웁니다(대신 나무를 늘려야).", num_leaves: "크면 복잡한 규칙까지 배우지만 과거를 외울 위험이 커집니다.", min_child_samples: "크면 사례가 많이 모인 규칙만 믿어 단순해집니다.", objective: "L1은 튀는 날에 덜 휘둘리고, L2는 큰 오차를 더 강하게 줄이려 합니다.", half_life: "값을 주면 최근 자료를 더 무겁게 봅니다.", refit: "분기마다가 빠르고, 매달이 기본 결과와 같은 조건입니다." },
  hybrid: { base_model: "보정을 받을 바탕 통계 모델.", shrink: "0이면 보정을 안 하고, 1이면 배운 보정을 그대로 씁니다.", phase: "작형 비중을 보정 모델의 특징 변수로 쓸지.", num_leaves: "크면 복잡한 보정까지 배웁니다.", n_estimators: "나무 수." },
  chronos: { size: "small이 더 크고 정확한 편, tiny는 빠릅니다.", context: "길면 먼 과거까지 보고, 짧으면 최근 흐름만 봅니다.", use_log: "로그는 '몇 %' 움직임으로 봅니다." },
  ens_gate: { topk: "조합할 상위 모델 수 k. 1이면 직전 성과 1위 모델만 씁니다.", window: "성과를 평가하는 과거 기간(개월). 짧으면 최근 성과 변화에 빨리 반응합니다.", shrink: "1이면 오차 역수 가중만, 0이면 균등 가중입니다." },
  interval: { method: "ACI는 최근 구간 이탈률이 목표보다 높으면 구간을 넓히고, 낮으면 좁힙니다.", coverage: "높이면 구간이 넓어지고 이탈이 줄어듭니다.", window: "구간 폭을 정할 때 쓰는 과거 오차 기간(개월).", gamma: "ACI 보정 속도. 크면 빨리 적응하지만 폭이 크게 변동합니다." },
};
const PRESETS = {
  median7: [["빠르게 반응", { window: 3 }], ["느긋하게", { window: 15 }]],
  analog: [["닮은 사례 소수", { k: 8, season_days: 30 }], ["넓게 많이", { k: 50, season_days: 90 }]],
  ets: [["최근 흐름 중심", { window: 90 }], ["긴 흐름·추세 없음", { window: 500, trend: "none" }]],
  decomp: [["굴곡 살리기", { smooth: 5 }], ["매끈하게", { smooth: 35 }]],
  lgbm_vol: [["단순하게", { num_leaves: 7, min_child_samples: 100 }], ["복잡하게", { num_leaves: 63, min_child_samples: 10 }]],
  ens_gate: [["상위 1개", { topk: 1 }], ["상위 6개·균등", { topk: 6, shrink: 0 }]],
  interval: [["50% 구간", { coverage: 0.5 }], ["95% 구간", { coverage: 0.95 }]],
  chronos: [["짧게 보기", { context: 128 }], ["길게 보기", { context: 1024 }]],
};

// 로그 눈금 슬라이더(alpha 등): 0~1000 위치 ↔ 값
const toPos = (p, v) => (p.log ? Math.round(1000 * Math.log(v / p.min) / Math.log(p.max / p.min)) : v);
const fromPos = (p, x) => (p.log ? +(p.min * (p.max / p.min) ** (x / 1000)).toPrecision(2) : (p.type === "int" ? Math.round(x) : +(+x).toFixed(3)));

async function renderLab() {
  const box = $("labModels");
  try { await labSchema(); } catch (e) {
    labError("모델 실험 설정을 불러오지 못했습니다.", e, () => { $("labStatus").textContent = "다시 연결하는 중…"; $("labStatus").className = "lab-status"; renderLab(); });
    return;
  }
  if (!box.dataset.ready) {
    if ($("labStatus").classList.contains("err")) { $("labStatus").textContent = ""; $("labStatus").className = "lab-status"; }
    box.innerHTML = Object.entries(LAB.schema.models).map(([k, m]) => `<button type="button" class="chip" data-m="${k}" aria-pressed="${k === LAB.model}">${nbHy(esc(m.name))}</button>`).join("");
    box.addEventListener("click", (e) => {
      const b = e.target.closest("[data-m]"); if (!b) return;
      LAB.model = b.dataset.m; LAB.params = labDefaults(LAB.model);
      box.querySelectorAll(".chip").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      drawParams();
    });
    LAB.params = labDefaults(LAB.model);
    box.dataset.ready = "1";
    drawParams();
  }
  drawHistory();
  if (LAB.last) drawLabResult(LAB.last);
}

function drawParams() {
  const m = LAB.schema.models[LAB.model];
  const defs = labDefaults(LAB.model);
  let html = "";
  if (m.model_pick) {
    html += `<div class="param"><span class="label">예측구간을 계산할 모델</span><div class="select"><select id="labTarget">${S.meta.models.map((x) => `<option value="${x.id}" ${x.id === LAB.target ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></div></div>`;
  }
  html += m.params.map((p) => {
    const v = LAB.params[p.key];
    const changed = v !== defs[p.key];
    if (p.type === "choice") {
      return `<div class="param"><span class="label">${esc(p.label)}</span><div class="seg" data-k="${p.key}" role="group" aria-label="${esc(p.label)}">` +
        p.options.map((o) => `<button type="button" data-v="${o[0]}" aria-pressed="${o[0] === v}">${esc(o[1])}</button>`).join("") + "</div>" +
        (PARAM_FX[LAB.model]?.[p.key] ? `<span class="eff">${esc(PARAM_FX[LAB.model][p.key])}</span>` : "") + "</div>";
    }
    const min = p.log ? 0 : p.min, max = p.log ? 1000 : p.max, step = p.log ? 1 : p.step;
    return `<label class="param"><span class="label">${esc(p.label)} <span class="val ${changed ? "changed" : ""}" data-val="${p.key}">${fmtParam(p, v)}</span></span>` +
      `<input type="range" data-k="${p.key}" min="${min}" max="${max}" step="${step}" value="${toPos(p, v)}">` +
      `<span class="hint">기본 ${fmtParam(p, p.default)} · ${fmtParam(p, p.min)}~${fmtParam(p, p.max)}</span>` +
      (PARAM_FX[LAB.model]?.[p.key] ? `<span class="eff">${esc(PARAM_FX[LAB.model][p.key])}</span>` : "") + `</label>`;
  }).join("");
  const box = $("labParams");
  const pr = PRESETS[LAB.model] || [];
  box.innerHTML = (pr.length ? `<div class="presets" style="grid-column:1/-1"><span class="lbl">파라미터 예시</span>${pr.map((x, k) => `<button type="button" class="btn gray sm" data-preset="${k}">${esc(x[0])}</button>`).join("")}</div>` : "") + html;
  box.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => {
    LAB.params = { ...labDefaults(LAB.model), ...pr[+b.dataset.preset][1] };
    drawParams();
    $("labStatus").textContent = `'${pr[+b.dataset.preset][0]}' 묶음을 넣었습니다. '다시 계산'을 누르세요.`;
  }));
  box.querySelectorAll("input[type=range]").forEach((inp) => inp.addEventListener("input", () => {
    const p = m.params.find((x) => x.key === inp.dataset.k);
    LAB.params[p.key] = fromPos(p, +inp.value);
    const el = box.querySelector(`[data-val="${p.key}"]`);
    el.textContent = fmtParam(p, LAB.params[p.key]);
    el.classList.toggle("changed", LAB.params[p.key] !== defs[p.key]);
  }));
  box.querySelectorAll(".seg[data-k]").forEach((seg) => seg.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-v]"); if (!b) return;
    LAB.params[seg.dataset.k] = b.dataset.v;
    seg.querySelectorAll("button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
  }));
  $("labTarget")?.addEventListener("change", (e) => { LAB.target = e.target.value; });
  const secs = m.secs;
  $("labStatus").textContent = `예상 계산 시간 약 ${secs < 60 ? secs + "초" : Math.round(secs / 60) + "분"}`;
  $("labStatus").className = "lab-status";
}

async function labRun() {
  if (!LAB.schema) {  // 설정을 못 받은 상태면 설정부터 다시 받는다(단추가 죽지 않게)
    $("labStatus").className = "lab-status"; $("labStatus").textContent = "계산 서버에 다시 연결하는 중…";
    await renderLab();
    if (!LAB.schema) return;
  }
  const body = { item: S.item, model: LAB.model, params: LAB.params };
  if (LAB.model === "interval") body.target_model = LAB.target;
  $("labRun").disabled = true;
  $("labStatus").className = "lab-status";
  $("labStatus").textContent = "보내는 중…";
  try {
    const r = await fetch("api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    let j = {};
    try { j = await r.json(); } catch (_) { /* 서버 오류 화면(HTML) */ }
    if (!r.ok) throw new Error(`api/run ${r.status}`);
    pollJob(j.job, body);
  } catch (e) {
    labError("계산을 시작하지 못했습니다.", e, labRun);
    $("labRun").disabled = false;
  }
}

function pollJob(id, body) {
  clearTimeout(LAB.polling);
  const t0 = Date.now();
  let fails = 0;
  const tick = async () => {
    try {
      const r = await fetch(`api/job/${id}`);
      const st = await r.json();
      fails = 0;
      if (st.status === "done") {
        $("labRun").disabled = false;
        $("labStatus").textContent = `끝 · 계산 ${st.result.secs ?? "–"}초`;
        LAB.last = st.result;
        saveRun(id, body, st.result);
        drawLabResult(st.result);
        drawHistory();
        return;
      }
      if (st.status === "error" || st.status === "missing") {
        $("labRun").disabled = false;
        labError(st.status === "missing" ? "서버에서 이 계산을 찾지 못했습니다(서버가 다시 시작됐을 수 있습니다)."
          : "계산 중에 문제가 생겼습니다. 설정을 바꾸거나 기본값으로 계산해 보세요.", null, labRun);
        return;
      }
      const sec = Math.round((Date.now() - t0) / 1000);
      $("labStatus").className = "lab-status";
      $("labStatus").textContent = st.status === "queued" ? `차례를 기다리는 중(앞에 ${Math.max(0, st.ahead || 0)}건) · ${sec}초` : `${st.msg || "계산 중"} · ${sec}초`;
    } catch (e) {  // 잠시 끊김은 다시 시도하되, 길어지면 알리고 2분 넘게 끊기면 멈춘다
      fails++;
      if (fails >= 80) {
        $("labRun").disabled = false;
        labError("계산 서버와 연결이 끊겼습니다.", e, () => { $("labRun").disabled = true; pollJob(id, body); });
        return;
      }
      if (fails >= 3) { $("labStatus").className = "lab-status"; $("labStatus").textContent = "연결이 불안정합니다. 다시 연결하는 중…"; }
    }
    LAB.polling = setTimeout(tick, 1500);
  };
  tick();
}

function saveRun(id, body, res) {
  const list = JSON.parse(localStorage.getItem(RUNS_KEY) || "[]").filter((x) => x.id !== id);
  const summary = res.kind === "interval" ? { cov: res.coverage, width: res.width } : { short: res.mine.short, mid: res.mine.mid, dshort: res.default.short, dmid: res.default.mid };
  list.unshift({ id, body, summary, at: new Date().toISOString().slice(0, 16).replace("T", " ") });
  localStorage.setItem(RUNS_KEY, JSON.stringify(list.slice(0, 20)));
}

function drawHistory() {
  const list = JSON.parse(localStorage.getItem(RUNS_KEY) || "[]");
  $("labHistCard").hidden = !list.length;
  if (!list.length) return;
  const itemName = (k) => (S.meta.items.find((x) => x.key === k) || {}).name || k;
  $("labHist").innerHTML = `<thead><tr><th>품목·모델</th><th>바꾼 설정</th><th>단기</th><th>중기</th></tr></thead><tbody>` + list.map((x, i) => {
    const m = LAB.schema.models[x.body.model];
    const defs = labDefaults(x.body.model);
    const ch = m.params.filter((p) => x.body.params[p.key] !== defs[p.key]).map((p) => `${p.label} ${fmtParam(p, x.body.params[p.key])}`).join(", ") || "기본값";
    const s = x.summary;
    const cell = (v, dv) => (v == null ? "–" : `${fmt(v, 2)}%` + (dv != null ? ` <span class="tag">${v < dv ? "▼" : v > dv ? "▲" : ""}${fmt(Math.abs(v - dv), 2)}</span>` : ""));
    const right = x.body.model === "interval" ? `<td>포함 ${fmt(s.cov, 1)}%</td><td>폭 ${fmt(s.width, 1)}%</td>` : `<td>${cell(s.short, s.dshort)}</td><td>${cell(s.mid, s.dmid)}</td>`;
    // 첫 칸을 단추로: 키보드·낭독기로도 열 수 있고, 터치에서도 누를 수 있다는 표시(밑줄·›)가 보인다. 줄 어디를 눌러도 같은 동작
    return `<tr data-i="${i}"><td><button type="button" class="hbtn"><span class="mname">${itemName(x.body.item)} · ${nbHy(esc(m.name))}</span><span class="sr-only"> 결과 다시 보기</span><span class="hbtn-ic" aria-hidden="true">›</span></button></td><td>${esc(ch)}</td>${right}</tr>`;
  }).join("") + "</tbody>";
  $("labHist").querySelectorAll("tr[data-i]").forEach((tr) => tr.addEventListener("click", async () => {
    const x = list[+tr.dataset.i];
    try {
      const st = await (await fetch(`api/job/${x.id}`)).json();
      if (st.status === "done") { LAB.last = st.result; drawLabResult(st.result); $("labResultCard").scrollIntoView({ block: "start", behavior: REDUCED() ? "auto" : "smooth" }); }
      else labError("이 기록의 결과가 서버에 남아 있지 않습니다. 같은 설정으로 다시 계산해 주세요.", null, null);
    } catch (e) { labError("실행 기록을 불러오지 못했습니다.", e, null); }
  }));
}

function lineChart(svg, labels, series, opts = {}) {
  const { W, H } = svgSize(svg);
  const all = series.flatMap((s) => s.v).filter((v) => v != null && isFinite(v)).concat(opts.ref != null ? [opts.ref] : []);
  const nd = niceDomain(opts.min != null ? Math.min(opts.min, ...all) : Math.min(...all), Math.max(...all), 4, { zero: opts.min === 0 });
  const pad = { l: padLeft(nd.ticks.map((t) => t + "%")), r: 24, t: 16, b: 44 };
  const x = scale(0, labels.length - 1, pad.l + 12, W - pad.r - 12);
  const y = scale(nd.lo, nd.hi, H - pad.b, pad.t);
  let g = yAxis(pad, W, y, nd.ticks, (t) => t + "%");
  const every = Math.max(1, Math.ceil(labels.length / 12));
  labels.forEach((l, j) => { if (j % every === 0) g += xLabel(x(j), H - pad.b + 26, esc(l)); });
  if (opts.ref != null) g += `<line x1="${pad.l}" x2="${W - pad.r}" y1="${y(opts.ref)}" y2="${y(opts.ref)}" stroke="${CH.ink}" stroke-dasharray="5 4"/>`;
  series.forEach((s) => {
    const pts = s.v.map((v, j) => (v == null || !isFinite(v) ? null : `${x(j)},${y(v)}`)).filter(Boolean).join(" ");
    g += `<polyline fill="none" stroke="${s.color}" stroke-width="${s.w || 2}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ""} points="${pts}"/>`;
    if (labels.length <= 14) s.v.forEach((v, j) => { if (v != null) g += `<circle cx="${x(j)}" cy="${y(v)}" r="3" fill="${s.color}"><title>${esc(s.name)} ${esc(labels[j])} ${fmt(v, 2)}%</title></circle>`; });
  });
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  svg.innerHTML = g;
}

function drawLabResult(res) {
  $("labResultCard").hidden = false;
  const spec = res.spec;
  const m = LAB.schema.models[spec.model];
  const itemName = (S.meta.items.find((x) => x.key === spec.item) || {}).name;
  const H = S.meta.horizons;
  const mine = CH.navy, def = CH.navy2, base = CH.base;
  if (res.kind === "interval") {
    const tname = (S.meta.models.find((x) => x.id === res.target_model) || {}).name;
    $("labResultTitle").textContent = `${itemName} · ${tname} 예측구간 포함률 ${fmt(res.coverage, 1)}%`;
    $("labResultSub").textContent = `목표 ${fmt(res.goal, 0)}% · 평균 폭 ${fmt(res.width, 1)}% · 위: 기간별 포함률(점선 = 목표) · 아래: 월별 포함률(단기)`;
    lineChart($("labChart"), H, [{ name: "포함률", color: mine, v: res.by_h_cov, w: 3 }], { ref: res.goal, min: Math.min(40, ...res.by_h_cov.filter((v) => v != null)) });
    const ks = Object.keys(res.monthly_cov);
    lineChart($("labMonthly"), ks.map((k) => k.replace("-", ".")), [{ name: "월별", color: mine, v: ks.map((k) => res.monthly_cov[k]) }], { ref: res.goal, min: 0 });
    legend($("labLegend"), [{ id: "_m", name: "내 설정 포함률", color: mine }, { id: "_g", name: "목표", color: "#111" }]);
    return;
  }
  const gain = (100 * (res.default.short - res.mine.short)) / res.default.short;
  const gainMid = (100 * (res.default.mid - res.mine.mid)) / res.default.mid;
  const word = (g) => (Math.abs(g) < 0.5 ? "거의 같음" : g > 0 ? `${fmt(g, 1)}% 줄어듦` : `${fmt(-g, 1)}% 늘어남`);
  $("labResultTitle").textContent = `${itemName} · ${m.name}: 단기 오차 ${word(gain)}, 중기 ${word(gainMid)}`;
  $("labResultSub").textContent = `내 설정 단기 ${fmt(res.mine.short, 2)}% · 중기 ${fmt(res.mine.mid, 2)}% | 기본 설정 ${fmt(res.default.short, 2)}% · ${fmt(res.default.mid, 2)}% | 7일 중앙값 ${fmt(res.median7.short, 2)}% · ${fmt(res.median7.mid, 2)}% · 아래: 월별 단기 오차`;
  lineChart($("labChart"), H, [
    { name: "7일 중앙값", color: base, v: res.median7.by_h, dash: "4 4" },
    { name: "기본 설정", color: def, v: res.default.by_h },
    { name: "내 설정", color: mine, v: res.mine.by_h, w: 3 },
  ]);
  const ks = Object.keys(res.mine.monthly);
  {
    const diffs = ks.map((k) => ({ k, d: res.default.monthly[k] - res.mine.monthly[k] })).filter((x) => isFinite(x.d));
    const better = diffs.filter((x) => x.d > 0.2).length, worse = diffs.filter((x) => x.d < -0.2).length;
    const top = diffs.slice().sort((a, b) => b.d - a.d)[0], bot = diffs.slice().sort((a, b) => a.d - b.d)[0];
    const ym = (k) => `${k.slice(0, 4)}년 ${+k.slice(5)}월`;
    $("labResultSub").textContent += ` · 달별로 보면 좋아진 달 ${better}개, 나빠진 달 ${worse}개` +
      (top && top.d > 0.2 ? ` · 가장 좋아진 때 ${ym(top.k)}(−${fmt(top.d, 1)}%p)` : "") + (bot && bot.d < -0.2 ? ` · 가장 나빠진 때 ${ym(bot.k)}(+${fmt(-bot.d, 1)}%p)` : "");
  }
  lineChart($("labMonthly"), ks.map((k) => k.replace("-", ".")), [
    { name: "기본 설정", color: def, v: ks.map((k) => res.default.monthly[k]) },
    { name: "내 설정", color: mine, v: ks.map((k) => res.mine.monthly[k]), w: 2.4 },
  ]);
  legend($("labLegend"), [{ id: "_m", name: "내 설정", color: mine }, { id: "_d", name: "기본 설정", color: def }, { id: "_b", name: "7일 중앙값", color: base }]);
}

// ------------------------------------------------------------------ 탭: 방법
function buildMethodToc(box) {
  const toc = $("methodToc");
  const hs = [...box.querySelectorAll("h2[id]")];
  toc.innerHTML = hs.map((h) => {
    const t = h.textContent.replace(/:.*$/, "").replace(/\(.*\)$/, "").replace(/, 자세히$/, "").trim();
    return `<a href="#${h.id}" data-id="${h.id}">${esc(t)}</a>`;
  }).join("");
  toc.addEventListener("click", (e) => {
    const a = e.target.closest("a"); if (!a) return;
    e.preventDefault();
    document.getElementById(a.dataset.id).scrollIntoView({ block: "start" });
  });
  const mark = () => {
    let cur = hs[0];
    for (const h of hs) if (h.getBoundingClientRect().top < 140) cur = h;
    toc.querySelectorAll("a").forEach((a) => a.classList.toggle("on", a.dataset.id === cur.id));
    const on = toc.querySelector("a.on");
    if (on && getComputedStyle(toc).overflowX === "auto") toc.scrollLeft = on.offsetLeft - 16;
  };
  addEventListener("scroll", () => { if (S.tab === "method") mark(); }, { passive: true });
  mark();
}

async function renderMethod() {
  const box = $("methodBox");
  if (box.dataset.ready) return;
  box.innerHTML = '<p class="card-sub" role="status">불러오는 중…</p>';
  try {
    const r = await fetch("method.html");
    if (!r.ok) throw new Error(`method.html ${r.status}`);
    // method.html은 혼자 열어도 되는 문서(직접 열면 이 화면으로 넘어옴) — 본문 <article id="note">만 꺼내 붙인다(예전 조각 형식이면 body 전체)
    const doc = new DOMParser().parseFromString(await r.text(), "text/html");
    box.replaceChildren(...(doc.getElementById("note") || doc.body).childNodes);
    box.dataset.ready = "1";
    buildMethodToc(box);
  } catch (e) {
    box.innerHTML = '<p class="card-sub" role="status"></p>';
    showError(box.firstChild, "공부 노트를 불러오지 못했습니다.", e, renderMethod);
  }
}

// ------------------------------------------------------------------
// 화면마다 계산에 쓰는 조건(조건 바꾸기에 이것만 보인다)
//  기간별 오차는 예측 기간을 가로축에 모두 펼치고, 시기별 오차는 자기 묶음으로 기간을 나누고, 예측구간은 포함률이라 오차 지표를 안 쓴다.
//  예측 돌아보기는 그날 하루의 성적이라 모델 고르기만 쓴다.
const CONDS = {
  board: ["period", "hgroup", "metric", "moves", "models"],
  horizon: ["period", "metric", "moves", "models"],
  time: ["hgroup", "metric", "moves", "models"],
  cover: ["period", "hgroup", "moves", "models"],
  explore: ["models"],
};
let renderSeq = 0;
async function render() {
  if (!S.meta) return;
  const seq = ++renderSeq;
  $("modelCount").textContent = `${S.models.size}개 고름(전체 ${S.meta.models.length}개)`;
  // 조건 바꾸기: 이 화면 계산에 실제로 쓰는 조건만 보이고, 요약 줄도 그 조건만
  const conds = CONDS[S.tab] || [];
  $("filtersWrap").hidden = !conds.length;
  document.querySelectorAll("#filtersWrap [data-cond]").forEach((el) => { el.hidden = !conds.includes(el.dataset.cond); });
  syncItemSegs();
  $("condSummary").textContent = "지금: " + conds.map((c) => (c === "models" ? `모델 ${S.models.size}개` : $(c).selectedOptions[0].text)).join(" · ");
  const need = (NEEDS[S.tab] || (() => []))().filter((k) => !S.items[k]);
  const ld = $("loading");
  const showTab = () => document.querySelectorAll(".tab").forEach((t) => { t.hidden = t.id !== `tab-${S.tab}`; });
  if (S.tab === "eco" && !ECO.data) {
    ld.textContent = "친환경 가격 자료를 불러오는 중…"; ld.hidden = false;
    document.querySelectorAll(".tab").forEach((t) => { t.hidden = true; });
    try { await loadEco(); } catch (e) { if (seq === renderSeq) showError(ld, "친환경 가격 자료를 받지 못했습니다.", e, () => render()); return; }
    if (seq !== renderSeq) return;
  }
  if (need.length || (S.tab === "live" && !S.track)) {
    ld.textContent = "품목별 전체 결과를 불러오는 중…";
    ld.hidden = false;
    document.querySelectorAll(".tab").forEach((t) => { t.hidden = true; });
    try {
      await Promise.all(need.map(loadItem).concat(S.tab === "live" && !S.track ? [getJson("data/track.json").then((t) => { S.track = t; })] : []));
    } catch (e) {
      if (seq === renderSeq) showError(ld, "이 화면에 필요한 자료를 받지 못했습니다.", e, () => render());
      return;
    }
    if (seq !== renderSeq) return;
  }
  ld.hidden = true;  // 앞 화면의 오류 안내가 다른 화면에 남지 않게
  showTab();
  ({ today: renderToday, board: renderBoard, cover: renderCover, horizon: renderHorizon, explore: renderExplore, time: renderTime, lab: renderLab, phase: renderPhase, method: renderMethod, live: renderLive, eco: renderEco })[S.tab]();
}
let rt;
let lastW = 0;
new ResizeObserver(() => {
  const w = document.querySelector("main").clientWidth;
  if (w === lastW) return;
  lastW = w;
  clearTimeout(rt); rt = setTimeout(render, 120);
}).observe(document.querySelector("main"));
start();
