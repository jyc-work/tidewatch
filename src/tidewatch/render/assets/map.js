/* tidewatch · 板块工作台联动 + 图谱工具栏（零依赖）
 * 数据来自内联 JSON（#sector-data），JS 只做：
 *   1. 工具栏筛选（类型 / 周期 / 模式）
 *   2. 选中态与右栏 Inspector 更新
 *   3. 重点板块标签
 * 不请求后端、不从表格文字反解析数据。
 */
(function () {
  "use strict";

  function init() {
    var el = document.getElementById("sector-data");
    var map = document.querySelector(".sector-map");
    if (!el || !map) return;

    var data = [];
    try { data = JSON.parse(el.textContent || "[]"); } catch (e) { data = []; }
    var byCode = {};
    data.forEach(function (d) { byCode[d.code] = d; });

    var svg = map.querySelector("svg.smap");
    var pts = Array.prototype.slice.call(map.querySelectorAll(".pt"));
    var listRows = document.querySelectorAll(".sl-row");
    var listBox = document.querySelector(".sector-list");
    var tableRows = document.querySelectorAll("table.grid-t tbody tr[data-code]");
    var fullTable = document.querySelector(".t-sectors");
    var lastTableFilter;
    var selected = map.parentNode.querySelector(".sl-row.sel");
    var state = { cat: "all", metric: "r1", mode: "scatter", q: "",
                  code: selected ? selected.dataset.code : null };
    var inspector = document.getElementById("inspector");

    var labels = document.createElementNS("http://www.w3.org/2000/svg", "g");
    labels.setAttribute("class", "labels");
    if (svg) svg.appendChild(labels);
    var card = document.querySelector(".sector-map-card");
    var mobile = window.matchMedia("(max-width: 720px), (max-height: 500px) and (max-width: 1000px)");
    var btn = document.querySelector(".map-expand");

    function metricOf(p, k) {
      var v = p.getAttribute("data-" + k);
      return (v === "" || v === null) ? null : parseFloat(v);
    }

    function matchQ(code) {
      if (!state.q) return true;
      var d = byCode[code];
      var hay = ((d && d.name) || "") + " " + code;
      return hay.toLowerCase().indexOf(state.q) >= 0;
    }

    function apply() {
      pts.forEach(function (p) {
        var code = p.getAttribute("data-code");
        var show = (state.cat === "all" || p.getAttribute("data-cat") === state.cat)
                   && matchQ(code);
        p.style.display = show ? "" : "none";
        var v = metricOf(p, state.metric);
        if (v === null) { p.classList.remove("up", "down"); return; }
        p.classList.toggle("up", v >= 0);
        p.classList.toggle("down", v < 0);
        if (state.mode === "heat") {
          p.classList.add("heat");
          p.style.fillOpacity = Math.min(0.9, 0.2 + Math.abs(v) * 6).toFixed(2);
        } else {
          p.classList.remove("heat");
          p.style.fillOpacity = "";
        }
      });

      function filt(nodes) {
        var shown = 0, total = 0;
        Array.prototype.forEach.call(nodes, function (n) {
          var code = n.getAttribute("data-code");
          var d = byCode[code];
          var show = d && (state.cat === "all" || d.cat === state.cat) && matchQ(code);
          n.hidden = !show;
          total++;
          if (show) shown++;
        });
        return { shown: shown, total: total };
      }
      var r = filt(listRows);
      var tableFilter = state.cat + "|" + state.q;
      if (lastTableFilter !== tableFilter) {
        lastTableFilter = tableFilter;
        listBox.dispatchEvent(new Event("rows-filtered"));
        if (fullTable) {
          filt(tableRows);
          fullTable.dispatchEvent(new Event("rows-filtered"));
        }
      }
      var count = document.querySelector(".filter-count");
      var filtering = !!state.q || state.cat !== "all";
      if (count) count.textContent = filtering ? r.shown + " / " + r.total : "";
      var empty = document.querySelector(".filter-empty");
      if (empty) empty.hidden = r.shown !== 0;
      var visibleRows = Array.from(listRows).filter(function (row) { return !row.hidden; });
      var selectedRow = visibleRows.find(function (row) { return row.dataset.code === state.code; });
      var next = selectedRow || visibleRows[0];
      select(next ? next.dataset.code : null);

      drawLabels();
    }

    function drawLabels() {
      while (labels.firstChild) labels.removeChild(labels.firstChild);
      if (mobile.matches && card && !card.classList.contains("expanded")) return;
      var visible = pts.filter(function (p) { return p.style.display !== "none"; });
      visible.sort(function (a, b) {
        return Math.abs(metricOf(b, state.metric) || 0) -
               Math.abs(metricOf(a, state.metric) || 0);
      });
      var candidates = mobile.matches
        ? visible.filter(function (p) { return p.dataset.code === state.code; })
        : visible.slice(0, 8);
      candidates.forEach(function (p) {
        var d = byCode[p.getAttribute("data-code")];
        if (!d) return;
        var t = document.createElementNS("http://www.w3.org/2000/svg", "text");
        t.setAttribute("class", "plabel");
        var x = parseFloat(p.getAttribute("cx"));
        t.setAttribute("x", (x > 570 ? x - 8 : x + 8).toFixed(1));
        t.setAttribute("text-anchor", x > 570 ? "end" : "start");
        t.setAttribute("y", (parseFloat(p.getAttribute("cy")) + 14).toFixed(1));
        t.textContent = d.name;
        labels.appendChild(t);
      });
    }

    function setNum(id, v, cls) {
      var e = document.getElementById(id);
      if (e) { e.textContent = v; e.className = "num " + cls; }
    }
    function setText(id, v) {
      var e = document.getElementById(id);
      if (e) e.textContent = v;
    }

    function select(code, reveal) {
      state.code = code;
      if (reveal) listBox.dispatchEvent(new CustomEvent("reveal-row", { detail: code }));
      [pts, listRows, tableRows].forEach(function (nodes) {
        Array.prototype.forEach.call(nodes, function (n) {
          var active = n.getAttribute("data-code") === code;
          n.classList.toggle("sel", active);
          if (n.matches(".sl-row")) n.setAttribute("aria-pressed", String(active));
        });
      });
      var d = byCode[code];
      if (inspector) inspector.hidden = !d;
      if (!d) return;
      setText("ins-name", d.name);
      setText("ins-code", d.code);
      var st = document.getElementById("ins-stage");
      if (st) st.innerHTML = '<span class="badge ' + d.stage_cls + '">' + d.stage + "</span>";
      setNum("ins-r1", d.ret1, d.cls1);
      setNum("ins-r5", d.ret5, d.cls5);
      setNum("ins-r20", d.ret20, d.cls20);
      setText("ins-amt", d.amount);
      var sp = document.getElementById("ins-spark");
      if (sp) sp.innerHTML = d.spark || "";
      var lk = document.getElementById("ins-link");
      if (lk) lk.href = d.href;
      if (mobile.matches) drawLabels();
      if (reveal && inspector && window.matchMedia("(max-width: 760px)").matches) {
        inspector.focus({ preventScroll: true });
        inspector.scrollIntoView({ block: "start" });
      }
    }

    function bind(nodes) {
      Array.prototype.forEach.call(nodes, function (n) {
        n.addEventListener("click", function (e) {
          select(n.getAttribute("data-code"), true);
        });
      });
    }
    bind(pts);
    bind(listRows);
    Array.prototype.forEach.call(tableRows, function (tr) {
      tr.addEventListener("click", function (e) {
        if (e.target.closest("a")) return;
        select(tr.getAttribute("data-code"), true);
      });
    });

    // 工具栏
    var tb = document.querySelector(".map-toolbar");
    if (tb) {
      tb.addEventListener("click", function (e) {
        var b = e.target.closest("button.tb");
        if (!b) return;
        var key = b.dataset.cat !== undefined ? "cat"
                : b.dataset.metric !== undefined ? "metric"
                : b.dataset.mode !== undefined ? "mode" : null;
        if (!key || state[key] === b.dataset[key]) return;
        state[key] = b.dataset[key];
        Array.prototype.forEach.call(tb.querySelectorAll("button.tb"), function (x) {
          if (x.dataset[key] !== undefined) {
            x.classList.toggle("active", x === b);
            x.setAttribute("aria-pressed", String(x === b));
          }
        });
        apply();
      });
    }

    // 全屏放大
    if (card && btn) {
      function setExpanded(on) {
        card.classList.toggle("expanded", on);
        btn.setAttribute("aria-expanded", String(on));
        var label = on ? btn.dataset.closeLabel : btn.dataset.openLabel;
        btn.setAttribute("aria-label", label);
        btn.querySelector(".map-expand-icon").textContent = on ? "✕" : "⤢";
        btn.querySelector(".map-expand-text").textContent = label;
        document.body.classList.toggle("map-open", on);
        drawLabels();
        if (!on) btn.focus({ preventScroll: true });
      }
      btn.addEventListener("click", function () {
        setExpanded(!card.classList.contains("expanded"));
      });
      document.addEventListener("keydown", function (e) {
        if (e.key === "Escape" && card.classList.contains("expanded")) setExpanded(false);
      });
      if (mobile.addEventListener) mobile.addEventListener("change", drawLabels);
    }

    // 左栏排序（点列头）
    var head = document.querySelector(".sl-head");
    if (head && listBox) {
      var sortState = { key: null, asc: true };
      head.addEventListener("click", function (e) {
        var b = e.target.closest(".sl-sort");
        if (!b) return;
        var key = b.getAttribute("data-sort");
        sortState.asc = sortState.key === key ? !sortState.asc : true;
        sortState.key = key;
        Array.prototype.forEach.call(head.querySelectorAll(".sl-sort"), function (x) {
          var on = x === b;
          x.classList.toggle("active", on);
          var sm = x.querySelector(".sm");
          if (sm) sm.textContent = on ? (sortState.asc ? " ▲" : " ▼") : "";
        });
        var items = Array.prototype.slice.call(listBox.querySelectorAll(".sl-row"));
        items.sort(function (a, b2) {
          var da = byCode[a.getAttribute("data-code")] || {};
          var db = byCode[b2.getAttribute("data-code")] || {};
          if (key === "name") {
            var va = da.name || "", vb = db.name || "";
            return sortState.asc ? va.localeCompare(vb, "zh-Hans-CN")
                                 : vb.localeCompare(va, "zh-Hans-CN");
          }
          if (key === "stage") {
            var sa = da.stage || "", sb = db.stage || "";
            return sortState.asc ? sa.localeCompare(sb, "zh-Hans-CN")
                                 : sb.localeCompare(sa, "zh-Hans-CN");
          }
          var na = (da[key] === null || da[key] === undefined) ? -Infinity : da[key];
          var nb = (db[key] === null || db[key] === undefined) ? -Infinity : db[key];
          return sortState.asc ? na - nb : nb - na;
        });
        var fragment = document.createDocumentFragment();
        items.forEach(function (r) { fragment.appendChild(r); });
        listBox.appendChild(fragment);
        listBox.dispatchEvent(new Event("rows-filtered"));
      });
    }

    // 搜索框：同时过滤左栏与图谱圆点
    var searchInput = document.querySelector(".list-filter");
    if (searchInput) {
      var searchFrame = 0;
      searchInput.addEventListener("input", function () {
        if (searchFrame) cancelAnimationFrame(searchFrame);
        searchFrame = requestAnimationFrame(function () {
          searchFrame = 0;
          state.q = searchInput.value.trim().toLowerCase();
          apply();
        });
      });
    }

    apply();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
