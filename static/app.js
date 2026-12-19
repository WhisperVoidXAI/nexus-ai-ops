"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (n, d = 0) => Number(n || 0).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
const kfmt = (n) => (n >= 1e6 ? (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "K" : num(n));
const clock = () => new Date().toLocaleTimeString("en-GB", { hour12: false });

const AGENTS = {
  support: { ar: "وكيل خدمة العملاء", code: "SUPPORT-01" },
  analyst: { ar: "وكيل تحليل البيانات", code: "ANALYST-02" },
  operations: { ar: "وكيل العمليات", code: "OPS-03" },
};
const TOOL_AR = {
  search_knowledge: "بحث في السياسات", get_order: "جلب الطلب", list_customer_orders: "طلبات العميل",
  create_ticket: "فتح تذكرة", run_sql: "استعلام SQL", list_recent_invoices: "قراءة الفواتير", list_open_tickets: "قراءة التذاكر",
};
const PRIO = { urgent: "عاجل", high: "مرتفع", medium: "متوسط", low: "منخفض" };
const SUGGESTIONS = [
  ["طلب متأخر", "طلبي رقم 386 لم يصل بعد، ما وضعه؟"],
  ["منتج خاطئ", "استلمت سماعة خاطئة في آخر طلب، بريدي layla.saleh38@example.com"],
  ["أعلى الفئات", "ما أكثر 3 فئات تحقيقاً للإيرادات آخر 30 يوماً؟"],
  ["مقارنة شهرية", "قارن مبيعات هذا الشهر بالشهر السابق"],
  ["سؤال ضمان", "هل الشاشة مشمولة بالضمان إذا فيها بكسلات ميتة؟"],
  ["أولويات اليوم", "ما أهم التذاكر والفواتير التي تحتاج متابعة اليوم؟"],
];
let sessionId = null;

// ------------------------------------------------------------ small safe markdown
function md(text) {
  const lines = esc(text).split("\n");
  let html = "", list = null;
  const inline = (s) => s.replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>").replace(/`(.+?)`/g, "<code>$1</code>");
  const close = () => { if (list) { html += `</${list}>`; list = null; } };
  for (const line of lines) {
    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)/))) { close(); html += `<h${m[1].length + 1}>${inline(m[2])}</h${m[1].length + 1}>`; }
    else if ((m = line.match(/^\s*[-*•]\s+(.*)/))) { if (list !== "ul") { close(); html += "<ul>"; list = "ul"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = line.match(/^\s*\d+[.)]\s+(.*)/))) { if (list !== "ol") { close(); html += "<ol>"; list = "ol"; } html += `<li>${inline(m[1])}</li>`; }
    else if (line.trim() === "") close();
    else { close(); html += `<p>${inline(line)}</p>`; }
  }
  close();
  return html;
}

// ------------------------------------------------------------ masthead
const localStamp = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")} · ${d.toTimeString().slice(0, 5)}`;
function setDate() {
  const now = new Date();
  $("#date-ar").textContent = new Intl.DateTimeFormat("ar-EG-u-ca-gregory", { weekday: "long", day: "numeric", month: "long", year: "numeric" }).format(now);
  $("#date-iso").textContent = localStamp();
}

async function loadStatus() {
  const h = await fetch("/api/health").then((r) => r.json());
  $("#status").className = "pill " + (h.llm ? "on" : "off");
  $("#status-text").textContent = h.llm ? "النموذج متصل · 3 وكلاء" : "لا يوجد مفتاح LLM في .env";
  $("#status-latency").textContent = h.model || "—";
}

