(function () {
  const get = (id) => document.getElementById(id);
  const day = get("day"), template = get("template"), {theme, height} = document.querySelector("main form").elements;
  const state = get("state"), job = get("job"), preview = get("preview"), links = get("links");
  const dates = /^\d{4}-\d{2}-\d{2}$/;
  const names = {ready:"数据已齐",partial:"数据覆盖有缺口",missing:"数据缺失"};
  const jobs = {published:"已归档",failed:"生成失败",running:"生成中或上次任务中断"};
  let current, index, request = 0;
  const initial = new URLSearchParams(location.search);
  async function read(path) {
    const response = await fetch(path,{cache:"no-cache"});
    if (!response.ok) throw new Error("archive unavailable");
    return response.json();
  }
  function option(value, label) { return new Option(label, value); }
  const dialog = get("choices");
  const triggers = document.querySelectorAll(".picker button[data-source]");
  function syncPickers() {
    triggers.forEach(button => {
      const source = get(button.dataset.source);
      button.disabled = source.disabled;
      button.textContent = source.disabled ? "暂无数据" : source.selectedOptions[0].text;
      button.setAttribute("aria-label", button.previousElementSibling.textContent + " " + button.textContent);
    });
  }
  dialog.querySelector("button").onclick = () => dialog.close();
  dialog.onclick = e => { if (e.target === dialog) dialog.close(); };
  triggers.forEach(button => button.onclick = () => {
    const source = get(button.dataset.source);
    get("choice-title").textContent = button.previousElementSibling.textContent;
    const list = dialog.querySelector("section");
    list.replaceChildren(...Array.from(source.options, item => {
      const row = document.createElement("button");
      row.type = "button";
      row.textContent = item.text;
      row.setAttribute("aria-pressed", String(item.selected));
      row.onclick = () => {
        dialog.close();
        if (source.value === item.value) return;
        source.value = item.value;
        source.dispatchEvent(new Event("change"));
      };
      return row;
    }));
    dialog.showModal();
    list.querySelector('[aria-pressed="true"]').focus();
  });
  function show() {
    syncPickers();
    const variant = current?.variants.find(v => v.template === template.value
      && v.theme === theme.value && v.height === Number(height.value));
    links.hidden = preview.hidden = !variant;
    if (!variant) {
      preview.removeAttribute("src");
      if (current) state.textContent = "此组合暂无归档图报。";
      return;
    }
    const base = day.value + "/" + current.revision + "/";
    get("preview-link").href = base + variant.html + "?studio-preview=1";
    get("download").href = base + variant.png;
    get("download").download = day.value + "-" + variant.png;
    preview.height = variant.height;
    preview.alt = variant.title + " · " + day.value;
    preview.src = base + variant.png;
    state.textContent = names[variant.status] + " · 生成 " + current.generated_at.slice(0,19).replace("T"," ");
    history.replaceState(null,"","?" + new URLSearchParams({date:day.value,template:template.value,
      theme:theme.value,height:height.value}));
  }
  async function select() {
    const token = ++request, key = day.value;
    const previous = template.value || initial.get("template");
    template.disabled = true;
    current = null;
    show();
    const task = index.jobs.find(j => j.date === key);
    job.hidden = !task || task.status === "published";
    if (!job.hidden) job.textContent = "最近一次任务 · " + (jobs[task.status] || task.status);
    try {
      state.textContent = "正在读取图报…";
      const data = await read(key + "/manifest.json");
      if (token !== request) return;
      if (data.date !== key || !/^\d{8}T\d{6}-[0-9a-f]{8}$/.test(data.revision)) throw new Error();
      current = data;
      const choices = new Map(data.variants.map(v=>[v.template,v.title]));
      template.replaceChildren(...Array.from(choices,([value,label])=>option(value,label)));
      if (choices.has(previous)) template.value = previous;
      template.disabled = false;
      show();
    } catch (_) {
      if (token !== request) return;
      template.disabled = true;
      state.textContent = "此交易日暂无可预览图报。";
    }
  }
  async function boot() {
    try {
      index = await read("index.json");
      const days = [...new Set([...index.dates,...index.jobs.map(j=>j.date)])].filter(d=>dates.test(d)).sort().reverse();
      if (!days.length) {state.textContent = "暂无归档图报。"; return;}
      day.replaceChildren(...days.map(d=>option(d,d)));
      day.value = days.includes(initial.get("date")) ? initial.get("date") : index.dates[0] || days[0];
      day.disabled = false;
      if (["research","social"].includes(initial.get("theme"))) theme.value = initial.get("theme");
      if (["1920","1440","1080"].includes(initial.get("height"))) height.value = initial.get("height");
      await select();
    } catch (_) { state.textContent = "归档索引暂不可用，稍后刷新重试。"; }
  }
  day.addEventListener("change",select);
  [template,get("theme"),get("height")].forEach(el=>el.addEventListener("change",show));
  preview.onerror = () => {
    if (preview.hasAttribute("src")) state.textContent = "图片加载失败，请打开网页预览。";
  };
  boot();
})();
