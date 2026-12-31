let sessionId;
try {
  sessionId = localStorage.getItem("stykovka_sid") || crypto.randomUUID();
  localStorage.setItem("stykovka_sid", sessionId);
} catch { sessionId = "s" + Date.now() + Math.random().toString(16).slice(2); }

const $ = (id) => document.getElementById(id);
const home = $("home"), tripEl = $("trip"), form = $("plan-form"), queryInput = $("query"), statusEl = $("status");
const MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа", "сентября", "октября", "ноября", "декабря"];
const HOUR = 60, DAY = 1440, MAX_DELAY = 24 * HOUR;
let trip = null, selectedId = null, busy = false, axis = null, message = "";
const opened = new Set();
let talk = [], thinking = false;
let hotelTalk = [], hotelBusy = false, hotelChoices = [], hotelSuggest = null, hotelNote = "";
let roadBusy = false, roadChoices = { outbound: [], inbound: [] }, roadNote = "";
let trustLimit = 3000;
try { trustLimit = Number(localStorage.getItem("stykovka_limit") || 3000) || 3000; } catch { /* лимит остаётся 3000 */ }

/* ---------- мелочи ---------- */
async function post(url, body) {
  const res = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: sessionId, ...body }) });
  return res.json();
}
const track = (name, props = {}) => post("/api/event", { name, props }).catch(() => {});
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => new Intl.NumberFormat("ru-RU").format(Math.round(n || 0)) + " ₽";
const plural = (n, one, few, many) => { const a = n % 10, b = n % 100; return a === 1 && b !== 11 ? one : a >= 2 && a <= 4 && (b < 12 || b > 14) ? few : many; };
const nights = (n) => `${n} ${plural(n, "ночь", "ночи", "ночей")}`;
const vehicle = (code) => ({ avia: "Самолёт", railway: "Поезд", rail: "Поезд", bus: "Автобус", etrain: "Электричка" }[code] || code || "Дорога");
const place = (name) => String(name || "").replace(/\s*\(\d+\)\s*$/, "");

// Время в билетах местное: считаем в минутах по цифрам на билете, без перевода поясов.
function mins(iso) {
  const m = String(iso || "").match(/^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/);
  return m ? Date.UTC(m[1], m[2] - 1, m[3], m[4] || 0, m[5] || 0) / 60000 : null;
}
const clock = (t) => new Date(t * 60000).toISOString().slice(11, 16);
const dayName = (t) => { const d = new Date(t * 60000); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
function range(from, to) {
  const a = dayName(mins(from)).split(" "), b = dayName(mins(to)).split(" ");
  return a[1] === b[1] ? `${a[0]}–${b[0]} ${b[1]}` : `${a.join(" ")} – ${b.join(" ")}`;
}
function hoursText(min) { const h = Math.floor(min / 60), m = min % 60; return [h && `${h} ч`, m && `${m} мин`].filter(Boolean).join(" ") || "0 ч"; }
const human = (text) => String(text || "")
  .replace(/(\d{4}-\d{2}-\d{2})/g, (d) => dayName(mins(d)))
  .replace(/\b(\d{4,}) ₽/g, (_, n) => money(+n))
  .replace(/\bavia\b/g, "самолёт").replace(/\brail(way)?\b/g, "поезд").replace(/\bbus\b/g, "автобус").replace(/\betrain\b/g, "электричка")
  .replace("По прогнозу/климату", "По погоде");
const option = () => trip.options.find((o) => o.id === selectedId) || trip.options[0];

/* ---------- запрос ---------- */
try { if (!sessionStorage.getItem("stykovka_started")) { sessionStorage.setItem("stykovka_started", "1"); track("session_started"); } } catch { track("session_started"); }

document.querySelectorAll(".examples button").forEach((b) => b.addEventListener("click", () => { queryInput.value = b.dataset.q; form.requestSubmit(); }));
queryInput.addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); form.requestSubmit(); } });

function say(title, text = "") { statusEl.innerHTML = title ? `<b>${esc(title)}</b>${esc(text)}` : ""; }
function setBusy(v) {
  busy = v; home.classList.toggle("busy", v); home.querySelectorAll("button").forEach((b) => { b.disabled = v; });
  const road = home.querySelector(".h-road span");
  if (road) road.textContent = v ? "Ищем дорогу" : "Ночь в дороге";
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  const query = queryInput.value.trim();
  if (busy) return;
  if (!query) { say("Напишите, куда и когда", "Например: Казань 9–11 января, вдвоём, до 45 000 ₽"); queryInput.focus(); return; }
  setBusy(true);
  say("Собираю поездку", "Ищу дорогу туда и обратно, отель с дня приезда и погоду. Это живой поиск, он занимает до минуты.");
  try {
    const data = await post("/api/plan", { query });
    if (data.need_clarification) {
      say("Добавьте в запрос", (data.brief.missing_ru || []).join(", "));
      queryInput.focus();
    } else if (data.error) {
      say("Поездка не собралась", data.payload ? "На эти даты у Туту нет вариантов. Сдвиньте даты или выберите другой город." : data.error);
    } else { say(""); setBusy(false); openTrip(data); }
  } catch { say("Нет связи с сервером", "Проверьте интернет и нажмите «Собрать поездку» ещё раз."); }
  finally { setBusy(false); }
});

function openTrip(data) {
  trip = data; message = ""; opened.clear(); talk = [];
  hotelTalk = []; hotelChoices = []; hotelSuggest = null; hotelNote = "";
  roadChoices = { outbound: [], inbound: [] }; roadNote = "";
  selectedId = trip.options[0].id;
  history.replaceState(null, "", "#" + trip.trip_id);
  home.hidden = true; tripEl.hidden = false; scrollTo(0, 0);
  render(); loadLinks("auto"); loadTwin(); loadCrashPrice(); loadHotels(); loadLegs();
}
function goHome() { history.replaceState(null, "", "/"); tripEl.hidden = true; home.hidden = false; if (trip?.brief?.query) queryInput.value = trip.brief.query; queryInput.focus(); }

