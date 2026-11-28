# tidewatch 前端设计文档（对标 OpenBit）

> 版本：v0.1（2026-10-05）
> 参考站：`https://openbit.trade/market/sectors`（含 `styles.css`，约 12,700 行）
> 结论先行：tidewatch 当前只有「能看」的样式，缺的是 **token 体系 + 数据可视化组件**。
> 本文件定义改造标准，后续所有 UI 改动以本文件为准。

---

## 0. 背景与目标

- tidewatch 产品形态对标 OpenBit（DESIGN §1），但前端目前只有约 5 KB 手写 CSS：
  固定 15px 正文、`<table>` 表格、单色卡片。
- OpenBit 的观感来自三件事，而不是"更花哨"：
  1. **统一的 design token**（字号从 67 种收敛到 13 种、字距 26→4、圆角 15→3）
  2. **Grid 化的数据行**（不是 `<table>`，每行是可点、可 hover 的网格）
  3. **克制的单一强调色**（柠檬绿 `#c9ff43`）+ 严格的对比度/层级
- 目标：把 tidewatch 从"能看"提升到"专业数据终端"的观感。

> 注：OpenBit 的 `/market/sectors` 主体是 **JS 图谱子应用**（直接 `curl` 只能拿到
> SEO 兜底页 `article.seo-hub`），其真实样式在 `styles.css` 与子应用自身 CSS 中。
> 本文件提炼的是可复用的宿主设计体系，不复制其业务内容。

---

## 1. OpenBit 前端拆解（实测）

### 1.1 页面骨架

```
body
├─ header.site-header        sticky, 70px, 三列 grid, 毛玻璃
│   ├─ .brand (lockup)       品牌横版锁定
│   ├─ nav.main-nav          居中导航
│   └─ .header-actions       搜索 / 语言 / 账户
├─ main#app
│   └─ article.seo-hub       内容宽度 --content
└─ footer / dialogs
```

- `--content: min(1180px, calc(100vw - 48px))`
- `--header-height: 70px`
- 顶级区块用 `--band-pad: clamp(56px, 4vw + 40px, 96px)` 做上下留白。

### 1.2 色彩系统

| token | 值 | 角色 |
|---|---|---|
| `--ink` / `--paper` | `#080a09` | 近黑背景 |
| `--surface` | `#0f1210` | 卡面 |
| `--surface-raised` | `#1e2320` | 抬升面（输入框、可点卡片） |
| `--line` | `#29302b` | 边框 |
| `--line-soft` | `rgba(241,244,238,.1)` | 发丝线（弱） |
| `--line-strong` | `rgba(241,244,238,.26)` | 发丝线（强） |
| `--text` | `#f1f4ee` | 正文 |
| `--text-2` | `rgba(241,244,238,.72)` | 次级正文 |
| `--muted` | `#8d9790` | 三级文字 |
| `--muted-light` | `#7d8680` | 注释/placeholder（过 AA） |
| `--lime` | `#c9ff43` | **唯一主强调色** |
| `--lime-dark` / `--lime-hover` | `#87b300` / `#d9ff74` | 描边/悬停 |
| `--coral` / `--coral-text` | `#ff705d` / `#ff8f82` | 跌 / 警示 |
| `--aqua` / `--moss` | `#8ede72` / `#4f9a52` | 涨 / 正反馈 |
| `--amber` / `--amber-text` | `#f6b84a` / `#f5bf4f` | 中性警示 |

> 注：OpenBit 的主强调色是柠檬绿 `#c9ff43`；tidewatch **不照抄**，
> 改用靖蓝 `#4f8cff`（见 §3.1），与红涨/绿跌/琉珀都拉得开。

**语义色**（比裸色值更重要）：`bullish`（绿底 + 绿字）/ `bearish`（红底 + 红字）/
`neutral` / `mixed`，用于表达方向与状态，而不是直接写红绿。

