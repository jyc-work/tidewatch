# 变更记录（CHANGELOG）

> **规则**：每次需求 / 修改都追加到本文件，**最新的一条放在最上面**。
> 每条包含：需求 → 改动 → 涉及文件 → 验证。日期用北京时间（项目快照日）。

---

## 2026-11-30 · 移动端复盘密度与可读性

- 单行可横滑导航、数字列留白、窄屏取消覆盖式固定首列、滚动边缘提示。
- 手机默认板块列表，散点图显式全屏展开；移动端仅标注选中板块，保留桌面图谱和筛选联动。
- 连板梯队紧凑横条，点击筛选涨停池并可与文字搜索组合；再次点击或全部板数恢复。
- 席位简称只改变移动端展示，详情与搜索保留全称；其他类型降权，个股空态入口改为按钮。

---

## 2026-11-30 · 修复资源缓存和页面交互开销

- CSS/JS 使用 SHA-256 内容指纹文件名，保留旧 URL 兼容；各模板仅加载所需脚本。
- 保持 NAS Docker 挂载目录 inode，先发布资源再逐文件原子替换页面，保留旧指纹资源，避免清空站点造成短时 404。不是整站事务切换。
- 手机导航适配可选第五入口，图谱优先展示；排序只解析每行一次，批量移动 DOM，搜索按帧合并。
- 补充资源指纹、按页脚本和发布兼容测试；gzip 配置需要部署端启用。NAS 实际延迟尚待测量。

---

## 2026-11-29 · 将蓝色选中高亮改为红色

- `src/tidewatch/render/assets/style.css` 沿用 TGB Scraper 本地红版暗色主题的强调色和底色，替换图谱工具栏、板块列表、排序及桌面导航原有的蓝色选中提示。
- 43 项测试通过，使用 2026-09-30 快照构建中英双语静态站，共 1,550 页。浏览器核对桌面和窄屏的选中、未选中、悬停、焦点及禁用样式。

## 2026-11-29 · 修复板块联动与空数据反馈

- 板块覆盖数按当日快照计算。筛选会同步所选板块、详情和结果数量。
- 小屏点选板块后定位到详情。雷达无匹配时收起空表，个股快照缺失时提供席位动向入口。
- 为板块按钮标注选中状态，筛选数量可由读屏软件播报。
- 增加 NAS nginx 压缩配置，减少板块页传输体积。

## 2026-11-29 · 修复历史图表和发布校验

- 板块与个股的 K 线和迷你走势图只读取快照日期及以前的行情，跨日期渲染分别缓存。
- 目标日缺少板块快照时拒绝发布。渲染目录与线上 `dist` 重叠时，在写入前拒绝执行。
- 涉及 `cli.py`、`render/builder.py` 和 `tests/test_render.py`。43 项离线测试通过。

## 2026-11-28 · 合并 NAS 观潮功能并适配手机

- 保留板块图谱联动、搜索、个股趋势与席位证据。
- 手机导航采用独立一行。宽表在表内滚动，板块名称及当日、5 日、20 日涨跌幅优先显示。
- 合并前排除运行产物和 Syncthing 冲突副本。离线测试覆盖渲染、发布守门及原有计算流程。

---

## 2026-10-05 · 左栏 18 行 + 图谱恢复高度
**反馈**
- 左栏显示太多，18 行即可
- 「怎么图变小了」

**改动**
- `.sector-list` `max-height` calc(100vh-300px) → **560px**（约 18 行）
- `.sector-map svg` `max-height` min(56vh,480px) → **560px**（与左栏齐平，图不再偏小）

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 左栏显示更多行
**需求**
- 左侧表格在界面显示更多行数

**改动**
- `.sector-list` `max-height` 520px → **calc(100vh - 300px)**（随视口高度）
- `.sl-row` padding 8px → 5px（行距收紧）

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 图谱更紧凑
**需求**
- 板块图谱中间的图再紧凑些

**改动**
- 四象限 SVG `viewBox` 640×520 → **760×440**（更扁）
- `max-height` `calc(100vh - 220px)` → **min(56vh, 480px)**

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 个股详情紧凑化 + 搜索移到左栏
**需求**
- 个股展示尽量不要下滑
- 搜索换个位置（对齐 OpenBit）