async function loadLinks(source) {
  const id = selectedId, tripId = trip.trip_id;
  post("/api/note", { trip_id: tripId, option_id: id, using_twin: !!trip.usingTwin }).then((r) => {
    const o = trip.trip_id === tripId && trip.options.find((x) => x.id === id);
    if (o && r.note && !o.delay_hours) { o.agent_note = r.note; if (selectedId === id) renderAgent(); }
  }).catch(() => {});
  try {
    const r = await post("/api/select", { trip_id: tripId, option_id: id, source, using_twin: !!trip.usingTwin });
    const o = trip.trip_id === tripId && trip.options.find((x) => x.id === id);
    if (o && r.option) { o.links = r.option.checkout; if (selectedId === id) { renderBody(); renderRoadTalk(); } }
  } catch { message = "Ссылки на Туту не загрузились. Обновите страницу."; renderHint(); }
}

/* ---------- лента ---------- */
function timing(o) {
  const dep = mins(o.outbound.departure_at), arr0 = mins(o.original_arrival_at || o.outbound.arrival_at), arr = mins(o.outbound.arrival_at);
  const back = mins(o.inbound.departure_at), home = mins(o.inbound.arrival_at);
  return { dep, arr0, arr, back, home, max: Math.max(0, Math.min(MAX_DELAY, back - arr0 - HOUR)) };
}
// Цвет неба по часу суток: ночь, рассвет, день, закат.
const SKYLINES = { "Казань": ["/kazan.svg", "Рисунок: казанский кремль, башня Сююмбике и мечеть Кул-Шариф"] };
const SKY = [[0, "#101b52"], [4, "#101b52"], [7, "#4b3480"], [9, "#7a4a9c"], [12.5, "#2a66cf"], [14, "#2a66cf"], [17, "#7a4a9c"], [19, "#4b3480"], [22, "#101b52"], [24, "#101b52"]];
function setAxis() {
  const all = trip.options.map(timing);
  const start = Math.min(...all.map((t) => t.dep)), end = Math.max(...all.map((t) => t.home));
  const pad = (end - start) * 0.05;
  const noon = Math.floor(start / DAY) * DAY + 12 * HOUR;
  axis = { from: Math.min(start - pad, noon), to: end + pad };
}
const x = (t) => ((t - axis.from) / (axis.to - axis.from)) * 100;
function sky() {
  const stops = [];
  for (let d = Math.floor(axis.from / DAY) * DAY; d < axis.to; d += DAY) SKY.forEach(([h, c]) => stops.push(`${c} ${x(d + h * HOUR).toFixed(2)}%`));
  return `linear-gradient(90deg, ${stops.join(",")})`;
}

function render() {
  setAxis();
  const b = trip.brief, view = SKYLINES[b.destination];
  tripEl.innerHTML = `
    <div class="sky-wrap">
      <header class="bar"><a class="brand" href="/">Стыковка</a><button type="button" class="link" id="edit">Изменить запрос</button></header>
      <div class="trip-title ${view ? "with-view" : ""}">
        <div><h1>${esc(b.destination)}, ${esc(range(b.date_from, b.date_to))}</h1><p id="lead"></p><p id="hours" class="hours"></p></div>
        <div class="packs" role="group" aria-label="Варианты поездки">${trip.options.map((o) => `<button type="button" data-id="${esc(o.id)}">${esc(o.title)}<b></b></button>`).join("")}</div>
        ${view ? `<img class="view" src="${view[0]}" alt="${view[1]}">` : ""}
      </div>
      <div class="ribbon-scroll" id="scroll"><div class="ribbon" id="ribbon" style="background:${sky()}">
        ${dayMarks()}
        <div class="zone hold" id="hold"></div><div class="zone risk" id="risk"></div>
        <div class="leg-label" id="l-out"></div><button type="button" class="block out" id="out" data-ask="outbound" aria-label="Почему эта дорога туда?"></button><div class="late" id="late"></div>
        <button type="button" class="ghost" id="ghost" data-ask="night"></button><button type="button" class="block stay" id="stay" data-ask="hotel"></button>
        <div class="leg-label right" id="l-in"></div><button type="button" class="block in" id="in" data-ask="inbound" aria-label="Почему эта дорога обратно?"></button>
        <button type="button" class="joint" id="joint" role="slider" aria-label="Опоздание с приездом" aria-valuemin="0"><i></i></button>
      </div></div>
      <div class="hint" id="hint" aria-live="polite"></div>
      <section class="crash" id="crash" aria-live="polite"></section>
      <section class="agent" aria-label="Пояснения к поездке">
        <div id="talk" aria-live="polite"></div>
        <section class="ask-more">
          <h2>Спросить про эту поездку</h2>
          <form id="ask" class="ask-row"><textarea id="ask-q" rows="1" maxlength="400" aria-label="Вопрос о поездке" placeholder="Почему этот отель, что если опоздаю, можно дешевле"></textarea><button type="submit" class="go">Спросить</button></form>
          <div class="examples" id="ask-ideas"></div>
        </section>
      </section>
    </div>
    <div class="trip-body" id="body"></div>
    <section class="road-talk" id="road-talk" aria-label="Выбрать дорогу"></section>
    <section class="hotel-talk" id="hotel-talk" aria-label="Обсудить отель"></section>`;
  $("edit").onclick = goHome;
  tripEl.querySelectorAll(".packs button").forEach((btn) => { btn.onclick = () => {
    if (busy || btn.dataset.id === selectedId) return;
    selectedId = btn.dataset.id; message = "";
    hotelTalk = []; hotelChoices = []; hotelSuggest = null; hotelNote = "";
    roadChoices = { outbound: [], inbound: [] }; roadNote = "";
    paint(); loadLinks("user"); loadCrashPrice(); loadHotels(); loadLegs();
  }; });
  bindJoint(); bindAgent();
  paint();
  const box = $("scroll");
  box.scrollLeft = (x(timing(option()).arr) / 100) * box.scrollWidth - box.clientWidth / 2;
  requestAnimationFrame(() => $("ribbon").classList.add("live"));
}
function dayMarks() {
  let html = "", labels = "";
  for (let d = Math.floor(axis.from / DAY) * DAY; d < axis.to; d += DAY) {
    if (d > axis.from) html += `<div class="midnight" style="left:${x(d)}%"></div>`;
    const w = (trip.weather?.days || []).find((i) => mins(i.date) === d);
    const temp = w && w.tmax != null ? `, ${trip.weather.mode === "climate" ? "год назад " : ""}${Math.round(w.tmax)}°` : "";
    if (axis.to - d > 5 * HOUR) labels += `<span style="left:${Math.max(0, x(d))}%">${dayName(d)}${temp.replace("-", "−")}</span>`;
  }
  return html + `<div class="days">${labels}</div>`;
}
function paint() { paintRibbon(); renderHint(); renderCrash(); renderBody(); renderAgent(); renderRoadTalk(); renderHotelTalk(); }