// ------------------------------------------------------------ KPIs + analytics
async function loadKpis() {
  const k = await fetch("/api/kpis").then((r) => r.json());
  const open = Object.values(k.open_tickets).reduce((a, b) => a + b, 0);
  const urgent = k.open_tickets.urgent || 0;
  const g = k.revenue_growth_pct;

  const cell = (label, tag, value, unit, alert) => `<div class="kpi">
      <div class="kpi-top"><span class="kpi-label">${label}</span>${tag || ""}</div>
      <div class="kpi-val${alert ? " alert" : ""}"><b>${value}</b><small>${unit}</small></div></div>`;
  $("#kpis").innerHTML = [
    cell("إيرادات ٣٠ يوماً", g == null ? "" : `<span class="tag ${g >= 0 ? "up" : "down"}" dir="ltr">${g >= 0 ? "+" : ""}${g}%</span>`, num(k.revenue), "USD"),
    cell("الطلبات", "", num(k.orders), "ORD"),
    cell("متوسط قيمة الطلب", "", num(k.avg_order_value, 2), "USD"),
    cell("معدل المرتجعات", "", k.return_rate_pct + "%", "30D"),
    cell("التذاكر المفتوحة", urgent ? `<span class="tag hot"><span dir="ltr">${urgent}</span> عاجلة</span>` : "", num(open), urgent ? `${urgent} URGENT` : "OPEN"),
    cell("فواتير بتنبيهات", k.invoices.flagged ? `<span class="tag hot">مراجعة</span>` : `<span class="tag up">سليمة</span>`,
      String(k.invoices.flagged).padStart(2, "0"), `/ ${k.invoices.total} FLAGGED`, k.invoices.flagged > 0),
  ].join("");
  $("#count-tickets").textContent = open ? `(${open})` : "";
  $("#count-invoices").textContent = k.invoices.flagged ? `(${k.invoices.flagged})` : "";

  drawRevenue(k.revenue_by_day);

  const total = k.revenue_by_category.reduce((a, c) => a + c.revenue, 0) || 1;
  const fills = ["var(--ink)", "var(--olive)", "var(--slate)", "var(--ink-muted)", "var(--ink-subtle)", "var(--rule-soft)"];
  $("#chart-cats").innerHTML = k.revenue_by_category.map((c, i) => {
    const pct = (100 * c.revenue) / total;
    return `<div><div class="bar-top"><span>${esc(c.category)}</span><span class="mono" dir="ltr">${pct.toFixed(0)}% · ${kfmt(c.revenue)}</span></div>
      <div class="track"><div class="fill" style="width:${pct.toFixed(1)}%;background:${fills[i % fills.length]}"></div></div></div>`;
  }).join("") || `<div class="empty">لا توجد بيانات</div>`;

  $("#top-products").innerHTML = k.top_products.map((p, i) => `<li>
      <div class="rank-l"><span class="rank-n" dir="ltr">${String(i + 1).padStart(2, "0")}</span>
        <div><p class="rank-name">${esc(p.name)}</p><span class="rank-sub" dir="ltr">${num(p.units)} UNITS</span></div></div>
      <span class="rank-v" dir="ltr">${num(p.revenue)} USD</span></li>`).join("") || `<li class="empty">لا توجد بيانات</li>`;

  $("#low-stock").innerHTML = k.low_stock.length ? k.low_stock.map((p) => `<li>
      <span>${esc(p.name)}</span><span class="badge ${p.stock === 0 ? "urgent" : "high"}"><span class="mono">${p.stock}</span> متبقٍ</span></li>`).join("")
    : `<li class="empty">كل المنتجات فوق حد الطلب</li>`;
}