**改动**
- 个股详情：行情 + 估值两卡合并为一个 **7 指标 KPI 行**（`.kpis`）
- K 线 `max-height: calc(100vh - 340px)`（一屏内）
- 搜索框从页面顶部移到**左栏列表顶部**（`.sector-list-col`），符合 OpenBit `wb-list` 形态

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 左栏列宽 + 图谱高度适配
**反馈**
- 左侧表头/名称看不到
- 需要下滑才能看全

**根因**
- 左栏仅 280px：扣掉内边距/间距 + 三个固定列（58+58+78）后，名称列只剩 ~38px
- 图谱 SVG 宽度拉满后按 640:520 比例算高度接近 1000px，超出一屏

**改动**
- 左栏 280px → **340px**；列宽 52/52/72，gap 6（名称列约 100px）
- 图谱 `max-height: calc(100vh - 220px)`（全屏时取消限制）

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 自绘暗色 K 线（替掉新浪白底图）
**需求**
- 同意用 kline 表数据自绘暗色 SVG 走势

**改动**
- `builder._kline_svg`：用 `kline` 表 OHLC 画**暗色蜡烛图**（红涨绿跌）+ 右侧价格刻度
- **个股详情页 + 板块详情页**均接入；移除新浪 `<img>` 与 `trend.js` 周期切换
- CSS `.kline`（up/down/axis）；i18n `sectors/stocks.detail.no_kline`
- 测试 `test_render_perf` 断言更新（`trend-img` → 走势区块）

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 走势图暗色适配 + 成分股占位文案
**反馈**
- 股票走势图是白底，与暗色界面不融洽
- 板块成分股未接入（P1）

**改动**
- `.trend-img` 去掉白底，加 `filter: invert(1) hue-rotate(180deg)`（新流图白底黑字 → 深底浅字，红涨绿跌近似保留）
- 成分股占位文案改为「数据源受限，恢复后补充」；东财复测**仍限流**

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 铺满 + 左栏对齐 / 表头样式修正
**反馈**
- 「没有铺满界面，还是之前的大小」
- 「左侧表头与界面风格不符」

**改动**
- 板块页 `--content` 改 `calc(100vw - 48px)`（真正铺满）；全屏 `expanded` 去掉左右大留白
- 左栏 `.sl-row / .sl-head` 由 `auto` 列改**固定列** `1fr 58px 58px 78px`（之前每行 auto 按内容算宽，导致行与表头对不齐）
- `.sl-sort` 加 `font-weight: 600`，与全站 `table th` 一致；badge 缩小适配

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 左栏排序 + 大表折叠回归
**需求**
- 给左栏加排序（点列头）
- 把大表做成可折叠区块（默认收起）

**改动**
- 左栏加 `.sl-head` 列头（名称 / 当日 / 20日 / 阶段），`map.js` 点列头排序、升降切换（▲▼）
- 完整大表**回归**，包在 `<details class="full-table">`（默认收起）；展开后表头排序仍由 `sort.js` 负责
- CSS `.sl-head/.sl-sort/.full-table`；i18n `sectors.full_table`

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 板块页对齐 OpenBit：移除下方大表
**反馈**
- 「OpenBit 板块下面没有表格」→ 去掉下方完整表格

**改动**
- 移除板块页下方完整表格，只保留三栏工作台（左栏就是列表）
- 左栏条目由 `<button>` 改 `<a href=".../sectors/code/">`（可直接打开 + SEO 链接）
- `filter.js` 改为过滤左栏 `.sl-row`；`map.js` 对链接点击 `preventDefault` 只联动

**取舍**（已告知）
- 失去表内点击排序 / 全字段；左栏只展示 名称 / 当日 / 20日 / 阶段，其余看 Inspector

**验证**：188 左栏链接；39 单测；1550 页已部署

---

## 2026-10-05 · 板块图谱放大（仅板块页）
**反馈**
- 板块图谱排版偏小，想缩放整个界面

**改动**
- **撤销全局 `--content` 改动**，改为**仅板块页**放宽：`main.page-sectors { --content: min(1420px, 100vw-48px) }`（其他页仍 1180）
- 三栏改 `280px / 1fr / 300px`，图谱获得更多横向空间
- 图谱卡片右上角加「⤢」**全屏放大**（再点或 Esc 关闭）

**验证**：全局 content 仍 1180；sectors 页 class=`page-sectors`；39 单测；1550 页已部署

---

