"use strict";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const money = (n) => "$" + Number(n || 0).toLocaleString("en-US", { maximumFractionDigits: 0 });
const TOOL_AR = {
  search_knowledge: "بحث في قاعدة المعرفة", get_order: "جلب بيانات الطلب", list_customer_orders: "طلبات العميل",
  create_ticket: "فتح تذكرة دعم", run_sql: "استعلام SQL", list_recent_invoices: "قراءة الفواتير", list_open_tickets: "قراءة التذاكر",
};
const SUGGESTIONS = [
  "طلبي رقم 386 لم يصل بعد، ما وضعه؟",
  "استلمت سماعة خاطئة في آخر طلب، بريدي layla.saleh38@example.com",
  "ما أكثر 3 فئات تحقيقاً للإيرادات آخر 30 يوماً؟",
  "قارن مبيعات هذا الشهر بالشهر السابق",
  "هل الشاشة مشمولة بالضمان إذا فيها بكسلات ميتة؟",
  "ما أهم التذاكر والفواتير التي تحتاج متابعة اليوم؟",
];
let sessionId = null;

// ------------------------------------------------------------ markdown (small, safe)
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
    else if (line.trim() === "") { close(); }
    else { close(); html += `<p>${inline(line)}</p>`; }
  }
  close();
  return html;
}

// ------------------------------------------------------------ status + KPIs
async function loadStatus() {
  const h = await fetch("/api/health").then((r) => r.json());
  const el = $("#status");
  el.className = "status " + (h.llm ? "on" : "off");
  el.textContent = h.llm ? `متصل بالنموذج: ${h.model}` : "لا يوجد مفتاح LLM — أضفه في .env";
}

async function loadKpis() {
  const k = await fetch("/api/kpis").then((r) => r.json());
  const open = Object.values(k.open_tickets).reduce((a, b) => a + b, 0);
  const g = k.revenue_growth_pct;
  const cards = [
    ["الإيرادات (30 يوماً)", money(k.revenue), g == null ? "" : `<div class="delta ${g >= 0 ? "up" : "down"}">${g >= 0 ? "▲" : "▼"} ${Math.abs(g)}% vs prev</div>`],
    ["الطلبات", k.orders, ""],
    ["متوسط قيمة الطلب", money(k.avg_order_value), ""],
    ["نسبة الإرجاع", k.return_rate_pct + "%", ""],
    ["تذاكر مفتوحة", open, k.open_tickets.urgent ? `<div class="delta down">${k.open_tickets.urgent} urgent</div>` : ""],
    ["فواتير بها تحذيرات", `${k.invoices.flagged}/${k.invoices.total}`, ""],
  ];
  $("#kpis").innerHTML = cards.map(([l, v, d]) => `<div class="kpi"><div class="label">${l}</div><div class="value">${v}</div>${d}</div>`).join("");
  drawRevenue(k.revenue_by_day);
  const maxC = Math.max(...k.revenue_by_category.map((c) => c.revenue), 1);
  $("#chart-cats").innerHTML = k.revenue_by_category.map((c) =>
    `<div class="bar-row"><span>${esc(c.category)}</span><div class="bar" style="width:${(100 * c.revenue / maxC).toFixed(1)}%"></div><span class="num">${money(c.revenue)}</span></div>`).join("");
  $("#top-products").innerHTML = k.top_products.map((p, i) =>
    `<div class="list-item"><div class="row"><span>${i + 1}. ${esc(p.name)}</span><span class="muted">${p.units} وحدة · <bdi>${money(p.revenue)}</bdi></span></div></div>`).join("");
  $("#low-stock").innerHTML = k.low_stock.length ? k.low_stock.map((p) =>
    `<div class="list-item"><div class="row"><span>${esc(p.name)}</span><span class="prio ${p.stock === 0 ? "urgent" : "high"}">${p.stock} left</span></div></div>`).join("") : `<div class="empty">لا يوجد</div>`;
}

