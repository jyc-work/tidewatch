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
    var ladder = "all";
    var seatType = "all";
    var seatButtons = Array.from(document.querySelectorAll("[data-seat-filter]"));
    var ladderButtons = Array.from(document.querySelectorAll("[data-ladder-filter]"));

    function apply() {
      var q = input.value.trim().toLowerCase();
      var shown = 0, total = 0;
      var ladderOn = ladder !== "all";
      var filtering = !!q || ladderOn || seatType !== "all";
      document.querySelectorAll("[data-filter-pool]").forEach(function (pool) {
        pool.hidden = filtering;
      });
      tables.forEach(function (t) {
        var tb = t.tBodies[0];
        if (!tb) return;
        var matches = 0;
        var group = t.closest("[data-filter-pool]") || t.closest(".table-shell");
        var eligible = !ladderOn || (group && group.dataset.filterPool === "up");
        Array.prototype.forEach.call(tb.rows, function (tr) {
          if (eligible) total++;
          if (!searchText.has(tr)) searchText.set(tr, (tr.textContent + " " + (tr.dataset.search || "")).toLowerCase());
          var hit = eligible && (!q || searchText.get(tr).indexOf(q) >= 0) &&
                    (!ladderOn || tr.dataset.ladder === ladder) &&
                    (seatType === "all" || tr.dataset.seatType === seatType);
          if (tr.hidden === hit) tr.hidden = !hit;
          if (hit) { shown++; matches++; }
        });
        if (group) group.hidden = filtering && matches === 0;
        t.dispatchEvent(new Event("rows-filtered"));
      });
      if (count) count.textContent = filtering ? shown + " / " + total : "";
      if (empty) empty.hidden = !filtering || shown !== 0;
    }

    seatButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        seatType = btn.dataset.seatFilter;
        seatButtons.forEach(function (other) {
          other.setAttribute("aria-pressed", String(other.dataset.seatFilter === seatType));
        });
        apply();
      });
    });
    var seatDate = document.querySelector("[data-seat-date]");
    if (seatDate) seatDate.addEventListener("change", function () {
      location.assign(seatDate.value);
    });

    ladderButtons.forEach(function (btn) {
      btn.addEventListener("click", function () {
        var value = btn.dataset.ladderFilter;
        ladder = value === ladder ? "all" : value;
        ladderButtons.forEach(function (b) {
          b.setAttribute("aria-pressed", String(b.dataset.ladderFilter === ladder));
        });
        apply();
        if (ladder !== "all") {
          var result = document.getElementById("radar-up");
          if (result && !result.hidden) {
            var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
            result.scrollIntoView({block: "start", behavior: reduceMotion ? "instant" : "smooth"});
          }
        }
      });
    });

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