## 2026-10-05 · 图谱工具栏 + 标签 + 热力图（C）
**需求**
- 成分管道阻塞期间，先做无数据依赖的筛选工具栏 / 标签 / 热力图

**改动**
- 工具栏（`data-*` 驱动）：类型（全部/行业/概念）、周期（1日/5日/20日）、模式（散点/热力）
- `_sector_data` 加 `category`；SVG 圆点加 `data-cat / data-r1 / data-r5 / data-r20 / data-amt`
- `map.js`：`state + apply()`——筛选同时作用于圆点 / 左栏 / 全表；周期切换着色；热力模式按幅度调不透明度；给 |metric| Top8 板块加文字标签
- CSS 工具栏 + `.plabel` + `.pt.heat`；i18n `tb_*`

**验证**：39 单测；1550 页已部署

---

## 2026-10-05 · 成分股数据源探测（Inspector V2 前置）
**目的**
- 为 `sector_member` 管道确认可用、可溯源的成分股数据源

**探测结论**
- 同花顺板块成分：`q.10jqka.com.cn/thshy/detail/...` AJAX 返回 **401**，普通页为 JS 渲染；需 hexin-v 反爬 token —— **不可直接抓**
- 东财板块成分：接口明确（`push2.eastmoney.com/api/qt/clist/get?fs=b:BKxxxx`），但 push2 **当前限流返回空**；且需 `881xxx ↔ BKxxxx` 映射
- 新浪行业分类：`vip.stock.finance.sina.com.cn/q/view/newSinaHy.php` **可用**（如 `new_blhy,玻璃行业`），但代码体系与同花顺不同

**结论**：成分管道的前置（稳定数据源 + 板块代码映射）**尚未满足**。
在解决前不能做 Inspector V2，仍然不做板块—席位伪关联。

---

## 2026-10-05 · 板块三栏工作台 + Inspector V1
**需求**
- 右栏详情面板 + 三栏 Grid（第一版不接成分股/席位）

**改动**
- `sector-workbench`：左精简列表（名称/当日/20日/阶段）+ 中 SVG 图谱 + 右 Inspector
- Inspector V1：名称、代码、阶段、1/5/20 日、成交额、sparkline、详情入口（全部来自 `sector_daily`，零归因）
- `builder._sector_data`：一份数据同时驱动 左栏 / SVG / Inspector / 内联 JSON
- 内联 JSON（`#sector-data`）+ 默认板块 SSR；`map.js` 只切选中与右栏内容（不请求、不从表格文字反解析）
- 三处共享 `data-code`：图谱圆点 / 左栏行 / 下方全表行，点任一处都联动
- 下方保留原九列全表（排序/搜索/SEO 不丢）
- 修复：`sectors.detail` 重复 YAML key（open 并入原 detail）

**未做（等 `sector_member` 有数据）**：Inspector V2 成分股 / 相关席位

**验证**：188 圆点 + 188 左栏行 + JSON 188；39 单测；1550 页已部署

---

## 2026-10-05 · 板块四象限图谱（复刻 OpenBit）
**需求**
- 复刻 openbit `/market/sectors` 的四象限 SVG 图谱

**改动**
- `builder._sector_map`：SSR 内联 SVG。象限 = 20日 × 5日动量；象限内按排名铺点；圆点大小=成交额；颜色=当日涨跌（红涨绿跌）
- `sectors.html`：表格上方插入图谱卡片；每行加 `data-code`
- `assets/map.js`：点圆点 → 高亮并滚动到表格行
- CSS `.smap`（qbox/pt/qlabel）；i18n `sectors.map_title/map_hint`

**与 OpenBit 差异**
- 静态站无 `/api/graph`，数据在构建时算好并 SSR 成 SVG；渲染后只用原生 JS 做联动

**验证**：188 圆点 + 4 象限 + 188 行联动；39 单测；1550 页已部署

---

## 2026-10-05 · K 线历史管道 + sparkline（列表页迷你走势）
**需求**
- 补 K 线历史管道，实现真正的 sparkline

**改动**
- 新增 `kline` 表（symbol, trade_date, OHLCV）+ `upsert_kline / recent_closes / count_kline`
- 新增 `pipeline/kline.py`：sector 用同花顺，stock 用**新浪**（东财 `push2his` 限流，回退东财）；**每标的一个事务**（避免超时全回滚）
- 新增 `datasource/sina.py`（标准 JSON、无限流）；`EastmoneySource.stock_kline`；CLI `run --stage kline --kline-days --kline-limit`
- 抓取：板块 188/188、个股 102 只，共 17,192 行
- `builder.py::_spark_svg`：内联 SVG 迷你走势（红涨绿跌，`--up/--down`）
- `sectors/stocks` 列表新增「走势」列（`data-nosort`，不参与排序）