> 对比度纪律：`--muted-light` 的取值是**按最亮的底**（弹层 `#191e1b`）定的，
> 保证 4.50:1 达标；抬升面 `--surface-raised` 与卡面有 ΔL*≈4.3 的**可见台阶**。

### 1.3 排版刻度

- 字体：`Inter, "SF Pro Display", "PingFang SC", "Microsoft YaHei"`；数字用 `--font-mono`。
- 字号 **13 档**（9 固定 + 4 流式）：

| token | 值 | 用途 |
|---|---|---|
| `--fs-2xs` | 10px | 微标注 / 图例 |
| `--fs-xs` | 11px | kicker / 表头 / chip |
| `--fs-sm` | 12.5px | 表格单元格 / 说明 |
| `--fs-md` | 14px | 正文 / 按钮 |
| `--fs-lg` | 16px | lede / 输入框 |
| `--fs-xl` | 19px | 卡片标题 |
| `--fs-2xl` | 23px | 面板标题 / 中号数字 |
| `--fs-3xl` | 28px | 大号数据 |
| `--fs-4xl` | 34px | 特大数字 |
| `--fs-h2` | `clamp(23px,2.4vw,32px)` | section h2 |
| `--fs-hero` | `clamp(27px,3vw,42px)` | 页面 h1 |
| `--fs-display` | `clamp(36px,4.5vw,56px)` | 海报时刻 |
| `--fs-mega` | `clamp(52px,8vw,104px)` | 字标 / 代码巨号 |

- 行高 6 档：`.9 / 1.1 / 1.25 / 1.45 / 1.7 / 1.85`
- 字距 4 档：`.18em`(宽标签) / `.08em`(kicker) / `-.02em` / `-.03em`(大标题)

### 1.4 间距 / 圆角 / 发丝线

```
--sp-1..8: 4 8 12 16 24 32 48 64
--grid-gap:16  --col-gap: clamp(40px,5vw,64px)  --head-gap:32
--card-pad:24 / --card-pad-lg:32 / --card-pad-xl:48
--row-pad-sm:10 / --row-pad:14 / --row-pad-lg:22
--r-s:3  --r-m:6  --r-l:10     （999px 仅 pill/头像）
```

### 1.5 关键组件（可直接借鉴）

**① eyebrow / kicker** —— 小节标签，等宽 + 大写 + 宽字距：
```css
.eyebrow{
  color:var(--muted); font-family:var(--font-mono);
  font-size:var(--fs-xs); font-weight:700; letter-spacing:var(--track-wide);
  text-transform:uppercase; margin:0 0 var(--sp-3);
}
```

**② button** —— 46px 高、6px 圆角、800 字重：
```css
.button{ display:inline-flex; min-height:46px; align-items:center; gap:9px;
  padding:0 19px; border:1px solid var(--line-strong); border-radius:var(--r-m);
  font-size:var(--fs-md); font-weight:800;
  transition:transform 140ms ease, background 140ms ease, color 140ms ease; }
.button-primary{ background:var(--lime); border-color:var(--lime); color:var(--ink); }
.button-secondary{ background:transparent; color:var(--text); }
```

**③ section heading** —— 标题行：
```css
.section-heading{ display:flex; align-items:end; justify-content:space-between;
  gap:40px; margin-bottom:var(--head-gap); }
```

**④ 数据行 = grid（不是 table）** —— 这是"专业感"的核心：
```css
.radar-rrow{ display:grid; align-items:center; gap:14px; padding:11px 18px;
  grid-template-columns:200px 72px 72px 72px 72px 72px 100px 140px 1fr;
  border-bottom:1px solid var(--line); cursor:pointer; }
.ob-flow-row{ display:grid; align-items:center; gap:18px; padding:15px 4px;
  grid-template-columns:40px minmax(96px,168px) minmax(0,1fr) 148px;
  border-bottom:1px solid var(--line); transition:background .16s ease; }
```
> 用固定 `grid-template-columns` 让**列对齐**，行整体可点、hover 变色——
> 比 `<table>` 更易做响应式和"行内多信息块"。

