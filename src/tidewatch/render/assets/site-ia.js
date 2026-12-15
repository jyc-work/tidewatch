const snapshots = new Map();

function snapshot(url) {
  if (!snapshots.has(url)) {
    snapshots.set(url, fetch(url, {cache: "no-cache"}).then(response => {
      if (!response.ok) throw new Error(String(response.status));
      return response.json();
    }));
  }
  return snapshots.get(url);
}

for (const node of document.querySelectorAll("[data-tw-snapshot]")) {
  const english = node.lang === "en";
  const load = async () => {
    try {
      const data = await snapshot(node.dataset.twSnapshot);
      if (node.dataset.symbol) {
        const row = data.rows.find(item => item.code === node.dataset.symbol);
        if (!row) {
          node.textContent = english ? "Outside the latest monitored sample." : "该股未进入最新一期监控样本。";
          return;
        }
        const metrics = ["3","10","30"].map(n => {
          const item = row.windows[n];
          const number = item.value === null ? "—" : (Number(item.value).toFixed(2) + "%");
          return english ? n + "D " + number : n + " 日 " + number;
        });
        node.textContent = [data.date, ...metrics].join(" · ");
      } else {
        node.textContent = english
          ? data.date + " close · " + data.reached + " reached · " + data.near + " near · " + data.rows.length + " monitored"
          : data.date + " 收盘 · " + data.reached + " 只估算触阈 · " + data.near + " 只接近阈值 · 监控 " + data.rows.length + " 只";
        const market = document.querySelector("[data-tw-market]");
        if (market && /^\d{4}-\d{2}-\d{2}$/.test(data.date)) {
          const close = await snapshot(market.dataset.twMarket + data.date + ".json");
          if (close.date === data.date && close.status === "ok" && close.phase === "close") {
            market.querySelector("[data-tw-market-date]").textContent =
              data.date + (english ? " close" : " 收盘");
            for (const field of market.querySelectorAll("[data-pool]")) {
              const rows = close.pools[field.dataset.pool];
              if (Array.isArray(rows)) field.textContent = String(rows.length);
            }
          }
        }
      }
    } catch {
      // Keep the static unavailable state and the route to the full radar.
    }
  };
  const parent = node.closest("details");
  if (parent) parent.addEventListener("toggle", () => { if (parent.open) load(); });
  else load();
}