**验证**：39 单测通过；板块 188 / 个股 101 个 sparkline；1550 页已部署

---

## 2026-10-05 · 前端 P5（页面内筛选 + 响应式）
**需求**：继续（执行 P5）

**改动**
- 新增 `assets/filter.js`（零依赖）：列表页搜索框按名称/代码实时过滤行，显示「匹配/总数」，"/" 快捷聚焦
- `sectors/people/stocks/radar` 加 `.list-toolbar` + `.list-filter`；`base.html` 引入 filter.js
- CSS：`.list-toolbar/.list-filter`；响应式（≤720px 顶栏换行、隐 tagline、字号收敛、KPI/卡片适配）
- i18n 新增 `ui.filter`

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 前端 P4（个股走势周期切换）
**需求**：继续（执行 P4）

**改动**
- 新增 `assets/trend.js`（零依赖）：个股详情页走势图支持 **分时 / 日K / 周K / 月K** 切换
- `stock.html`：走势标题行加 tab，`#trend-img` 带 `data-market/data-code`，并引入 trend.js
- i18n `stocks.detail.t_min/t_daily/t_weekly/t_monthly`；CSS `.trend-tabs/.trend-tab`
- 数据源仍为新浪静态图（无跨域、无需接口）

**说明 / 未做**
- sparkline（列表页迷你走势）**暂缓**：DB 只有单日快照，无多日历史；需先补板块/个股 K 线管道

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 首页看板配色修正
**反馈**
- 「A 股市场图谱」除了板块强弱四段，其他颜色怪怪的

**原因**
- 默认条形用了亮靖蓝（`--accent`），除强弱四段外满屏蓝，语义不明、很跳

**改动**
- 默认条形改**中性灰**（`--muted`）
- 语义项才上色：资金雷达分布 `up` 红 / `break` 琉珀 / `down` 绿，`strong` 中性
- 成交额类保持中性条 + 数值红绿
- 强调色回归交互用途（链接/选中/排序），不再铺满图表

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 前端 P3（eyebrow + section-heading + 看板重排）
**需求**：继续（执行 P3）

**改动**
- 各页顶部加 `.eyebrow` 栏目 kicker（等宽 + 大写 + 宽字距，中英双语）
- 新增 `.section-heading`（标题靠左 / 操作靠右）；首页看板三个 card 的「查看全部」移到标题行
- i18n 新增 `eyebrow.*`

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 前端 P2（数据表 grid 化）
**需求**：继续（执行 P2）

**改动**
- 数据列表改用 grid 行：**保留 `<table>` 语义**（`sort.js` 不变），仅用 CSS `display:block` + `tr{display:grid}` 实现列对齐 / hover / 整行可点 / 首列 ellipsis
- 模板加 `grid-t` + 按表列模板：`t-sectors` / `t-stocks` / `t-people` / `t-radar` / `t-radar-up` / `t-personstocks`
- key-value 表（证据等）不带 `grid-t`，保持原样；窄屏改为横向滚动

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 前端 P1（design token + 排版/间距 + 毛玻璃顶栏）
**需求**
- 执行前端设计文档 P1
- 强调：中国股市是**红涨绿跌**
- UI 强调色**不能和 OpenBit 一样**

**改动**
- `style.css` 重写：完整 design token（底/面/发丝线/文字/语义色/字号 13 档/间距 8 档/圆角 3 档）
- 顶栏改毛玻璃（`backdrop-filter: blur(18px) saturate(1.4)`），导航 active 加下划线
- 新增 `.eyebrow` 等基础；正文改 `Inter + PingFang`，数字全 `tabular-nums`
- **强调色改用靖蓝 `#4f8cff`**（不用 OpenBit 柠檬绿）
- **严格 A 股红涨绿跌**：`--up:#f6465d`（红）/ `--down:#2ebd85`（绿），CSS 注释与文档均写明不可颠倒
- `docs/frontend-design.md` 同步 token 与注记

**验证**：CSS 无 lime 残留；1550 页已部署

---