function drawRevenue(days) {
  if (!days.length) { $("#chart-revenue").innerHTML = `<div class="empty">لا توجد بيانات</div>`; return; }
  const W = 460, H = 150, L = 40, R = 8, T = 12, B = 30;
  const max = Math.max(...days.map((d) => d.rev)) * 1.08, min = 0;
  const x = (i) => L + (i * (W - L - R)) / Math.max(days.length - 1, 1);
  const y = (v) => T + (1 - (v - min) / (max - min)) * (H - T - B);
  const pts = days.map((d, i) => `${x(i).toFixed(1)},${y(d.rev).toFixed(1)}`).join(" ");
  const last = days[days.length - 1];
  $("#rev-last").textContent = `${num(last.rev)} USD`;
  const ticks = [max * 0.92, max * 0.5, 0].map((v) => {
    const yy = y(v).toFixed(1);
    return `<line x1="${L}" y1="${yy}" x2="${W}" y2="${yy}" stroke="#D5D0C5" stroke-width="1" ${v ? 'stroke-dasharray="2,3"' : ""}/>
      <text x="0" y="${(+yy + 3).toFixed(1)}" fill="#787776" font-family="IBM Plex Mono" font-size="10">${kfmt(v)}</text>`;
  }).join("");
  const label = (d) => new Date(d + "T00:00").toLocaleDateString("en-US", { month: "short", day: "2-digit" }).toUpperCase();
  const mid = Math.floor(days.length / 2);
  $("#chart-revenue").innerHTML = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="الإيرادات اليومية" style="direction:ltr">
    ${ticks}
    <polyline fill="none" stroke="#141414" stroke-width="1.5" stroke-linejoin="round" points="${pts}"/>
    ${days.map((d, i) => `<circle cx="${x(i).toFixed(1)}" cy="${y(d.rev).toFixed(1)}" r="6" fill="transparent"><title>${d.d}: ${num(d.rev)} USD · ${d.n} orders</title></circle>`).join("")}
    <circle cx="${x(days.length - 1).toFixed(1)}" cy="${y(last.rev).toFixed(1)}" r="4.5" fill="#E5482D" stroke="#F4F1EA" stroke-width="1.5"/>
    <text x="${L}" y="${H - 8}" fill="#787776" font-family="IBM Plex Mono" font-size="10">${label(days[0].d)}</text>
    <text x="${x(mid).toFixed(1)}" y="${H - 8}" fill="#787776" font-family="IBM Plex Mono" font-size="10" text-anchor="middle">${label(days[mid].d)}</text>
    <text x="${W}" y="${H - 8}" fill="#E5482D" font-family="IBM Plex Mono" font-size="10" font-weight="600" text-anchor="end">${label(last.d)}</text>
  </svg>`;
}

// ------------------------------------------------------------ agents room (live SSE trace)
function addPrompt(text) {
  $("#intro")?.remove();
  const el = document.createElement("div");
  el.className = "prompt";
  el.innerHTML = `<div class="meta-row"><span class="who">مدير العمليات</span><span class="mono" dir="ltr">${clock()}</span></div><p></p>`;
  el.querySelector("p").textContent = text;
  $("#stream").append(el);
}

function addReply() {
  const el = document.createElement("article");
  el.className = "reply";
  el.innerHTML = `<div class="meta-row">
      <div class="agent-id"><i class="sq"></i><span class="name">الموجّه يقرأ الطلب…</span><span class="code-tag" dir="ltr">ROUTER</span></div>
      <span class="mono stamp" dir="ltr">${clock()}</span></div>
    <div class="timeline"></div>
    <div class="answer thinking">يعمل الوكلاء</div>`;
  $("#stream").append(el);
  return el;
}

function setAgent(reply, agent) {
  const a = AGENTS[agent] || { ar: agent, code: agent.toUpperCase() };
  reply.dataset.agent = agent;
  reply.querySelector(".agent-id .sq").className = "sq " + agent;
  reply.querySelector(".agent-id .name").textContent = a.ar;
  const tag = reply.querySelector(".agent-id .code-tag");
  tag.className = "code-tag " + agent; tag.textContent = a.code;
}

function callText(tool, args) {
  const parts = Object.entries(args || {}).map(([k, v]) => {
    let s = typeof v === "string" ? JSON.stringify(v) : JSON.stringify(v);
    if (s.length > 90) s = s.slice(0, 87) + "…\"";
    return `${k}=${s}`;
  });
  return `${tool}(${parts.join(", ")})`;
}

function stepFor(ev) {
  const t = `<span class="t" dir="ltr">${(ev.t_ms / 1000).toFixed(1)}s</span>`;
  if (ev.type === "route")
    return ["", `<span class="k">الموجّه اختار:</span><span class="v">${esc(ev.title_ar)}</span>${t}<span class="why" dir="auto">${esc(ev.reason)}</span>`];
  if (ev.type === "tool_call")
    return [ev.agent, `<span class="k">${esc(TOOL_AR[ev.tool] || "أداة")}:</span><code class="call">${esc(callText(ev.tool, ev.args))}</code>${t}`];
  if (ev.type === "tool_result")
    return [ev.ok ? ev.agent : "fail", `<span class="k">${ev.ok ? "النتيجة:" : "خطأ في الأداة، الوكيل يصحّح:"}</span>${t}<span class="result">${esc(ev.preview)}</span>`];
  if (ev.type === "guardrail")
    return ["fail", `<div class="guard"><span class="g-head">حارس الجودة · <span class="mono" dir="ltr">GUARDRAIL</span></span><p>${esc(ev.message)}</p></div>`];
  if (ev.type === "error")
    return ["fail", `<span class="k err">خطأ:</span><span>${esc(ev.message)}</span>${t}`];
  return null;
}

async function send(text) {
  text = text.trim();
  if (!text) return;
  $("#send").disabled = true;
  addPrompt(text);
  const reply = addReply();
  const line = reply.querySelector(".timeline"), answer = reply.querySelector(".answer");
  const stream = $("#stream");
  const scroll = () => { stream.scrollTop = stream.scrollHeight; };
  scroll();
  try {
    const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text, session_id: sessionId }) });
    if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
    const reader = res.body.getReader(), dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i); buf = buf.slice(i + 2);
        if (!chunk.startsWith("data: ")) continue;
        const ev = JSON.parse(chunk.slice(6));
        if (ev.type === "session") sessionId = ev.session_id;
        else if (ev.type === "answer") { answer.classList.remove("thinking"); answer.innerHTML = md(ev.content); }
        else if (ev.type === "done") {
          answer.classList.remove("thinking");
          if (answer.textContent === "يعمل الوكلاء") answer.innerHTML = `<span class="err">تعذّر إكمال الطلب.</span>`;
          reply.querySelector(".stamp").textContent = `${clock()} · ${(ev.latency_ms / 1000).toFixed(1)}s`;
          loadKpis(); loadTickets();
        } else {
          if (ev.type === "route") setAgent(reply, ev.agent);
          const s = stepFor(ev);
          if (s) { const d = document.createElement("div"); d.className = "step " + s[0]; d.innerHTML = s[1]; line.append(d); }
        }
        scroll();
      }
    }
  } catch (e) {
    answer.classList.remove("thinking");
    answer.innerHTML = `<span class="err">${esc(e.message)}</span>`;
  } finally {
    $("#send").disabled = false;
    $("#input").focus();
    scroll();
  }
}

// ------------------------------------------------------------ tickets / invoices / report
async function loadTickets() {
  const t = await fetch("/api/tickets").then((r) => r.json());
  const urgent = t.filter((x) => x.priority === "urgent").length;
  $("#tickets-sum").textContent = `${urgent} URGENT / ${t.length} OPEN`;
  $("#tickets").innerHTML = t.length ? t.map((x) => `<tr>
      <td class="id" dir="ltr">#${x.id}</td>
      <td><div class="subj" dir="auto">${esc(x.subject)}</div><div class="body" dir="auto">${esc(x.body)}</div>
        <div class="foot">${esc(x.customer_email || "—")} · ${esc(x.created_by)} · ${esc(x.created_at)}</div></td>
      <td class="end"><div class="state"><span class="badge ${esc(x.priority)}">${PRIO[x.priority] || esc(x.priority)}</span>
        <button class="btn-line" data-resolve="${x.id}">إغلاق</button></div></td></tr>`).join("")
    : `<tr><td colspan="3" class="empty">لا توجد تذاكر مفتوحة</td></tr>`;
}

async function loadInvoices() {
  const inv = await fetch("/api/invoices").then((r) => r.json());
  const flagged = inv.filter((x) => x.warnings.length).length;
  $("#invoices-sum").textContent = `${flagged} FLAGGED / ${inv.length}`;
  $("#invoices").innerHTML = inv.length ? inv.map((x) => `<tr>
      <td class="id" dir="ltr">${esc(x.invoice_number || "?")}</td>
      <td><div class="subj" dir="auto">${esc(x.vendor || "?")}</div>
        <div class="foot">${esc(x.invoice_date || "?")} · ${x.line_items.length} LINES · ${esc(x.source_file || "")}</div>
        ${x.warnings.length ? x.warnings.map((w) => `<span class="flag">تنبيه: <bdi dir="ltr">${esc(w)}</bdi></span>`).join("") : `<span class="okline">الحسابات متطابقة</span>`}</td>
      <td class="end id" dir="ltr">${x.total == null ? "?" : num(x.total, 2)} ${esc(x.currency || "")}</td></tr>`).join("")
    : `<tr><td colspan="3" class="empty">لم تُرفع فواتير بعد. جرّب الملفات في مجلد samples.</td></tr>`;
}

async function upload(file) {
  const title = $("#drop .drop-title"), note = $("#drop-note");
  title.textContent = "جارٍ الاستخراج والتحقق…";
  note.hidden = true;
  const fd = new FormData(); fd.append("file", file);
  try {
    const res = await fetch("/api/documents", { method: "POST", body: fd });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || res.statusText);
    note.className = "drop-note " + (data.warnings?.length ? "bad" : "good");
    note.textContent = data.warnings?.length ? `استُخرجت الفاتورة مع ${data.warnings.length} تنبيه` : "استُخرجت الفاتورة والحسابات متطابقة";
  } catch (e) {
    note.className = "drop-note bad";
    note.textContent = "تعذّر رفع الملف: " + e.message;
  }
  note.hidden = false;
  title.textContent = "ارفع فاتورة مورد";
  $("#file").value = "";
  loadInvoices(); loadKpis();
}

async function genReport() {
  const btn = $("#gen-report");
  btn.disabled = true; btn.textContent = "وكيل التقارير يكتب…";
  try {
    const res = await fetch("/api/report", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lang: "Arabic" }) });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    $("#report").innerHTML = md(data.markdown);
    $("#report-edition").textContent = "EDITION · " + localStamp();
  } catch (e) { $("#report").innerHTML = `<p class="err">${esc(e.message)}</p>`; }
  btn.disabled = false; btn.textContent = "أعد كتابة الموجز";
}

// ------------------------------------------------------------ wiring
document.querySelectorAll(".tab-btn").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tab-btn").forEach((x) => { const on = x === b; x.classList.toggle("active", on); x.setAttribute("aria-selected", on); });
  document.querySelectorAll(".panel").forEach((p) => { p.hidden = p.id !== "panel-" + b.dataset.tab; });
}));
$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("#input").value; $("#input").value = ""; send(v); });
$("#suggest").insertAdjacentHTML("beforeend", SUGGESTIONS.map(([label, q]) => `<button type="button" class="chip" title="${esc(q)}" data-q="${esc(q)}">${esc(label)}</button>`).join(""));
$("#suggest").addEventListener("click", (e) => { const q = e.target.closest(".chip")?.dataset.q; if (q && !$("#send").disabled) send(q); });
$("#tickets").addEventListener("click", async (e) => {
  const id = e.target.dataset.resolve;
  if (id) { e.target.disabled = true; await fetch(`/api/tickets/${id}/resolve`, { method: "POST" }); loadTickets(); loadKpis(); }
});
$("#file").addEventListener("change", (e) => e.target.files[0] && upload(e.target.files[0]));
const drop = $("#drop");
["dragover", "dragenter"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]));
$("#gen-report").addEventListener("click", genReport);

setDate(); setInterval(setDate, 30000);
loadStatus(); loadKpis(); loadTickets(); loadInvoices();