const desk = document.querySelector("[data-tw-workbench]");
if (desk) {
  const base = desk.dataset.twWorkbench;
  const english = desk.lang === "en";
  const reportsStatus = desk.querySelector("[data-desk-reports-status]");
  const jobsStatus = desk.querySelector("[data-desk-jobs-status]");
  const reports = desk.querySelector("[data-desk-reports]");
  const jobs = desk.querySelector("[data-desk-jobs]");
  const reportStates = english ? {ready:"Ready",partial:"Partial data",missing:"Missing data"}
    : {ready:"数据已齐",partial:"覆盖有缺口",missing:"数据缺失"};
  const jobStates = english ? {published:"Archived",failed:"Failed",running:"In progress or interrupted"}
    : {published:"已归档",failed:"生成失败",running:"生成中或已中断"};
  const isDay = value => /^\d{4}-\d{2}-\d{2}$/.test(value);
  const jobLink = date => base + "?" + new URLSearchParams({date});
  function row(label, state, url, kind) {
    const item = document.createElement("li");
    const target = document.createElement(url ? "a" : "div");
    target.className = "tw-desk-row-link";
    if (url) {
      target.href = url;
      target.setAttribute("aria-label", label + " · " + state);
    }
    const title = document.createElement("span");
    title.className = "tw-desk-row-label";
    title.textContent = label;
    const badge = document.createElement("span");
    badge.className = "tw-desk-state";
    badge.dataset.state = kind;
    badge.textContent = state;
    const arrow = document.createElement("span");
    arrow.className = "tw-desk-arrow";
    arrow.setAttribute("aria-hidden", "true");
    arrow.textContent = "→";
    target.append(title, badge, arrow);
    item.append(target);
    return item;
  }
  async function loadDesk() {
    let index;
    try {
      index = await snapshot(base + "index.json");
      const runs = index.jobs.filter(j => isDay(j.date)).slice(0, 5);
      for (const job of runs) {
        jobs.append(row(job.date, jobStates[job.status] || (english ? "Unknown" : "状态未知"),
                        jobLink(job.date), job.status));
      }
      if (!runs.length) jobsStatus.textContent = english ? "No recent runs." : "暂无生成记录。";
    } catch {
      reportsStatus.textContent = english ? "Archive unavailable. Open Report Studio to retry."
        : "暂时读不到归档，可打开图报中心重试。";
      jobsStatus.textContent = english ? "Run history unavailable." : "暂时读不到生成记录。";
      return;
    }
    const day = index.dates.filter(isDay).sort().at(-1);
    if (!day) {
      reportsStatus.textContent = english ? "No archived reports." : "暂无已归档图报。";
      return;
    }
    try {
      const manifest = await snapshot(base + day + "/manifest.json");
      if (manifest.date !== day || !Array.isArray(manifest.variants)) throw new Error("invalid manifest");
      const variants = new Map();
      for (const item of manifest.variants) {
        if (!item.template || !item.title) continue;
        if (!variants.has(item.template) || (item.theme === "research" && item.height === 1440)) {
          variants.set(item.template, item);
        }
      }
      if (!variants.size) {
        reportsStatus.textContent = english ? "No reports for this session." : "该交易日暂无可预览图报。";
        return;
      }
      for (const item of variants.values()) {
        const url = base + "?" + new URLSearchParams({date:day,template:item.template,
          theme:item.theme,height:item.height});
        reports.append(row(item.title, reportStates[item.status] || (english ? "Unknown" : "状态未知"),
                           url, item.status));
      }
      reportsStatus.textContent = english ? day + " · " + variants.size + " reports"
        : day + " · " + variants.size + " 份图报";
    } catch {
      reportsStatus.textContent = english ? "Latest report list unavailable." : "暂时读不到最近一期图报。";
    }
  }
  loadDesk();
}

for (const panel of document.querySelectorAll("[data-health]")) {
  const info = panel.querySelector("p");
  const english = document.documentElement.lang.startsWith("en");
  const terms = {"收盘雷达":"Close radar","股池对账":"Pool reconciliation","旧档核验":"Legacy evidence",
    "快照异常":"Snapshot errors","个股快照":"Stocks","题材":"Themes","龙虎榜":"Trading seats",
    "行情日线":"Daily prices","行情任务":"Price job","龙虎榜任务":"Seats job","板块任务":"Sector job",
    "个股任务":"Stock job","图报中心":"Reports","研究计算":"Research","已核验":"Checked",
    "证据待核":"Unverified","覆盖":"Coverage","归档":"Archived","可评价":"Evaluable",
    "日有差异":"days with discrepancies","日来源或时间不全":"days without source or time",
    "日格式异常":"days with invalid format","成功":"Success","失败":"Failed","运行中":"Running",
    "未通过":"Rejected","待核":"Unknown","行":"rows","日":"days"};
  const localize = value => english ? Object.entries(terms).reduce(
    (s, [key, label]) => s.replaceAll(key, label), value) : value;
  snapshot(panel.dataset.health).then(({updated, rows}) => {
    info.textContent = english ? "Checked " + updated + " (China time). Latest dates may have partial coverage." : "最近检查 " + updated + "（北京时间） · 日期为各模块最新记录，不代表当日数据完整";
    for (const [name, day, note] of rows) {
      const li = document.createElement("li");
      for (const text of [name, day, note]) {
        const span = document.createElement("span");
        span.textContent = localize(text);
        li.append(span);
      }
      panel.querySelector("ul").append(li);
    }
  }).catch(() => { info.textContent = english ? "Status unavailable" : "暂时无法获取运行状态"; });
}