function put(id, a, b) { const el = $(id); el.style.left = x(a) + "%"; el.style.width = Math.max(0, x(b) - x(a)) + "%"; }
// preview: сколько минут опоздания показываем прямо сейчас, пока палец на ручке
function paintRibbon(preview = null) {
  const o = option(), t = timing(o);
  const late = preview ?? t.arr - t.arr0, arr = t.arr0 + late;
  const settled = preview === null || arr === t.arr;
  put("out", t.dep, t.arr0); put("late", t.arr0, arr); put("in", t.back, t.home);
  const leave = Math.min(t.back, mins(o.check_out) + 12 * HOUR);
  put("stay", arr, Math.max(leave, arr + HOUR));
  $("stay").innerHTML = o.nights === 0
    ? "<b>Ночевать не нужно</b><span>обратный путь в тот же день</span>"
    : o.hotel
    ? `<b>${esc(o.hotel.name)}</b><span>${settled ? `${nights(o.nights)}, ${money(o.hotel.price)}` : "Отпустите, и я пересчитаю"}</span>` : "<b>Отель не нашёлся</b>";
  const extra = o.extra_night || {};
  const nightOnRoad = settled && o.nights > 0 && dayName(t.dep) !== dayName(arr);
  const honestMoney = nightOnRoad && extra.available && extra.same_room && extra.delta > 0;
  const ghostFrom = Math.max(axis.from, mins(trip.brief.date_from) + 14 * HOUR);
  put("ghost", ghostFrom, arr);
  $("ghost").style.visibility = nightOnRoad ? "visible" : "hidden";
  $("ghost").innerHTML = honestMoney
    ? `<b>Не платите ${money(extra.delta)}</b><span>тот же номер, эта ночь в дороге</span>`
    : nightOnRoad ? "<b>Эту ночь не берём</b><span>отель с дня приезда</span>" : "";
  const num = (l) => l.train_number || l.flight_number || "";
  const lo = $("l-out"); lo.style.left = x(t.dep) + "%";
  lo.innerHTML = `<b>${clock(t.dep)} – ${clock(arr)}</b>${esc(vehicle(o.outbound.transport))} ${esc(num(o.outbound))}`;
  const li = $("l-in"); li.style.right = 100 - x(t.home) + "%";
  li.innerHTML = `<b>${clock(t.back)} – ${clock(t.home)}</b>${esc(vehicle(o.inbound.transport))} ${esc(num(o.inbound))}`;
  paintZones(t);
  const j = $("joint"); j.style.left = x(arr) + "%"; j.disabled = !t.max;
  j.querySelector("i").textContent = late ? `+${hoursText(late)}` : "Приезд";
  $("ghost").setAttribute("aria-label", ABOUT.night);
  j.setAttribute("aria-valuemax", t.max); j.setAttribute("aria-valuenow", late);
  j.setAttribute("aria-valuetext", late ? `Позже на ${hoursText(late)}, приезд в ${clock(arr)}` : `По расписанию, приезд в ${clock(arr)}`);
  const sameDay = o.check_in === new Date(Math.floor(arr / DAY) * DAY * 60000).toISOString().slice(0, 10);
  $("lead").textContent = o.nights === 0
    ? `Приезд ${dayName(arr)} в ${clock(arr)}, ночевать не нужно. Обратно ${dayName(t.back)} в ${clock(t.back)}.`
    : `Приезд ${dayName(arr)} в ${clock(arr)}, отель ${settled ? (sameDay ? "с этого же дня" : `с ${dayName(mins(o.check_in))}`) : "подстроится"}. Обратно ${dayName(t.back)} в ${clock(t.back)}.`;
  const arrHour = Math.floor((arr % DAY) / HOUR), backHour = Math.floor((t.back % DAY) / HOUR);
  const hourBits = o.nights === 0 ? ["Отель на эту стыковку не нужен."] : [`Даты отеля: ${range(o.check_in, o.check_out)}.`];
  if (!settled) hourBits.push("Часы заезда пересчитаются после сдвига.");
  else if (arrHour < 6) hourBits.push(`Часы: приезд в ${clock(arr)}, до 06:00 можно взять предыдущую ночь, чтобы сразу лечь спать.`);
  else if (arrHour < 14) hourBits.push(`Часы: приезд в ${clock(arr)}, до 14:00 номер может быть ещё не готов.`);
  else if (arrHour >= 22) hourBits.push(`Часы: приезд в ${clock(arr)}, отелю нужен поздний заезд.`);
  else hourBits.push(`Часы: приезд в ${clock(arr)}, после 14:00 номер уже должен быть готов.`);
  if (settled && backHour < 12) hourBits.push(`Обратный путь в ${clock(t.back)}: выезд из отеля ранний.`);
  $("hours").textContent = hourBits.join(" ");
  tripEl.querySelectorAll(".packs button").forEach((btn) => {
    const item = trip.options.find((i) => i.id === btn.dataset.id);
    btn.setAttribute("aria-pressed", String(item.id === o.id));
    const hold = item.crash && item.crash.hold_hours != null ? `<span>выдержит ${hoursText(Math.round(item.crash.hold_hours * 60)) || "0 ч"}</span>` : "";
    btn.querySelector("b").innerHTML = `${money(item.total)}${hold}`;
  });
}
function paintZones(t) {
  const crash = option().crash || {};
  const holdEnd = t.arr0 + Math.round((crash.hold_hours || 0) * 60);
  const riskEnd = Math.min(t.back, t.arr0 + Math.round(((crash.dates_break_hours ?? crash.miss_return_hours ?? crash.hold_hours) || 0) * 60) + 3 * HOUR);
  const hold = $("hold"), risk = $("risk");
  if (!hold || !risk) return;
  hold.style.left = x(t.arr0) + "%";
  hold.style.width = Math.max(0, x(holdEnd) - x(t.arr0)) + "%";
  risk.style.left = x(holdEnd) + "%";
  risk.style.width = Math.max(0, x(Math.max(holdEnd, riskEnd)) - x(holdEnd)) + "%";
  hold.hidden = !(crash.hold_hours > 0);
  risk.hidden = !(crash.dates_break_hours || crash.miss_return_hours);
}
function renderHint() {
  const o = option(), t = timing(o), late = t.arr > t.arr0;
  $("hint").innerHTML = `<span>${esc(human(message)) || (late ? `Приезд позже на ${hoursText(t.arr - t.arr0)}.` : t.max ? `${o.outbound.transport === "avia" ? "Рейс задержали?" : "Опаздываете?"} Потяните «Приезд» вправо, и поездка перестроится.` : "")}</span>
    ${busy ? "" : late ? '<button type="button" class="link" id="reset">Вернуть расписание</button>' : ""}
    ${busy ? "" : '<button type="button" class="link" id="replace">Рейс отменили, найти замену</button>'}
    ${busy || !trip.twin?.options?.length ? "" : trip.usingTwin ? '<button type="button" class="link" id="mainplan">Вернуть основной план</button>' : '<button type="button" class="link" id="twin">Переключиться на план Б</button>'}`;
  if ($("reset")) $("reset").onclick = () => rebuild("delay", 0);
  if ($("replace")) $("replace").onclick = () => rebuild("cancel");
  if ($("twin")) $("twin").onclick = switchTwin;
  if ($("mainplan")) $("mainplan").onclick = switchMain;
}
function renderCrash() {
  const box = $("crash");
  if (!box) return;
  const o = option(), crash = o.crash || {};
  const price = crash.broken_price || {};
  const compare = (trip.options || []).map((item) => {
    const hold = item.crash && item.crash.hold_hours != null ? hoursText(Math.round(item.crash.hold_hours * 60)) : "нет данных";
    return `<li><b>${esc(item.title)}</b><span>${money(item.total)} · выдержит ${esc(hold)}</span></li>`;
  }).join("");
  box.innerHTML = `
    <h2>Краш-тест поездки</h2>
    <p class="crash-lead">${esc(human(crash.text || "Прочность этой сборки сейчас не посчиталась."))}</p>
    ${price.text ? `<p class="fine">${esc(human(price.text))}</p>` : crash.no_stay ? "" : crash.dates_break_hours != null ? "<p class=\"fine\">Цену на новые даты сейчас уточняю живым поиском Туту.</p>" : ""}
    <ul class="crash-compare">${compare}</ul>
    <p class="fine">Зелёная зона — даты отеля ещё держатся. Красная — дальше меняются даты или можно не успеть обратно.</p>
    <label class="limit">Если после сбоя отель дорожает больше чем на
      <input id="limit" type="number" min="0" step="500" value="${trustLimit}"> ₽, сначала спрошу. Сама Стыковка ничего не покупает.</label>
    ${trip.twin?.text ? `<p class="fine">${esc(human(trip.twin.text))}</p>` : trip.twinLoading ? "<p class=\"fine\">Собираю запасной план из живого поиска Туту.</p>" : ""}`;
  if ($("limit")) $("limit").onchange = () => {
    trustLimit = Math.max(0, Number($("limit").value) || 0);
    try { localStorage.setItem("stykovka_limit", String(trustLimit)); } catch { /* лимит останется в этой вкладке */ }
  };
}
async function loadCrashPrice() {
  const o = option(), tripId = trip?.trip_id;
  if (!o?.crash || o.crash.no_stay || o.crash.dates_break_hours == null || o.crash.broken_price) return;
  try {
    const price = await post("/api/crash-price", { trip_id: tripId, option_id: o.id, using_twin: !!trip.usingTwin });
    if (trip?.trip_id === tripId && option().id === o.id) {
      option().crash.broken_price = price.text ? price : { available: false, text: "Живой поиск Туту сейчас не ответил, цену на новые даты не называю." };
      renderCrash();
    }
  } catch {
    if (trip?.trip_id === tripId && option().id === o.id) {
      option().crash.broken_price = { available: false, text: "Живой поиск Туту сейчас не ответил, цену на новые даты не называю." };
      renderCrash();
    }
  }
}
async function loadTwin() {
  if (!trip?.trip_id || trip.twin || trip.twinLoading) return;
  trip.twinLoading = true; renderCrash();
  try {
    const twin = await post("/api/twin", { trip_id: trip.trip_id });
    if (trip) { trip.twin = twin; trip.twinLoading = false; renderHint(); renderCrash(); }
  } catch {
    if (trip) { trip.twinLoading = false; trip.twin = { options: [], text: "Запасной план сейчас не собрался." }; renderCrash(); }
  }
}
function switchTwin() {
  if (!trip?.twin?.options?.length) return;
  trip.mainOptions = trip.options; trip.mainSelected = selectedId;
  trip.options = trip.twin.options; trip.usingTwin = true;
  selectedId = trip.options[0].id; message = trip.twin.text || ""; opened.clear();
  hotelTalk = []; hotelChoices = []; hotelSuggest = null; hotelNote = "";
  render(); loadLinks("auto"); loadCrashPrice(); loadHotels();
}
function switchMain() {
  if (!trip?.mainOptions) return;
  trip.options = trip.mainOptions; selectedId = trip.mainSelected || trip.options[0].id;
  trip.usingTwin = false; message = ""; opened.clear();
  hotelTalk = []; hotelChoices = []; hotelSuggest = null; hotelNote = "";
  render(); loadLinks("auto"); loadCrashPrice(); loadHotels();
}