**⑤ 状态 chip**：
```css
.bullish{ background:rgba(142,222,114,.15); color:var(--moss); }
.bearish{ background:rgba(255,112,93,.14); color:var(--coral-text); }
```

**⑥ 玻璃顶栏**：
```css
.site-header{ position:sticky; top:0; z-index:50;
  background:rgba(8,10,9,.94); border-bottom:1px solid rgba(241,244,238,.14); }
@supports ((backdrop-filter:blur(1px))){
  .site-header{ background:rgba(8,10,9,.8);
    backdrop-filter:blur(18px) saturate(1.4); }
}
```

### 1.6 设计原则（从源码注释提炼）

1. **Token 优先**：新增样式禁止魔法数，先想角色再取 token。
2. **层级要看得见**：抬升面必须与卡面有可见台阶（ΔL*），否则"哪里能点"只能靠边框。
3. **对比度达标**：说明性小字 ≥ 4.5:1，按最亮底取值。
4. **横向保险丝**：`overflow-x: clip`，页级横滚永远不是想要的。
5. **宿主定框架、子应用定内部**：用 `@layer reset, obmock` 管理优先级。

---

## 2. tidewatch 现状与差距

| 维度 | OpenBit | tidewatch 现状 | 差距 |
|---|---|---|---|
| 颜色 | 9 级底 + 语义色 | 5 个变量 + 裸红绿 | 缺抬升面/发丝线/语义色 |
| 强调色 | 柠檬绿 `#c9ff43` | 绿 `#4ade80` | 不够"数据终端" |
| 字号 | 13 档 + 流式 | 固定 15px | 无层级 |
| 间距 | 8 档 + band | 零散 px | 无韵律 |
| 圆角 | 3 档 | 1 档 8px | 偏大偏圆 |
| 表格 | grid 行 + hover/可点 | `<table>` | 观感硬、难做行内块 |
| 小标签 | eyebrow / chip 体系 | 无 | 缺 kicker |
| 顶栏 | 毛玻璃 + 搜索 + 语言 | 纯色 + 无搜索 | 缺 |
| 图表 | radar / flow / pulse | CSS 条形图 | 需升级 |

---

## 3. tidewatch 设计规范（v0.1 目标）

### 3.1 Tokens（直接替换现有 `:root`）

```css
:root{
  color-scheme: dark;
  /* 底 / 面 */
  --ink:#080a09; --paper:#080a09; --surface:#0f1210; --surface-raised:#1a1f1b;
  --line:#29302b; --line-soft:rgba(241,244,238,.1); --line-strong:rgba(241,244,238,.26);
  /* 文字 */
  --text:#f1f4ee; --text-2:rgba(241,244,238,.72); --muted:#8d9790; --muted-light:#7d8680;
  /* 强调（唯一主色 = 靖蓝 #4f8cff；刻意不用 OpenBit 的柠檬绿） */
  --accent:#4f8cff; --accent-dark:#2f6bd6; --accent-hover:#7aa8ff;
  --accent-soft:rgba(79,140,255,.14);
  /* 语义：A 股红涨绿跌（不可颠倒） */
  --up:#f6465d; --up-text:#ff7b8a; --up-soft:rgba(246,70,93,.14);
  --down:#2ebd85; --down-text:#4fd6a1; --down-soft:rgba(46,189,133,.14);
  --amber:#f6b84a; --amber-soft:rgba(246,184,74,.12);
  --blue:#5aa9e6; --violet:#a78bfa;
  /* 排版 */
  --font-sans:Inter,"SF Pro Display","PingFang SC","Microsoft YaHei",sans-serif;
  --font-mono:ui-monospace,"SF Mono",Menlo,Consolas,monospace;
  --fs-xs:11px; --fs-sm:12.5px; --fs-md:14px; --fs-lg:16px;
  --fs-xl:19px; --fs-2xl:23px; --fs-3xl:28px;
  --fs-h2:clamp(23px,2.4vw,32px); --fs-hero:clamp(27px,3vw,42px);
  --lh-tight:1.1; --lh-heading:1.25; --lh-snug:1.45; --lh-body:1.7;
  --track-wide:.18em; --track-label:.08em;
  /* 间距 / 圆角 */
  --sp-1:4px; --sp-2:8px; --sp-3:12px; --sp-4:16px; --sp-5:24px;
  --sp-6:32px; --sp-7:48px; --sp-8:64px;
  --grid-gap:16px; --head-gap:32px; --card-pad:24px;
  --band-pad:clamp(48px,4vw+32px,88px);
  --r-s:3px; --r-m:6px; --r-l:10px;
  --content:min(1180px, calc(100vw - 48px));
  --header-height:70px;
}
```