## 2026-10-05 · 前端设计文档（对标 OpenBit）
**需求**
- 前端太简陋，和 OpenBit 不像；分析其前端设计并写设计文档

**分析**
- 直接 `curl` `/market/sectors` 拿到的是 SEO 兜底页（`article.seo-hub`），主体是 JS 图谱子应用
- 从 `styles.css`（~12,700 行）提炼出宿主设计体系

**改动**
- 新增 `docs/frontend-design.md`：OpenBit 色彩/排版/间距 token、组件（eyebrow/button/grid 数据行/chip/玻璃顶栏）、设计原则、tidewatch 差距与分阶段落地计划（P1–P5）

**结论**：差距在「无 token 体系 + `<table>` + 单色卡片」，非颜色花巧

---

## 2026-10-05 · 首页数据看板 + 席位证据区完善
**需求**
- 落地「数据看板」方向
- 席位详情「证据 / 身份 / 置信度 / activity」这块怎么完善？

**改动**
- 首页 `/` 改为数据看板：KPI（板块/涨停/炸板/跌停/强势）、板块强弱四段、资金雷达分布、连板梯队、板块成交额 Top、席位买入 Top、个股成交额 Top（零依赖 CSS 条形图）
- `builder.py::_dashboard`；`index.html` 重写；`style.css` 加看板样式；i18n `index.dash.*`
- 证据区：由「原始值直出」改为**带释义的证据口径表**（出现证据/身份/分类方法/置信度/实测窗口/别名来源），补 `classification_method`、`stats.window`、`alias_source`
- 无社区映射的席位：证据区隐藏

**验证**：39 单测通过；1550 页已部署

---

## 2026-10-05 · 个股研究数据回填（东财限流恢复）
**需求**
- 个股研究页显示「暂无数据」

**原因**
- `stocks` 管道此前两次被东财限流（`RemoteDisconnected`），`stock_daily` 为空

**改动**
- 重跑 `tidewatch run --stage stocks --date 2026-09-30 --force`（受限模式 Top 800）
- `stock_daily` 写入 800 行

**结果**：stocks 列表 / 详情有数据；页面 996 → **1550**，已部署

---

## 2026-10-05 · 股票名称兜底 + 席位证据区优化
**需求**
- 相关个股名称显示为数字（如 301513），是不是股票？
- 席位详情「证据 / 身份 / 置信度 / activity / code」有什么用？

**改动**
- 新增 `scripts/fetch_stock_names.py`：从东财批量抓取名称 → `mapping/stock_names.yaml`（249 条）
- `builder.py::_all_stock_names` 读取 `stock_names.yaml` 兼底（当日 `stock_daily`/`limit_up` 优先）
- `person.html`：证据表仅在有映射（confidence/identity/activity）时显示；`code` 移到副标题
- 核实：301513=尚水智能、688185=康希诺，均为正常股票（此前只是名称缺失回退成代码）

**验证**：39 单测通过；10456967 页显示「尚水智能」，不再满屏 `-`；已部署 996 页

---

## 2026-10-05 · 线上部署（gh-pages）
**需求**
- 自己执行部署，然后打开站点

**改动**
- 实际仓库为 `jyc-work/tidewatch`（HTTPS），脚本默认 SSH `nomiga-ww/tidewatch` 不存在 → `scripts/deploy_pages.sh` 默认 remote 改为 `https://github.com/jyc-work/tidewatch.git`
- 推送 996 页到 `gh-pages`

**验证**：线上 `people/` 已生效（金融城南环路 = 散户、含拉萨团结路一部）

---

## 2026-10-05 · 席位相关个股：站内走势页
**需求**
- 席位动向「相关个股」显示名称，点击后能看走势（站内）

**改动**
- `builder.py::_stock_detail_rows`：详情页数据 = 成交额 Top N ∪ **全部席位相关个股**；即使当日无 `stock_daily` 快照也生成页面（指标从涨跌停池补，缺失显示 `-`）
- `builder.py::_lhb_stock_codes`：当日龙虎榜股票集合（替代逐股 `get_stock`）
- `stock.html`：内嵌新浪日 K（`image.sinajs.cn/newchart/daily/n/{market}{code}.gif`）+ `snapshot_missing` 提示
- `person.html`：相关个股显示名称，链接全部走站内 `/stocks/{code}/`

**结果**：页面 864 → **996**（66 只席位相关股 × 2 语言）

---