function bindJoint() {
  const j = $("joint"); let from = null, value = 0, timer;
  const now = () => { const t = timing(option()); return t.arr - t.arr0; };
  const clamp = (v) => Math.max(0, Math.min(timing(option()).max, Math.round(v / 30) * 30));
  const commit = (v) => { if (v !== now()) rebuild("delay", v / 60); else paintRibbon(); };
  j.addEventListener("pointerdown", (e) => { if (busy || j.disabled) return; from = { px: e.clientX, v: now() }; value = from.v; j.setPointerCapture(e.pointerId); j.classList.add("drag"); $("ribbon").classList.remove("live"); });
  j.addEventListener("pointermove", (e) => { if (!from) return; value = clamp(from.v + ((e.clientX - from.px) / $("ribbon").clientWidth) * (axis.to - axis.from)); paintRibbon(value); });
  const end = (ok) => () => { if (!from) return; from = null; j.classList.remove("drag"); $("ribbon").classList.add("live"); ok ? commit(value) : paintRibbon(); };
  j.addEventListener("pointerup", end(true)); j.addEventListener("pointercancel", end(false));
  j.addEventListener("keydown", (e) => {
    const step = { ArrowRight: 30, ArrowUp: 30, ArrowLeft: -30, ArrowDown: -30, PageUp: 120, PageDown: -120, Home: -9999, End: 9999 }[e.key];
    if (!step || busy) return; e.preventDefault();
    value = clamp((timer ? value : now()) + step); paintRibbon(value);
    clearTimeout(timer); timer = setTimeout(() => { timer = null; commit(value); }, 700);
  });
}

