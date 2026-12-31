const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const pct = (v) => (v == null ? "нет данных" : Math.round(v * 100) + "%");
const money = (n) => new Intl.NumberFormat("ru-RU").format(Math.round(n || 0)) + " ₽";
const STEPS = { session_started: "Открыли Стыковку", query_submitted: "Отправили запрос", trip_assembled: "Получили поездку", checkout_clicked: "Открыли хотя бы одну ссылку на Туту", all_links_opened: "Открыли все три: туда, отель, обратно" };
const EVENTS = { ...STEPS, brief_parsed: "Фраза разобрана", option_selected: "Сменили вариант", rescue_requested: "Перестроили поездку", dashboard_opened: "Открыли дашборд", agent_asked: "Спросили про поездку", twin_built: "Собрали план Б" };

async function load() {
  const d = await (await fetch("/api/dashboard")).json(), m = d.metrics;
  $("intro").textContent = m.queries
    ? `Событий: ${d.events_total}, запросов: ${m.queries}. Это тестовые прогоны, не покупки. Открытая ссылка на Туту не означает оплату.`
    : `Пока нет собранных поездок. Событий: ${d.events_total}. После сна сервиса на Render тестовые прогоны обнуляются: соберите поездку ещё раз.`;
  $("star").innerHTML = `<b class="${m.north_star == null ? "quiet" : ""}">${m.north_star == null ? "нет данных" : pct(m.north_star)}</b><p>главная метрика: запросов, после которых в одном варианте открыты все три ссылки. Сейчас ${m.full_trips} из ${m.queries}.</p>`;
  $("saved").innerHTML = `<b class="${m.saved_rubles == null ? "quiet" : ""}">${m.saved_rubles == null ? "нет данных" : money(m.saved_rubles)}</b><p>столько можно не платить отелю за ночь в дороге. Сумма только там, где в двух выдачах Туту нашёлся один и тот же номер: ${m.saved_trips} из ${m.assembled_trips} поездок. Если номер другой, цифру не называем. Покупок в сумме нет.</p>`;
  const top = Math.max(1, ...d.funnel.map((s) => s.count));
  $("funnel").innerHTML = d.funnel.map((s) => `<div><p><span>${esc(STEPS[s.step])}</span><b>${s.count}</b></p><i style="width:${(s.count / top) * 100}%"></i></div>`).join("") + "<p>Считаем уникальные браузеры.</p>";
  $("guard").innerHTML = [
    ["Запросы, по которым собралась поездка", pct(m.assemble_rate)],
    ["Время сборки, медиана", m.median_seconds == null ? "нет данных" : `${String(m.median_seconds).replace(".", ",")} с`],
    ["Все варианты дороже бюджета", pct(m.over_budget_rate)],
    ["Перестроены после сбоя", m.rescued_trips],
    ["Из них с переходом на Туту", m.rescued_then_checkout],
    ["Вопросы про поездку", m.agent_questions],
    ["Ответы без модели, по правилам", pct(m.agent_rules_rate)],
  ].map(([k, v]) => `<div><span>${k}</span><b>${esc(v)}</b></div>`).join("");
  $("events").innerHTML = d.recent.slice().reverse().map((e) => `<tr><td>${new Date(e.ts * 1000).toLocaleString("ru-RU")}</td><td>${esc(EVENTS[e.name] || e.name)}</td><td>${esc(e.trip_id || "")}</td></tr>`).join("");
}
const refresh = () => load().catch(() => { $("intro").textContent = "Данные не загрузились, попробую ещё раз через несколько секунд."; });
fetch("/api/event", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ session_id: "dashboard", name: "dashboard_opened" }) }).catch(() => {});
refresh(); setInterval(refresh, 5000);