function drawRevenue(days) {
  if (!days.length) { $("#chart-revenue").innerHTML = `<div class="empty">لا توجد بيانات</div>`; return; }
  const W = 600, H = 170, P = 8;
  const max = Math.max(...days.map((d) => d.rev)) * 1.1;
  const x = (i) => P + (i * (W - 2 * P)) / Math.max(days.length - 1, 1);
  const y = (v) => H - P - (v / max) * (H - 2 * P);
  const pts = days.map((d, i) => `${x(i).toFixed(1)},${y(d.rev).toFixed(1)}`).join(" ");
  $("#chart-revenue").innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" style="direction:ltr">
    <defs><linearGradient id="g" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#6d8cff" stop-opacity=".45"/><stop offset="1" stop-color="#6d8cff" stop-opacity="0"/></linearGradient></defs>
    <polygon points="${x(0)},${H - P} ${pts} ${x(days.length - 1)},${H - P}" fill="url(#g)"/>
    <polyline points="${pts}" fill="none" stroke="#6d8cff" stroke-width="2.5" vector-effect="non-scaling-stroke"/>
    ${days.map((d, i) => `<circle cx="${x(i)}" cy="${y(d.rev)}" r="2.5" fill="#c77dff"><title>${d.d}: ${money(d.rev)} (${d.n} orders)</title></circle>`).join("")}
  </svg>`;
}

// ------------------------------------------------------------ chat with live trace
function addUser(text) {
  const el = document.createElement("div");
  el.className = "msg user"; el.textContent = text;
  $("#messages").append(el);
}

function addBot() {
  const wrap = document.createElement("div");
  wrap.className = "msg bot";
  wrap.innerHTML = `<div class="trace"></div><div class="answer thinking">يعمل الوكلاء</div>`;
  $("#messages").append(wrap);
  return wrap;
}

function stepHtml(ev) {
  const t = `<span class="t">${(ev.t_ms / 1000).toFixed(1)}s</span>`;
  if (ev.type === "route")
    return [`route`, `<span class="dot"></span><div>الموجّه حوّل الطلب إلى <b>${esc(ev.title_ar)}</b><div class="muted">${esc(ev.reason)}</div></div>${t}`];
  if (ev.type === "tool_call")
    return [ev.agent, `<span class="dot"></span><div style="flex:1">🔧 ${esc(TOOL_AR[ev.tool] || ev.tool)}<code>${esc(JSON.stringify(ev.args, null, 1))}</code></div>${t}`];
  if (ev.type === "tool_result")
    return [ev.agent + (ev.ok ? "" : " fail"), `<span class="dot"></span><div style="flex:1">${ev.ok ? "✓ النتيجة" : "✗ خطأ — الوكيل سيصحح"}<code>${esc(ev.preview)}</code></div>${t}`];
  if (ev.type === "guardrail")
    return ["fail", `<span class="dot"></span><div>🛡 حارس الجودة: ${esc(ev.message)}</div>${t}`];
  if (ev.type === "error") return ["fail", `<span class="dot"></span><div>${esc(ev.message)}</div>${t}`];
  return null;
}

async function send(text) {
  if (!text.trim()) return;
  $("#send").disabled = true;
  addUser(text);
  const bot = addBot();
  const trace = bot.querySelector(".trace"), answer = bot.querySelector(".answer");
  const scroll = () => { $("#messages").scrollTop = $("#messages").scrollHeight; };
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
        else if (ev.type === "answer") {
          answer.classList.remove("thinking");
          answer.innerHTML = `<span class="agent-tag ${ev.agent}">● ${esc(bot.dataset.agent || "")}</span>${md(ev.content)}`;
        } else if (ev.type === "done") {
          answer.classList.remove("thinking");
          if (answer.textContent === "يعمل الوكلاء") answer.textContent = "تعذر إكمال الطلب.";
          loadKpis(); loadTickets();
        } else {
          if (ev.type === "route") bot.dataset.agent = ev.title_ar;
          const s = stepHtml(ev);
          if (s) { const d = document.createElement("div"); d.className = "step " + s[0]; d.innerHTML = s[1]; trace.append(d); }
        }
        scroll();
      }
    }
  } catch (e) {
    answer.classList.remove("thinking");
    answer.innerHTML = `<span class="warn">${esc(e.message)}</span>`;
  } finally {
    $("#send").disabled = false;
    scroll();
  }
}

// ------------------------------------------------------------ tickets / invoices / report
async function loadTickets() {
  const t = await fetch("/api/tickets").then((r) => r.json());
  $("#tickets").innerHTML = t.length ? t.map((x) => `<div class="list-item">
      <div class="row"><b>#${x.id} ${esc(x.subject)}</b><span class="prio ${x.priority}">${x.priority}</span></div>
      <div class="muted" style="margin:4px 0">${esc(x.body)}</div>
      <div class="row"><span class="muted">${esc(x.customer_email || "")} · ${esc(x.created_by)} · ${esc(x.created_at)}</span>
      <button class="small-btn" data-resolve="${x.id}">إغلاق</button></div></div>`).join("") : `<div class="empty">لا توجد تذاكر مفتوحة</div>`;
}

async function loadInvoices() {
  const inv = await fetch("/api/invoices").then((r) => r.json());
  $("#invoices").innerHTML = inv.length ? inv.map((x) => `<div class="list-item">
      <div class="row"><b>${esc(x.vendor || "?")}</b><span style="direction:ltr">${esc(x.currency || "")} ${x.total ?? "?"}</span></div>
      <div class="muted">#${esc(x.invoice_number || "?")} · ${esc(x.invoice_date || "?")} · ${x.line_items.length} بنود · ${esc(x.source_file || "")}</div>
      ${x.warnings.length ? x.warnings.map((w) => `<div class="warn">⚠ <bdi dir="ltr">${esc(w)}</bdi></div>`).join("") : `<div class="okline">✓ الحسابات متطابقة</div>`}
    </div>`).join("") : `<div class="empty">لم تُرفع فواتير بعد — جرّب الملفات في مجلد samples</div>`;
}

async function upload(file) {
  const drop = $("#drop");
  drop.querySelector("strong").textContent = "جاري الاستخراج والتحقق…";
  const fd = new FormData(); fd.append("file", file);
  try {
    const res = await fetch("/api/documents", { method: "POST", body: fd });
    if (!res.ok) throw new Error((await res.json()).detail);
  } catch (e) { alert(e.message); }
  drop.querySelector("strong").textContent = "ارفع فاتورة مورد";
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
  } catch (e) { $("#report").innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
  btn.disabled = false; btn.textContent = "إنشاء تقرير تنفيذي بالذكاء الاصطناعي";
}

// ------------------------------------------------------------ wiring
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("hidden", t.id !== "tab-" + b.dataset.tab));
}));
$("#chat-form").addEventListener("submit", (e) => { e.preventDefault(); const v = $("#input").value; $("#input").value = ""; send(v); });
$("#input").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); $("#chat-form").requestSubmit(); } });
$("#suggest").innerHTML = SUGGESTIONS.map((s) => `<button type="button">${esc(s)}</button>`).join("");
$("#suggest").addEventListener("click", (e) => { if (e.target.tagName === "BUTTON") send(e.target.textContent); });
$("#tickets").addEventListener("click", async (e) => {
  const id = e.target.dataset.resolve;
  if (id) { await fetch(`/api/tickets/${id}/resolve`, { method: "POST" }); loadTickets(); loadKpis(); }
});
$("#file").addEventListener("change", (e) => e.target.files[0] && upload(e.target.files[0]));
const drop = $("#drop");
["dragover", "dragenter"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]));
$("#gen-report").addEventListener("click", genReport);

loadStatus(); loadKpis(); loadTickets(); loadInvoices();