async function rebuild(kind, hours = 0) {
  if (busy) return;
  busy = true; const id = selectedId;
  if (kind === "delay") paintRibbon(hours * 60);
  message = kind === "cancel" ? "Ищу замену в живом поиске Туту, исходный рейс исключён." : "Пересчитываю отель и бюджет."; renderHint();
  try {
    const before = option().hotel?.price || 0;
    const data = await post("/api/rescue", { trip_id: trip.trip_id, option_id: id, kind, hours, using_twin: !!trip.usingTwin });
    if (data.error) throw new Error(data.error);
    const links = Object.fromEntries(trip.options.map((o) => [o.id, o.links]));
    const twin = trip.twin, twinLoading = trip.twinLoading, usingTwin = trip.usingTwin, mainOptions = trip.mainOptions, mainSelected = trip.mainSelected;
    trip = { ...trip, ...data, rescue: data.rescue, twin, twinLoading, usingTwin, mainOptions, mainSelected };
    if (usingTwin) trip.twin = { ...(twin || {}), options: data.options, weather: data.weather || twin?.weather, rescue: data.rescue };
    message = data.rescue?.text || "";
    const after = (trip.options.find((item) => item.id === id) || {}).hotel?.price || 0;
    if (kind === "delay" && after - before > trustLimit) {
      message += ` Отель стал дороже на ${money(after - before)}, это выше вашего лимита ${money(trustLimit)}. Можно вернуть расписание.`;
    }
    if (kind === "delay") {
      trip.options.forEach((o) => { if (links[o.id]) o.links = { ...links[o.id], hotel: o.hotel?.checkout_url }; });
      opened.delete(`${id}:hotel`);
      busy = false; paint(); loadCrashPrice(); loadHotels();
    } else {
      busy = false; opened.clear();
      if (!trip.options.some((o) => o.id === id)) selectedId = trip.options[0].id;
      render(); loadLinks("auto");
    }
  } catch { busy = false; message = "Не получилось пересчитать, поездка осталась прежней. Попробуйте ещё раз."; paint(); }
}

/* ---------- агент ---------- */
const ABOUT = { outbound: "Почему едем туда именно так?", inbound: "Почему обратно именно так?", hotel: "Почему этот отель?", night: "Почему я не плачу за эту ночь?" };
const PART = { outbound: "out", inbound: "in", hotel: "stay", night: "ghost", delay: "joint" };
function light(topic) {
  tripEl.querySelectorAll(".lit").forEach((el) => el.classList.remove("lit"));
  if (PART[topic]) $(PART[topic]).classList.add("lit");
}
function bindAgent() {
  tripEl.querySelectorAll("[data-ask]").forEach((el) => { el.onclick = () => askAgent(ABOUT[el.dataset.ask], el.dataset.ask); });
  const q = $("ask-q");
  $("ask").onsubmit = (e) => { e.preventDefault(); const text = q.value.trim(); if (!text) { q.focus(); return; } if (askAgent(text)) q.value = ""; };
  q.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("ask").requestSubmit(); } };
}
function askAgent(question, topic = null) {
  if (thinking || busy) return false;
  thinking = true;
  const tripId = trip.trip_id, history = talk.filter((t) => t.a).slice(-3).map(({ q, a }) => ({ q, a })), turn = { q: question, a: "" };
  talk.push(turn); if (topic) light(topic); renderAgent();
  post("/api/ask", { trip_id: tripId, option_id: selectedId, question, topic, history, using_twin: !!trip.usingTwin }).then(async (r) => {
    if (trip.trip_id !== tripId) return;
    if (r.error) throw new Error(r.error);
    Object.assign(turn, { a: r.answer, by: r.by }); light(r.topic);
    const act = r.action;
    if (act?.type === "delay") { await rebuild("delay", act.hours); turn.a += " " + human(message || "Приезд снова по расписанию."); }
    else if (act?.type === "option") { if (act.id !== selectedId) { selectedId = act.id; message = ""; paint(); loadLinks("user"); } }
    else if (act) turn.offer = act; // новый живой поиск запускаем только по кнопке
  }).catch(() => { turn.a = "Ответ не пришёл. Спросите ещё раз."; })
    .finally(() => { thinking = false; if (trip.trip_id === tripId) renderAgent(); });
  return true;
}
function renderAgent() {
  const o = option(), last = talk[talk.length - 1];
  const intro = o.agent_note || `Это вариант «${o.title}». Нажмите на дорогу, ночь или отель на ленте — так видно, почему поездка стыкуется именно так.`;
  $("talk").innerHTML = (talk.length ? talk.slice(-2) : [{ a: intro, intro: true }]).map((t) => `${t.q ? `<p class="q">${esc(t.q)}</p>` : ""}<p class="a${t.intro ? " intro" : ""}">${t.a ? esc(t.a) : "Смотрю данные поездки."}</p>${t.by === "rules" ? '<p class="by">Ответ собран по правилам, без языковой модели.</p>' : ""}`).join("")
    + (last?.offer ? `<button type="button" class="go" id="offer">${esc(last.offer.type === "replan" ? `Собрать заново: ${last.offer.query}` : "Найти замену")}</button>` : "");
  if ($("offer")) $("offer").onclick = () => {
    const act = last.offer; delete last.offer;
    if (act.type === "replace") rebuild("cancel"); else { goHome(); queryInput.value = act.query; form.requestSubmit(); }
  };
  $("ask").querySelector("button").disabled = thinking;
  $("ask-ideas").innerHTML = ["Почему этот отель?", o.outbound.transport === "avia" ? "Что если рейс задержат на 5 часов?" : "Что если опоздаю на 3 часа?", "Можно дешевле?"].map((t) => `<button type="button">${t}</button>`).join("");
  $("ask-ideas").querySelectorAll("button").forEach((b) => {
    b.disabled = thinking;
    b.onclick = () => askAgent(b.textContent, b.textContent.startsWith("Почему этот отель") ? "hotel" : null);
  });
}