## 2026-10-05 · 渲染层查询缓存 + 性能测试
**需求**
- 实现后端「查询 / 渲染层」缓存（第 3 层，此前完全没有）
- 需要可复现的性能测试

**改动**
- `builder.py::_load_seat_meta` 用 `lru_cache`，key=(路径, mtime)，文件变更自动失效
- `i18n.py::I18n.flat` 改 `cached_property`（864 页不再重复展平文案）
- `builder.py::SiteBuilder._q(sql, params)`：构建内查询结果缓存，跨语言/跨页面复用
- `_person_stocks` 不再逐股 `get_stock`（原最多 239×30 次），改一次 `_lhb_stock_codes` + 一次 `_all_stock_names` 预加载
- `_rows` / `_people_rows` / `_radar_data` / `_stock_rows` / `_sector_scope` 全部走 `_q`
- 新增 `tests/test_render_perf.py`（4 用例，离线）

**验证**：`_q` 调用 493 → 唯一 SQL 248（命中 245）；39 单测通过

---

## 2026-10-05 · 游资交易风格联网调研 + 拉萨系修正
**需求**
- 游资席位的交易风格：联网查询并落到页面
- 「东方财富…拉萨团结路第一」不是标准散户吗？
- 「拉萨金融城南环路」怎么被标成量化了？

**改动**
- `scripts/research_seats.py`：DuckDuckGo/Google 被墙，改用 **360 搜索**；新增 `--engine so|bing|ddg`、`--cls hot_money`
- 抓取 24 个游资席位素材 → `data/seat_research/`
- `seats.yaml`：24 席位补 `style`；拉萨团结路第一/第二、东环路第二 `classification: hot_money → retail`
- `builder.py::classify_seat`：含「拉萨」**优先判 `retail`**（此前会被「上榜频繁+买卖均衡」规则误判成 `quant_like`）
- `builder.py`：`retail` 类给统一介绍/风格/标签（i18n 兜底）
- 文案补充：拉萨系 = 散户归集通道，**亦混有部分量化高频资金**

**联网佐证**：媒体称拉萨金融城南环路「散户与量化资金活跃聚集地」「拉萨天团包揽前三」

---

## 2026-10-05 · 席位动向体验 + 前端瘦身
**需求**
- 刷新时前端渲染慢
- 自然人这个席位不用写
- 相关个股显示名称、点击显示走势
- 席位动向表格点击数据跳转到席位信息

**改动**
- `people.html`：整行 `data-href`，仅首列保留 `<a>`
- `sort.js`：新增 `initRowLinks()` 事件委托（整行可点）
- `style.css`：`tr[data-href]` cursor/hover；移除 `a.cell` 填充
- `builder.py`：聚合席位时过滤 `自然人`；相关个股显示名称 + `has_page`/`trend_url`
- `person.html`：`style` / `retail-warn` 展示

**结果**：people 列表 HTML 137KB → 86KB（-37%），`<a>` 1439 → 244

---

## 2026-10-05 · 修复 base_path 被 Git Bash 路径转换
**问题**
- 在 Git Bash 下 `--base-path /tidewatch` 被 MSYS 转成 `/D:/software/Git/tidewatch`，
  导致 canonical / 所有站内链接变成 `https://jyc-work.github.io/D:/software/...`

**修复**
- 发布命令改用 `--base-path=tidewatch`（不带前导斜杠，builder 内部会补 `/`），
  或设置 `MSYS_NO_PATHCONV=1`

**验证**：canonical = `https://jyc-work.github.io/tidewatch/`，`D:/software` 残留 0

---

## 待办 / 后续需求
- [ ] 每次需求变更同步追加到本文件
- [x] 线上部署（2026-10-05 已完成 996 页）
- [x] 三栏工作台 / Inspector V1 / 精简列表 / 保留全表 / 内联 JSON + 默认 SSR（已落地）
- [ ] `sector_member` 管道（阻塞：需先建 `881xxx ↔ 东财 BKxxxx` 板块映射表 + 等东财 push2 限流恢复；2026-10-05 复测 push2 / 82.push2 / push2delay / push2his 仍**全空** → IP 限流中）
- [ ] Inspector V2：成分股 / 涨跌分布 / 相关龙虎榜席位（待 `sector_member` 有数据）
- [ ] 筛选工具栏 / 重点板块标签 / 热力图（无数据依赖，可先行）
