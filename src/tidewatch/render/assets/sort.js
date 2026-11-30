/* tidewatch · 表格排序（无依赖，本地加载）
 *
 * 给所有 table.data 的表头加点击排序。
 * 解析规则：
 *   "-" / ""        -> 视为 -Infinity（始终排最后）
 *   "+1.23%" "1.2%" -> 数值
 *   "1,234.5"       -> 去掉千分位
 *   其他            -> 按文本比较（中文用 localeCompare）
 *
 * 表头带 data-nosort 的列不参与排序。
 */
(function () {
  "use strict";

  function parseCell(text) {
    var s = (text || "").trim();
    if (s === "" || s === "-" || s === "—") return { num: null, text: "" };
    var cleaned = s.replace(/,/g, "").replace(/%$/, "").replace(/^\+/, "");
    var n = parseFloat(cleaned);
    if (!isNaN(n) && /^[+\-]?[\d,]+(\.\d+)?%?$/.test(s)) {
      return { num: n, text: s };
    }
    return { num: null, text: s };
  }

  function sortTable(table, colIndex, asc) {
    var tbody = table.tBodies[0];
    if (!tbody) return;
    var rows = Array.from(tbody.rows, function (row) {
      var cell = row.cells[colIndex];
      return { row: row, value: parseCell(cell ? cell.textContent : "") };
    });
    rows.sort(function (a, b) {
      var pa = a.value, pb = b.value;
      // 数值列：数字优先；null 一律排最后
      if (pa.num !== null || pb.num !== null) {
        if (pa.num === null) return 1;
        if (pb.num === null) return -1;
        return asc ? pa.num - pb.num : pb.num - pa.num;
      }
      var r = pa.text.localeCompare(pb.text, "zh-Hans-CN");
      return asc ? r : -r;
    });
    var fragment = document.createDocumentFragment();
    rows.forEach(function (r) { fragment.appendChild(r.row); });
    tbody.appendChild(fragment);
  }

  function initRowLinks() {
    // 整行可点击（one delegated listener per table，比每格一个 <a> 省 DOM）
    document.querySelectorAll("table.rowlink").forEach(function (table) {
      table.addEventListener("click", function (e) {
        if (e.target.closest("a")) return;            // 单元格内链接优先
        var tr = e.target.closest("tbody tr[data-href]");
        if (tr) window.location.href = tr.getAttribute("data-href");
      });
    });
  }

  function initScrollHints() {
    document.querySelectorAll(".table-shell").forEach(function (shell) {
      var scroller = shell.querySelector(".table-scroll");
      if (!scroller) return;
      function update() {
        shell.classList.toggle("can-scroll-right",
          scroller.clientWidth > 0 && scroller.scrollWidth - scroller.clientWidth - scroller.scrollLeft > 2);
      }
      scroller.addEventListener("scroll", update, { passive: true });
      if (typeof ResizeObserver !== "undefined") {
        var observer = new ResizeObserver(update);
        observer.observe(scroller);
        var table = scroller.querySelector("table");
        if (table) observer.observe(table);
      } else window.addEventListener("resize", update);
      update();
    });
    var nav = document.querySelector("nav.main");
    var active = nav && nav.querySelector("a.active");
    if (active && nav.scrollWidth > nav.clientWidth) {
      nav.scrollLeft += active.getBoundingClientRect().left - nav.getBoundingClientRect().left;
    }
  }

  function init() {
    initRowLinks();
    initScrollHints();
    var tables = document.querySelectorAll("table.data");
    tables.forEach(function (table) {
      var headRow = table.tHead && table.tHead.rows[0];
      if (!headRow) return;
      Array.prototype.forEach.call(headRow.cells, function (th, i) {
        if (th.hasAttribute("data-nosort")) return;
        th.style.cursor = "pointer";
        th.title = "点击排序";
        var state = 0; // 0=未排, 1=升序, 2=降序
        var mark = document.createElement("span");
        mark.className = "sort-mark";
        mark.textContent = "";
        th.appendChild(mark);
        th.addEventListener("click", function () {
          // 同一表内其它列清除标记
          Array.prototype.forEach.call(headRow.cells, function (o) {
            if (o !== th) {
              var m = o.querySelector(".sort-mark");
              if (m) m.textContent = "";
              o.removeAttribute("data-dir");
            }
          });
          state = state === 1 ? 2 : 1;
          th.setAttribute("data-dir", state === 1 ? "asc" : "desc");
          mark.textContent = state === 1 ? " ▲" : " ▼";
          sortTable(table, i, state === 1);
        });
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