/* ---------- под лентой ---------- */
function renderBody() {
  const o = option(), h = o.hotel || {}, b = trip.brief, w = trip.weather || {};
  const main = (o.checks || []).filter((c) => c.level !== "ok"), rest = (o.checks || []).filter((c) => c.level === "ok");
  const li = (c) => `<li class="${esc(c.level)}">${esc(human(c.text))}</li>`;
  const leg = (l) => [vehicle(l.transport), l.train_number || l.flight_number, (l.carriers || []).join(", "), l.service_class, `${place(l.from)} – ${place(l.to)}`, l.duration_min && hoursText(l.duration_min)].filter(Boolean).join(", ");
  const steps = [
    ["outbound", "Билет туда", `${dayName(mins(o.outbound.departure_at))}, ${clock(mins(o.outbound.departure_at))}`, o.outbound.price_party, o.outbound.transport],
    ...(o.nights === 0 ? [] : [["hotel", "Отель", `${range(o.check_in, o.check_out)}, ${nights(o.nights)}`, h.price, ""]]),
    ["inbound", "Билет обратно", `${dayName(mins(o.inbound.departure_at))}, ${clock(mins(o.inbound.departure_at))}`, o.inbound.price_party, o.inbound.transport],
  ];
  const next = (!opened.has(`${o.id}:hotel`) && o.nights !== 0 ? "hotel" : steps.find(([k]) => !opened.has(`${o.id}:${k}`))?.[0]);
  $("body").innerHTML = `
    <section>
      <h2>Что проверить перед покупкой</h2>
      <ul class="notes">${main.map(li).join("") || "<li>Стыковка сходится, спорных мест нет.</li>"}</ul>
      <h2>Билеты, отель и остальные проверки</h2>
        ${String(h.photo || "").startsWith("http") ? `<img class="hotel-photo" src="${esc(h.photo)}" alt="Фото отеля ${esc(h.name)}">` : ""}
        <dl class="facts"><dt>Туда</dt><dd>${esc(leg(o.outbound))}</dd>
          <dt>Отель</dt><dd>${o.nights === 0 ? "не нужен: обратный путь в тот же день" : esc([h.name, h.room_name, h.address, h.rating && `оценка ${h.rating}`].filter(Boolean).join(", ") || "не нашёлся")}</dd>
          <dt>Обратно</dt><dd>${esc(leg(o.inbound))}</dd></dl>
        <ul class="notes">${rest.map(li).join("")}</ul>
    </section>
    <aside class="buy">
      <div class="sum">${money(o.total)}</div>
      <p class="soft">Дорога и отель ${b.adults === 1 ? "на одного" : `на всех, взрослых: ${b.adults}`}</p>
      ${o.budget_left == null ? "" : `<p class="left ${o.budget_left < 0 ? "over" : ""}">${o.budget_left < 0 ? `Выше бюджета на ${money(-o.budget_left)}` : `Из бюджета останется ${money(o.budget_left)}`}</p>`}
      <ol class="steps">${steps.map(([k, name, when, price, transport]) => {
        const href = o.links?.[k], done = opened.has(`${o.id}:${k}`);
        const hint = done ? "Открыто на Туту" : href ? `Открыть на Туту · ${when}` : o.links ? "Ссылка не пришла" : "Готовлю ссылку на Туту";
        const inner = `<span><b>${name}</b><small>${esc(hint)}</small></span><span class="price">${money(price)}</span>`;
        return String(href || "").startsWith("http") ? `<li><a class="${done ? "done" : k === next ? "next" : ""}" data-k="${k}" href="${esc(href)}" target="_blank" rel="noreferrer">${inner}</a></li>` : `<li><div class="wait">${inner}</div></li>`;
      }).join("")}</ol>
      <p class="fine">Покупка на Туту, по одной ссылке. Здесь ничего не оплачивается. Авиассылка сразу открывает оформление, цену удобнее сверять по отелю.</p>
      <p class="fine weather">${esc(w.note || "")} Еда и трансфер не входят, на еду около ${money(o.food_buffer)}.</p>
    </aside>`;
  $("body").querySelectorAll("[data-k]").forEach((a) => a.addEventListener("click", () => {
    opened.add(`${o.id}:${a.dataset.k}`);
    post("/api/checkout", { trip_id: trip.trip_id, option_id: o.id, target: a.dataset.k }).catch(() => {});
    setTimeout(() => { renderBody(); renderRoadTalk(); }, 0);
  }));
}

