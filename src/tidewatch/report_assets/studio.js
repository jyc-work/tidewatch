(function () {
  const get = (id) => document.getElementById(id);
  const day = get("day"), template = get("template"), theme = get("theme"), height = get("height");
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
  function frameSize() { preview.style.height = (Math.min(preview.clientWidth,1080) * Number(height.value) / 1080) + "px"; }
  function show() {
    const variant = current?.variants.find(v => v.template === template.value
      && v.theme === theme.value && v.height === Number(height.value));
    links.hidden = preview.hidden = !variant;
    if (!variant) {preview.removeAttribute("src"); return;}
    const base = day.value + "/" + current.revision + "/";
    get("preview-link").href = base + variant.html;
    get("download").href = base + variant.png;
    get("download").download = day.value + "-" + variant.png;
    preview.src = base + variant.html;
    frameSize();
    state.textContent = names[variant.status] + " · 生成 " + current.generated_at.slice(0,19).replace("T"," ");
    history.replaceState(null,"","?" + new URLSearchParams({date:day.value,template:template.value,
      theme:theme.value,height:height.value}));
  }
  async function select() {
    const token = ++request, key = day.value;
    const previous = template.value || initial.get("template");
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
      const list = get("jobs").querySelector("ul");
      for (const item of index.jobs.slice(0,30)) {
        const li = document.createElement("li");
        li.textContent = item.date + " · " + (jobs[item.status] || item.status);
        list.append(li);
      }
      get("jobs").hidden = !list.children.length;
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
  [template,theme,height].forEach(el=>el.addEventListener("change",show));
  new ResizeObserver(frameSize).observe(preview);
  boot();
})();
