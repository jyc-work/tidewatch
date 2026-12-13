(function () {
  "use strict";
  var view = document.getElementById("radar-live");
  if (!view) return;
  var source = view.dataset;
  var banner = view.querySelector("[data-live-status]");
  var content = view.querySelector("[data-live-content]");
  var buttons = Array.from(view.querySelectorAll("button[data-live-pool]"));
  var activePool = "up";
  var empty = view.querySelector("[data-live-empty]");
  var checked = view.querySelector("[data-live-check]");
  var history = document.querySelectorAll("[data-radar-static]");
  var intraday = document.querySelector("[data-intraday-date]");
  var datePicker = view.querySelector("[data-radar-date]");
  var dateList = view.querySelector("[data-radar-dates]");
  var current = view.querySelector("[data-radar-current]");
  var ladder = view.querySelector("[data-live-ladder]");
  var boards = view.querySelector("[data-live-boards]");
  var historyBase = new URL("history/", new URL(source.liveUrl, location.href));
  var table = view.querySelector(".t-live");
  var watch = view.querySelector("[data-break-watch]");
  var watchBase = new URL("../watch/", historyBase);
  var watchRequest = 0;
  var watchDate = "";
  var state = null;
  var busy = false;
  var picked = new URL(location.href).searchParams.get("date") || "";
  var revision = 0;
  var activeBoard = null;
  var boardSignature = "";
  var dates = [];

  function cell(row, value) {
    row.insertCell().textContent = value == null || value === "" ? "—" : value;
  }

  function watchCell(row, value, detail) {
    cell(row, value);
    if (detail != null) {
      var line = document.createElement("small");
      line.textContent = detail;
      row.lastElementChild.append(line);
    }
  }

  function percent(value) {
    return value == null ? "—" : (value > 0 ? "+" : "") + value.toFixed(2) + "%";
  }

  async function renderWatch(snapshot) {
    if (!watch) return;
    var request = ++watchRequest;
    var labels = watch.dataset;
    var rowsHost = watch.querySelector("[data-watch-results]");
    var note = watch.querySelector("[data-watch-note]");
    var caption = watch.querySelector("[data-watch-summary]");
    try {
      if (snapshot.phase !== "close" && !dates.length) await loadDates();
      if (request !== watchRequest) return;
      var day = snapshot.phase === "close" ? snapshot.date : dates.find(function (d) {return d < snapshot.date;});
      if (!day) throw new Error("no watch date");
      if (watchDate !== day) {
        note.textContent = labels.watchWaiting;
        caption.textContent = "";
        rowsHost.hidden = true;
      }
      var doc = await getJson(new URL(day + ".json", watchBase));
      if (request !== watchRequest) return;
      if (doc.version !== 1 || doc.date !== day || !Array.isArray(doc.rows) || !Array.isArray(doc.missing_dates)) {
        throw new Error("invalid watch data");
      }
      caption.textContent = day + " · " + doc.rows.length;
      var gap = doc.missing_dates.length ? labels.watchGap.replace("{dates}", doc.missing_dates.join(" · ")) : "";
      note.textContent = [doc.rows.length ? "" : labels.watchEmpty, gap].filter(Boolean).join(" ");
      note.hidden = !note.textContent;
      var watchTable = rowsHost.querySelector("table");
      var frag = document.createDocumentFragment();
      doc.rows.forEach(function (item) {
        var row = document.createElement("tr");
        watchCell(row, item.name, item.code);
        var height = item.ladder + " " + source.boardUnit;
        watchCell(row, item.origin, item.core ? height + " · " + labels.watchCore : height);
        watchCell(row, percent(item.pct), "MA5 " + percent(item.ma5));
        row.lastElementChild.className = item.pct > 0 ? "up" : item.pct < 0 ? "down" : "";
        watchCell(row, item.industry, item.peers == null ? null : labels.watchPeerCount.replace("{count}", item.peers));
        var status = labels["watch" + item.status[0].toUpperCase() + item.status.slice(1)];
        var detail = item.recovered || (item.volume_ratio == null ? "" :
          labels.watchVolume.replace("{ratio}", item.volume_ratio.toFixed(2)));
        if (item.touch === "yes") detail = [detail, labels.watchTouched].filter(Boolean).join(" · ");
        watchCell(row, status, detail || null);
        row.lastElementChild.classList.add("watch-status", "watch-" + item.status);
        frag.append(row);
      });
      watchTable.tBodies[0].replaceChildren(frag);
      rowsHost.hidden = !doc.rows.length;
      if (watchDate !== day) watchTable.dispatchEvent(new Event("rows-filtered"));
      watchTable.dispatchEvent(new Event("rows-updated"));
      watchDate = day;
    } catch (_) {
      if (request !== watchRequest) return;
      watchDate = "";
      caption.textContent = "";
      note.hidden = false;
      note.textContent = labels.watchMissing;
      rowsHost.hidden = true;
    }
  }

  function renderLadder() {
    var groups = new Map();
    state.pools.up.forEach(function (row) {
      if (row.ladder > 0) groups.set(row.ladder, (groups.get(row.ladder) || 0) + 1);
    });
    if (!groups.has(activeBoard)) activeBoard = null;
    ladder.hidden = !groups.size;
    var signature = JSON.stringify([Array.from(groups), activeBoard, activePool]);
    if (signature === boardSignature) return;
    boardSignature = signature;
    var focused = boards.contains(document.activeElement) ? document.activeElement.dataset.board : undefined;
    boards.replaceChildren();
    function add(value, label, count) {
      var button = document.createElement("button");
      button.type = "button";
      button.className = count == null ? "ladder-reset" : "ladder-item";
      button.dataset.board = value == null ? "all" : value;
      button.setAttribute("aria-pressed", String(activePool === "up" && activeBoard === value));
      button.textContent = count == null ? label : label + " · " + count;
      button.addEventListener("click", function () {
        activePool = "up";
        activeBoard = value;
        render(true);
      });
      boards.append(button);
      if (button.dataset.board === focused) button.focus({preventScroll:true});
    }
    add(null, source.all);
    Array.from(groups).sort(function (a,b) {return b[0]-a[0];}).forEach(function (entry) {
      add(entry[0], entry[0] + " " + source.boardUnit, entry[1]);
    });
  }

  function render(resetPage) {
    renderLadder();
    var rows = state.pools[activePool];
    if (activePool === "up" && activeBoard != null) {
      rows = rows.filter(function (row) {return row.ladder === activeBoard;});
    }
    buttons.forEach(function (button) {
      var pool = button.dataset.livePool;
      button.setAttribute("aria-pressed", String(pool === activePool));
      button.querySelector("[data-live-count]").textContent = state.pools[pool].length;
    });
    var fragment = document.createDocumentFragment();
    rows.forEach(function (item) {
      var row = document.createElement("tr");
      cell(row, item.name);
      cell(row, item.code);
      cell(row, percent(item.pct));
      if (item.pct) row.cells[2].className = item.pct > 0 ? "up" : "down";
      cell(row, item.amount == null ? null : (item.amount / 100000000).toFixed(2));
      cell(row, item.first_seal);
      cell(row, item.last_seal);
      cell(row, item.seal_fund == null ? null : (item.seal_fund / 100000000).toFixed(2));
      cell(row, item.ladder);
      cell(row, item.break_times);
      cell(row, item.turnover == null ? null : item.turnover.toFixed(2) + "%");
      cell(row, item.industry);
      row.lastElementChild.classList.add("radar-industry");
      if (item.industry) row.lastElementChild.title = item.industry;
      fragment.appendChild(row);
    });
    table.tBodies[0].replaceChildren(fragment);
    if (resetPage) table.dispatchEvent(new Event("rows-filtered"));
    table.dispatchEvent(new Event("rows-updated"));
    empty.hidden = rows.length > 0;
    empty.textContent = source.providerEmpty;
    checked.hidden = activePool !== "down";
    var result = state.down_check;
    checked.textContent = result && result.eligible > 0
      ? result.candidates ? source.checked.replace("{eligible}", result.eligible).replace("{candidates}", result.candidates)
        : source.historyChecked.replace("{eligible}", result.eligible)
      : source.unverified;
    if (result && result.hits.length) {
      checked.textContent += " " + result.hits.map(function (hit) {
        return hit.name + " (" + hit.code + ") " + hit.price;
      }).join(" · ") + " " + source.match;
    }
  }

  function unavailable(message) {
    state = null;
    watchRequest++;
    content.hidden = true;
    history.forEach(function (section) {section.hidden = Boolean(picked);});
    if (intraday) intraday.hidden = Boolean(picked);
    banner.textContent = message;
  }

  function show(next, historical) {
    if (!next || next.version !== 1 || next.status !== "ok" ||
        buttons.some(function (b) {return !Array.isArray(next.pools?.[b.dataset.livePool]);})) {
      throw new Error("invalid pool data");
    }
    var stamp = next.observed_at?.slice(0, 19).replace("T", " ");
    banner.textContent = historical ? source.historyStatus.replace("{date}", next.date)
      : (next.phase === "close" ? source.close : source.intraday).replace("{time}", stamp);
    var changedDay = !state || state.date !== next.date;
    state = next;
    content.hidden = false;
    history.forEach(function (section) {section.hidden = true;});
    if (intraday) intraday.hidden = intraday.dataset.intradayDate !== next.date;
    render(changedDay);
    renderWatch(next);
  }

  async function getJson(url) {
    var response = await fetch(url,{cache:"no-store",signal:AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error("snapshot unavailable");
    return response.json();
  }

  function renderDates() {
    var selection = picked;
    dateList.replaceChildren();
    [""].concat(dates).forEach(function (day) {
      var button = document.createElement("button");
      button.type = "button";
      button.textContent = day || source.current;
      button.setAttribute("aria-pressed", String(selection === day));
      button.addEventListener("click",function () {
        datePicker.open = false;
        datePicker.querySelector("summary").focus();
        var url = new URL(location.href);
        if (day) url.searchParams.set("date",day);
        else url.searchParams.delete("date");
        window.history.pushState(null,"",url);
        choose(day);
      });
      dateList.append(button);
    });
  }

  async function loadDates() {
    try {
      var list = await getJson(new URL("index.json",historyBase));
      dates = list.dates.filter(function (day) {return /^\d{4}-\d{2}-\d{2}$/.test(day);});
    } catch (_) { /* The current view works without saved dates. */ }
    renderDates();
  }

  async function saved(day, token) {
    var snapshot = await getJson(new URL(day + ".json",historyBase));
    if (token !== revision) return;
    if (snapshot.date !== day || snapshot.phase !== "close") throw new Error("wrong snapshot date");
    show(snapshot,true);
  }

  function choose(day) {
    picked = /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : "";
    current.textContent = picked || source.current;
    renderDates();
    activeBoard = null;
    var token = ++revision;
    if (picked) {
      unavailable(source.waiting);
      saved(picked,token).catch(function () {
        if (token === revision) unavailable(source.historyMissing);
      });
    } else {
      unavailable(source.waiting);
      refresh(true);
    }
  }

  async function refresh(force) {
    if ((busy && !force) || document.hidden || picked) return;
    busy = true;
    var token = revision;
    try {
      var next = await getJson(source.liveUrl);
      if (token !== revision) return;
      if (next.version !== 1 || !(Date.parse(next.expires_at) > Date.now())) {
        throw new Error(source.stale);
      }
      if (next.status !== "ok") throw new Error(source.error);
      show(next,false);
    } catch (_) {
      if (token !== revision) return;
      if (!dates.length) await loadDates();
      if (token !== revision) return;
      try {
        if (!dates.length) throw new Error();
        await saved(dates[0],token);
      } catch (_) {
        if (token === revision) unavailable(source.stale);
      }
    } finally {
      if (token === revision) busy = false;
    }
  }

  buttons.forEach(function (button) {
    button.addEventListener("click", function () {
      if (!state || activePool === button.dataset.livePool) return;
      activePool = button.dataset.livePool;
      activeBoard = null;
      render(true);
    });
  });
  document.addEventListener("visibilitychange", function () {refresh();});
  datePicker.addEventListener("toggle",function () {if(datePicker.open) loadDates();});
  window.addEventListener("popstate",function () {choose(new URL(location.href).searchParams.get("date")||"");});
  choose(picked);
  window.setInterval(refresh, 30000);
})();
