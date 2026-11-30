/* tidewatch · 列表页搜索（零依赖）
 * 过滤页内 table.grid-t 的行（席位 / 个股 / 雷达页）。
 * 板块工作台的搜索由 map.js 处理（同时过滤左栏与图谱圆点）。
 * 快捷键 "/" 聚焦。
 */
(function () {
  "use strict";

  function init() {
    var input = document.querySelector(".list-filter");
    if (!input) return;
    var count = document.querySelector(".filter-count");
    var tables = Array.prototype.slice.call(document.querySelectorAll("table.grid-t"));
    var empty = document.querySelector(".filter-empty");
    var searchText = new WeakMap();
    var frame = 0;

    function apply() {
      var q = input.value.trim().toLowerCase();
      var shown = 0, total = 0;
      document.querySelectorAll("[data-filter-pool]").forEach(function (pool) {
        pool.hidden = !!q;
      });
      tables.forEach(function (t) {
        var tb = t.tBodies[0];
        if (!tb) return;
        var matches = 0;
        Array.prototype.forEach.call(tb.rows, function (tr) {
          total++;
          if (!searchText.has(tr)) searchText.set(tr, tr.textContent.toLowerCase());
          var hit = !q || searchText.get(tr).indexOf(q) >= 0;
          if (tr.hidden === hit) tr.hidden = !hit;
          if (hit) { shown++; matches++; }
        });
        var group = t.closest("[data-filter-pool]") || t.closest(".table-scroll");
        if (group) group.hidden = !!q && matches === 0;
      });
      if (count) count.textContent = q ? shown + " / " + total : "";
      if (empty) empty.hidden = !q || shown !== 0;
    }

    if (!document.getElementById("sector-data")) input.addEventListener("input", function () {
      if (frame) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(function () { frame = 0; apply(); });
    });

    document.addEventListener("keydown", function (e) {
      if (e.key === "/" && document.activeElement !== input) {
        e.preventDefault();
        input.focus();
      }
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