function roadLine(item) {
  const dep = mins(item.departure_at), arr = mins(item.arrival_at);
  return [`${dayName(dep)}, ${clock(dep)} → ${dayName(arr)}, ${clock(arr)}`, item.duration_min && hoursText(item.duration_min), item.service_class].filter(Boolean).join(" · ");
}
function renderRoadTalk() {
  const box = $("road-talk");
  if (!box || !trip) return;
  const o = option();
  const ticket = (side, title, leg) => {
    const href = o.links?.[side], done = opened.has(`${o.id}:${side}`);
    const when = `${dayName(mins(leg.departure_at))}, ${clock(mins(leg.departure_at))}`;
    const hint = done ? "Открыто на Туту" : href ? "Открыть на Туту" : o.links ? "Ссылка не пришла" : "Готовлю ссылку на Туту";
    const inner = `<span><b>${title}</b><small>${esc(legTitle(leg))} · ${esc(when)} · ${esc(hint)}</small></span><span class="price">${money(leg.price_party)}</span>`;
    return String(href || "").startsWith("http")
      ? `<a data-k="${side}" href="${esc(href)}" target="_blank" rel="noreferrer">${inner}</a>`
      : `<div class="wait">${inner}</div>`;
  };
  const list = (side, title) => `
    <h3>${title}</h3>
    <div class="hotel-list">${(roadChoices[side] || []).map((item) => `<article class="hotel-card${item.current ? " current" : ""}"><div><b>${esc(item.title)}</b><small>${esc(roadLine(item))}</small></div><div class="hotel-card-side"><span>${money(item.price)}</span>${item.current ? "<small>сейчас в поездке</small>" : `<button type="button" data-side="${side}" data-leg="${esc(item.id)}">Поставить</button>`}</div></article>`).join("") || `<p class="fine">${roadNote.startsWith("Загружаю") || roadBusy ? "Загружаю живой список." : "В живой выдаче вариантов нет."}</p>`}</div>`;
  box.innerHTML = `
    <h2>Выбрать дорогу</h2>
    <p class="fine">Сейчас туда ${esc(legTitle(o.outbound))}, обратно ${esc(legTitle(o.inbound))}. Список ниже из живого поиска Туту. Можно поставить другой поезд или самолёт: даты отеля пересчитаются от нового приезда, бронь не создаётся.</p>
    <div class="road-now">${ticket("outbound", "Билет туда", o.outbound)}${ticket("inbound", "Билет обратно", o.inbound)}</div>
    <p class="soft" id="road-status">${esc(roadNote || "Загружаю живой список поездов и самолётов.")}</p>
    ${list("outbound", "Туда")}
    ${list("inbound", "Обратно")}`;
  box.querySelectorAll("[data-k]").forEach((a) => a.addEventListener("click", () => {
    opened.add(`${o.id}:${a.dataset.k}`);
    post("/api/checkout", { trip_id: trip.trip_id, option_id: o.id, target: a.dataset.k }).catch(() => {});
    setTimeout(() => { renderBody(); renderRoadTalk(); }, 0);
  }));
  box.querySelectorAll("[data-leg]").forEach((b) => { b.disabled = roadBusy || busy; b.onclick = () => chooseLeg(b.dataset.side, b.dataset.leg); });
}
function legTitle(leg) {
  return [vehicle(leg.transport), leg.train_number || leg.flight_number, (leg.carriers || []).join(", ")].filter(Boolean).join(" ");
}
async function loadLegs() {
  if (!trip) return;
  const id = selectedId, tripId = trip.trip_id;
  roadNote = "Загружаю живой список поездов и самолётов.";
  renderRoadTalk();
  try {
    const data = await post("/api/legs", { trip_id: tripId, option_id: id, using_twin: !!trip.usingTwin });
    if (trip.trip_id !== tripId || selectedId !== id) return;
    roadChoices = { outbound: data.outbound || [], inbound: data.inbound || [] };
    const listed = data.text || "";
    const choice = trip.leg_choice;
    roadNote = choice?.text && choice.option_id === id ? `${choice.text} ${listed}` : listed;
  } catch { roadNote = "Список дороги не загрузился. Можно обновить страницу."; }
  if (selectedId === id) renderRoadTalk();
}
async function chooseLeg(side, legId) {
  if (!side || !legId || roadBusy || busy || !trip) return;
  roadBusy = true; roadNote = "Ставлю выбранный рейс и пересчитываю отель.";
  renderRoadTalk();
  const tripId = trip.trip_id, id = selectedId;
  try {
    const data = await post("/api/leg-choose", { trip_id: tripId, option_id: id, side, leg_id: legId, using_twin: !!trip.usingTwin });
    if (data.error) throw new Error(data.error);
    const twin = trip.twin, twinLoading = trip.twinLoading, usingTwin = trip.usingTwin, mainOptions = trip.mainOptions, mainSelected = trip.mainSelected;
    trip = { ...trip, ...data, twin, twinLoading, usingTwin, mainOptions, mainSelected };
    if (usingTwin) trip.twin = { ...(twin || {}), options: data.options, weather: data.weather || twin?.weather };
    roadNote = data.leg_choice?.text || "Дорога обновлена.";
    opened.delete(`${id}:outbound`); opened.delete(`${id}:inbound`); opened.delete(`${id}:hotel`);
    hotelTalk = []; hotelChoices = []; hotelSuggest = null; hotelNote = "";
    roadBusy = false;
    render(); loadLinks("auto"); loadCrashPrice(); loadHotels(); loadLegs();
  } catch (err) {
    roadBusy = false;
    roadNote = err.message || "Рейс не сменился. Попробуйте ещё раз.";
    renderRoadTalk();
  }
}