### 3.2 骨架

- `main{ width:var(--content); margin-inline:auto; padding:var(--sp-6) 0 var(--sp-8); }`
- 顶栏：三列 grid（品牌 / 居中导航 / 操作区）+ 毛玻璃（见 §1.5-⑥）。
- 每个页面：`h1` 用 `--fs-hero`，其下 `p` 用 `--text-2`，再 `--sp-6` 间距。

### 3.3 组件规范

| 组件 | 规范 |
|---|---|
| kicker | `.eyebrow`（等宽 + 大写 + `.18em`）用在每个 section 标题上方 |
| section 标题 | `.section-heading`（flex space-between），字号 `--fs-h2` |
| 数据行 | 弃用 `<table>`，改 `.data-row` grid；行可点、hover `--surface-raised` |
| 状态 | 用 `.tag-up/.tag-down/.tag-flat`（色底 15% + 语义文字） |
| 卡片 | `--surface` 底 + `--line` 边 + `--r-l` + `--card-pad` |
| 按钮 | 46px 高 + `--r-m` + 800 字重；主按钮用靖蓝 `--accent` |
| 数字 | 一律 `--font-mono` + `font-variant-numeric: tabular-nums` |

### 3.4 图表

- 保留现有零依赖原则；把 CSS 条形图升级为：
  - **sparkline**：内联 SVG（走势迷你图）
  - **分布条**：保留 CSS bar，但用语义色 + `--r-s`
  - **梯队/雷达**：grid 行 + 强度条（借鉴 `.radar-rrow`）

### 3.5 响应式 / 可访问性

- `--content` 自动收窄；`body{ overflow-x: clip }`。
- 表格在窄屏改为卡片堆叠（每行一卡）。
- 保持 `test_no_hardcoded_locale`：所有文案走 i18n。

---

## 4. 落地计划（分阶段）

| 阶段 | 内容 | 影响文件 | 验收 |
|---|---|---|---|
| P1 | 替换 `:root` token + 排版/间距体系；顶栏改毛玻璃 | `style.css`, `base.html` | 全站观感统一，无样式回归 |
| P2 | 数据表改 `.data-row` grid；加 hover/整行可点 | `people/sectors/stocks/radar.html` | 列对齐、窄屏堆叠 |
| P3 | 引入 `.eyebrow` / `.section-heading` / chip；首页看板重排 | `*.html`, `style.css` | 每页层级清晰 |
| P4 | SVG sparkline / 强度条；个股页走势内联化 | `builder.py`, `stock.html` | 图表零依赖、可读 |
| P5 | 搜索框（静态站可用页面内筛选）+ 响应式打磨 | `sort.js`, `style.css` | 移动端可用 |

## 5. 验收

- [ ] `:root` 不再有魔法数；所有颜色/字号/间距来自 token
- [ ] 无 `<table>` 数据表（至少徒手数据行页面完成迁移）
- [ ] 每个 section 有 eyebrow + heading，视觉层级一致
- [ ] 对比度：说明性小字在对应底色上 ≥ 4.5:1
- [ ] `overflow-x` 无整页横滚；320px 宽可用
- [ ] `python -m unittest discover -s tests` 全绿；`test_no_hardcoded_locale` 通过
