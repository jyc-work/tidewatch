/* tidewatch · 表格排序（无依赖，本地加载）
 *
 * 给所有 table.data 的表头加点击排序。
 * 解析规则：
 *   "-" / ""        -> 缺失值（始终排最后）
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
      if (!pa.text || !pb.text) return Number(!pa.text) - Number(!pb.text);
      // 数值列：数字优先；null 一律排最后
      if (pa.num !== null || pb.num !== null) {
        if (pa.num === null) return 1;
        if (pb.num === null) return -1;
        return asc ? pa.num - pb.num : pb.num - pa.num;
      }
      var r = pa.text.localeCompare(pb.text, document.documentElement.lang || "zh-CN");
      return asc ? r : -r;
    });
    var fragment = document.createDocumentFragment();
    rows.forEach(function (r) { fragment.appendChild(r.row); });
    tbody.appendChild(fragment);
  }

  function initPagination(root, pager, rowSelector) {
    if (!pager || !pager.hasAttribute("data-pagination")) return;
    var select = pager.querySelector("[data-page-select]");
    var sizeSelect = pager.querySelector("[data-page-size]");
    var previous = pager.querySelector('[data-page-step="-1"]');
    var next = pager.querySelector('[data-page-step="1"]');
    var range = pager.querySelector("[data-page-range]");
    var page = 1;

    function matchingRows() {
      return Array.from(root.querySelectorAll(rowSelector)).filter(function (row) { return !row.hidden; });
    }

    function render() {
      var size = Number(sizeSelect.value);
      var rows = matchingRows();
      var total = rows.length;
      var pages = Math.max(1, Math.ceil(total / size));
      page = Math.min(pages, Math.max(1, page));
      var start = (page - 1) * size;
      var end = Math.min(start + size, total);
      rows.forEach(function (row, index) {
        row.toggleAttribute("data-off-page", index < start || index >= end);
      });
      if (select.options.length !== pages) {
        select.replaceChildren();
        for (var n = 1; n <= pages; n++) {
          select.add(new Option(n + " / " + pages, n));
        }
      }
      select.value = page;
      select.disabled = pages === 1;
      previous.disabled = page === 1;
      next.disabled = page === pages;
      range.textContent = total ? pager.dataset.rangeText.replace("{first}", start + 1)
        .replace("{last}", end).replace("{total}", total) : pager.dataset.emptyText;
    }

    function showPage(number) {
      page = number;
      render();
      root.scrollTop = 0;
    }

    previous.addEventListener("click", function () { showPage(page - 1); });
    next.addEventListener("click", function () { showPage(page + 1); });
    select.addEventListener("change", function () { showPage(Number(select.value)); });
    sizeSelect.addEventListener("change", function () { showPage(1); });
    root.addEventListener("rows-filtered", function () { showPage(1); });
    root.addEventListener("rows-refresh-view", render);
    root.addEventListener("reveal-row", function (event) {
      var index = matchingRows().findIndex(function (row) { return row.dataset.code === event.detail; });
      var target = Math.floor(index / Number(sizeSelect.value)) + 1;
      if (target > 0 && target !== page) showPage(target);
    });
    pager.hidden = false;
    render();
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
    document.querySelectorAll("[data-page-list]").forEach(function (list) {
      initPagination(list, list.previousElementSibling, ".sl-row");
    });
    var tables = document.querySelectorAll("table.data");
    tables.forEach(function (table) {
      var headRow = table.tHead && table.tHead.rows[0];
      if (!headRow) return;
      var shell = table.closest(".table-shell");
      initPagination(table, shell && shell.nextElementSibling, ":scope > tbody > tr");
      var currentHeader = headRow.querySelector("[aria-sort]");
      table.addEventListener("rows-updated", function () {
        if (currentHeader) {
          sortTable(table, currentHeader.cellIndex, currentHeader.getAttribute("aria-sort") === "ascending");
        }
        table.dispatchEvent(new Event("rows-refresh-view"));
      });
      Array.prototype.forEach.call(headRow.cells, function (th, i) {
        if (th.hasAttribute("data-nosort")) return;
        var button = document.createElement("button");
        button.type = "button";
        button.className = "sort-button";
        button.append(...th.childNodes);
        th.appendChild(button);
        var mark = document.createElement("span");
        mark.className = "sort-mark";
        mark.setAttribute("aria-hidden", "true");
        if (th === currentHeader) mark.textContent = " ▼";
        button.appendChild(mark);
        th.addEventListener("click", function () {
          // 同一表内其它列清除标记
          Array.prototype.forEach.call(headRow.cells, function (o) {
            if (o !== th) {
              var m = o.querySelector(".sort-mark");
              if (m) m.textContent = "";
              o.removeAttribute("aria-sort");
            }
          });
          var asc = currentHeader !== th || th.getAttribute("aria-sort") !== "ascending";
          currentHeader = th;
          th.setAttribute("aria-sort", asc ? "ascending" : "descending");
          mark.textContent = asc ? " ▲" : " ▼";
          sortTable(table, i, asc);
          table.dispatchEvent(new Event("rows-filtered"));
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