function hotelLine(h) {
  return [h.rating && `оценка ${h.rating}`, h.breakfast ? "завтрак" : "", h.free_cancellation ? "бесплатная отмена" : "", h.address].filter(Boolean).join(" · ");
}
function renderHotelTalk() {
  const box = $("hotel-talk");
  if (!box || !trip) return;
  const o = option(), h = o.hotel || {};
  const last = hotelTalk[hotelTalk.length - 1];
  if (o.nights === 0) {
    box.innerHTML = `<h2>Обсудить отель</h2><p class="fine">Сейчас ночевать не нужно: обратный путь в тот же день. Список отелей появится, если даты снова потребуют ночь.</p>`;
    return;
  }
  box.innerHTML = `
    <h2>Обсудить отель</h2>
    <p class="fine">Сейчас ${h.name ? `«${esc(h.name)}», ${nights(o.nights)}, ${money(h.price)}` : "отель не нашёлся"}. Список ниже из живого поиска Туту на ${esc(range(o.check_in, o.check_out))}. Модель только сравнивает эти варианты, бронь не создаётся.</p>
    <div id="hotel-chat" aria-live="polite">${hotelTalk.slice(-3).map((t) => `${t.q ? `<p class="q">${esc(t.q)}</p>` : ""}<p class="a">${esc(t.a || "Смотрю живую выдачу отелей.")}</p>${t.by === "rules" ? '<p class="by">Ответ собран по правилам, без языковой модели.</p>' : ""}`).join("")}</div>
    ${hotelSuggest ? `<p class="hotel-suggest">Можно поставить «${esc(hotelSuggest)}».</p><button type="button" class="go" id="hotel-apply">Поставить этот отель</button>` : ""}
    <form id="hotel-ask" class="ask-row"><textarea id="hotel-q" rows="1" maxlength="400" aria-label="Вопрос про отель" placeholder="Дешевле, с завтраком, какая оценка"></textarea><button type="submit" class="go">Спросить про отель</button></form>
    <div class="examples" id="hotel-ideas">${["Есть дешевле?", "Нужен завтрак", "Какая лучше оценка?"].map((t) => `<button type="button">${t}</button>`).join("")}</div>
    <p class="soft" id="hotel-status">${esc(hotelNote || (hotelChoices.length ? `В выдаче ${hotelChoices.length} отелей.` : "Загружаю живой список отелей."))}</p>
    <div class="hotel-list">${hotelChoices.map((item) => `<article class="hotel-card${item.current ? " current" : ""}${item.name === hotelSuggest ? " suggest" : ""}"><div><b>${esc(item.name)}</b><small>${esc(hotelLine(item))}</small></div><div class="hotel-card-side"><span>${money(item.price)}</span>${item.current ? "<small>сейчас в поездке</small>" : `<button type="button" data-hotel="${esc(item.name)}">Поставить</button>`}</div></article>`).join("")}</div>`;
  $("hotel-ask").onsubmit = (e) => { e.preventDefault(); const text = $("hotel-q").value.trim(); if (!text) { $("hotel-q").focus(); return; } if (askHotel(text)) $("hotel-q").value = ""; };
  $("hotel-q").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("hotel-ask").requestSubmit(); } };
  $("hotel-ideas").querySelectorAll("button").forEach((b) => { b.disabled = hotelBusy; b.onclick = () => askHotel(b.textContent); });
  box.querySelectorAll("[data-hotel]").forEach((b) => { b.disabled = hotelBusy || busy; b.onclick = () => chooseHotel(b.dataset.hotel); });
  if ($("hotel-apply")) $("hotel-apply").onclick = () => chooseHotel(hotelSuggest);
  $("hotel-ask").querySelector("button").disabled = hotelBusy;
  if (last) $("hotel-chat").scrollIntoView({ block: "nearest" });
}
async function loadHotels() {
  if (!trip) return;
  if (option().nights === 0) { hotelChoices = []; hotelNote = ""; renderHotelTalk(); return; }
  const id = selectedId, tripId = trip.trip_id;
  hotelNote = "Загружаю живой список отелей.";
  renderHotelTalk();
  try {
    const data = await post("/api/hotels", { trip_id: tripId, option_id: id, using_twin: !!trip.usingTwin });
    if (trip.trip_id !== tripId || selectedId !== id) return;
    hotelChoices = data.hotels || [];
    const listed = data.text || "";
    const choice = trip.hotel_choice;
    hotelNote = choice?.text && choice.option_id === id ? `${choice.text} ${listed}` : listed;
  } catch { hotelNote = "Список отелей не загрузился. Можно спросить ещё раз."; }
  if (selectedId === id) renderHotelTalk();
}
async function askHotel(question) {
  if (hotelBusy || busy || !trip) return false;
  hotelBusy = true;
  const tripId = trip.trip_id, id = selectedId, turn = { q: question, a: "" };
  hotelTalk.push(turn); renderHotelTalk();
  try {
    const data = await post("/api/hotel-ask", { trip_id: tripId, option_id: id, question, history: hotelTalk.filter((t) => t.a).slice(-3), using_twin: !!trip.usingTwin });
    if (data.error) throw new Error(data.error);
    turn.a = data.answer; turn.by = data.by;
    hotelChoices = data.hotels || hotelChoices;
    hotelSuggest = data.suggest || null;
    hotelNote = hotelSuggest ? `Модель предлагает «${hotelSuggest}». Поставить его можно кнопкой.` : "";
  } catch { turn.a = "Ответ про отель не пришёл. Спросите ещё раз."; }
  hotelBusy = false;
  if (trip.trip_id === tripId && selectedId === id) renderHotelTalk();
  return true;
}
async function chooseHotel(name) {
  if (!name || hotelBusy || busy || !trip) return;
  hotelBusy = true; hotelNote = "Ставлю выбранный отель и пересчитываю сумму.";
  renderHotelTalk();
  const tripId = trip.trip_id, id = selectedId;
  try {
    const data = await post("/api/hotel-choose", { trip_id: tripId, option_id: id, hotel_name: name, using_twin: !!trip.usingTwin });
    if (data.error) throw new Error(data.error);
    const twin = trip.twin, twinLoading = trip.twinLoading, usingTwin = trip.usingTwin, mainOptions = trip.mainOptions, mainSelected = trip.mainSelected;
    trip = { ...trip, ...data, twin, twinLoading, usingTwin, mainOptions, mainSelected };
    if (usingTwin) trip.twin = { ...(twin || {}), options: data.options, weather: data.weather || twin?.weather };
    hotelSuggest = null;
    hotelNote = data.hotel_choice?.text || "Отель обновлён.";
    opened.delete(`${id}:hotel`);
    hotelBusy = false;
    paint(); loadLinks("auto"); loadCrashPrice(); loadHotels();
  } catch (err) {
    hotelBusy = false;
    hotelNote = err.message || "Отель не сменился. Попробуйте ещё раз.";
    renderHotelTalk();
  }
}

(async function restore() {
  const id = location.hash.slice(1);
  if (!id) return;
  try { const res = await fetch("/api/trip/" + encodeURIComponent(id)); const data = await res.json(); if (res.ok && data.options?.length) openTrip(data); } catch { /* остаёмся на главной */ }
})();
