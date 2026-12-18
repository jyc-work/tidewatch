# 图报中心

打开观潮的 `/reports/`，选择交易日期、模板、风格和尺寸。网页预览和 PNG 来自同一份 HTML。图报保留数据日期、生成时间、来源和口径。

| 模板 | 输入 | 排序或口径 |
| --- | --- | --- |
| 游资龙虎榜 TOP20 | `lhb_record`、`seat`、席位映射及证券名称来源 | 按覆盖个股的去重游资席位数排序，再按披露记录数和代码排序 |
| 市场情绪日报 | 资金雷达收盘快照或同日收盘后的已验证归档 | 涨停、炸板、跌停池和最高板，另用上一交易日数据计算二板以上晋级率 |
| 热门题材排行榜 | `sector_daily`、`sector` | 当日概念涨跌幅 TOP20，同分比成交额。覆盖范围以当日已入库概念为准 |
| 涨停连板梯队 | 资金雷达归档的有时间戳收盘快照 | 按连板高度统计收盘封板家数，代表股按首封时间排序 |
| 游资席位资金动向 | `lhb_record`、`seat`、现有席位映射 | 按原始营业部代码聚合，按已披露买卖净额排序。社区别名独立标识 |

龙虎榜热度与净额使用不同排名。席位净额只反映龙虎榜披露范围。股票名称优先取当日披露和当日雷达，其次取当日及此前已归档的名称，再查证券字典。别名依据和股票名称来源保存在版本对应的输入快照。收盘快照缺失时可回退到同一交易日收盘后运行的 `em-pool-v2` 归档，要求日期、行数和来源校验通过。当前日或上一交易日数据无法验证时，图报标明对应缺项。跌停池与独立抽查的数量差异在图报口径中显示。

## 本地运行

```powershell
python -m pip install -e ".[reports]"
python -m playwright install chromium --only-shell
npm install --prefix data/report-runtime --ignore-scripts --no-audit --no-fund echarts@6.0.0
python -m tidewatch.report_studio --date 2026-12-07
python -m http.server 8090 --directory dist
```

本地预览在 `http://127.0.0.1:8090/reports/`。可以通过 `--database`、`--radar-history`、`--out`、`--archive` 指定受控样本环境。PNG 验证使用 Playwright 浏览器、浏览器字体和离线 ECharts，部署机须安装可用的中文字体，例如 Noto Sans CJK SC。

## NAS 部署

保留现有 Nginx 容器和其 `dist` 绑定挂载。图报生成在宿主机运行，Nginx 继续静态服务。用部署账号在项目根目录安装渲染依赖：

```sh
mkdir -p data/report-runtime
python3 -m pip install --target data/report-runtime/python playwright==1.60.0
npm install --prefix data/report-runtime --ignore-scripts --no-audit --no-fund echarts@6.0.0
env PYTHONPATH=data/report-runtime/python PLAYWRIGHT_BROWSERS_PATH="$PWD/data/report-runtime/browsers" \
  python3 -m playwright install chromium --only-shell
```

若该 NAS 已装由 Playwright 管理的 Firefox，可在 `config/report-runtime.local` 设定：

```sh
export TIDEWATCH_REPORT_BROWSER=firefox
export TIDEWATCH_REPORT_BROWSER_EXECUTABLE=/absolute/path/to/playwright/firefox/firefox
```

使用 NAS 的 GitHub 同步目录时，可在 `config/report-runtime.local` 将 `TIDEWATCH_REPORT_SOURCE_ROOT` 导出为 `/volume1/docker/Python_Proj/tidewatch-releases/github-main`。定时任务从该目录加载图报代码，继续使用原运行目录的行情数据、浏览器依赖和发布目录。

手动生成、更新和失败重试：

```sh
sh scripts/report_studio_nas.sh --date 2026-12-07
sh scripts/report_studio_nas.sh --date 2026-12-07 --force
sh scripts/report_studio_nas.sh --retry 2026-12-07
```

在 NAS 用户的现有 crontab 追加以下任务。时刻为北京时间，已有其他任务保持原样：

```cron
30 15 * * 1-5 cd /volume1/docker/Python_Proj/tidewatch && /bin/sh scripts/report_studio_nas.sh --auto >>logs/report-studio.log 2>&1
10 19 * * 1-5 cd /volume1/docker/Python_Proj/tidewatch && /bin/sh scripts/report_studio_nas.sh --auto >>logs/report-studio.log 2>&1
```

任务复用现有龙虎榜和概念板块管道，再读取 SQLite 和资金雷达收盘快照。概念采集使用现有概念列表的前 96 个作为候选，报告以当日已入库概念为范围。交易日 15:30 开始生成，页面显示实际生成时间。19:10 可重试失败，并在数据补齐后更新归档。已有同一输入版本时直接复用。若数据管道由其他任务统一调度，在本地配置中设置 `TIDEWATCH_REPORT_REFRESH_INPUTS=0`。

公开归档位于 `dist/reports/<交易日>/<版本>/`，当前版本由 `manifest.json` 指向。私有原始输入在 `data/reports/<交易日>/<版本>/inputs.json`。生成失败时保留上一次成功版本，网页「生成记录」能查看最近状态，详细错误查看 NAS 日志，在命令行执行重试。

## 验收

- [ ] 用至少两个交易日期切换预览，日期与图报页脚一致。
- [ ] 五种模板、两种风格、三种尺寸各有输出，每日共 30 张 PNG。
- [ ] 检查 1080×1920、1080×1440、1080×1080 图片的实际尺寸，预览中文无方框，长名称无表格挤压。
- [ ] 缺数模板在预览和图片中明确标识。选一笔席位记录，核对原始席位、别名依据和买卖净额。
- [ ] 强制重跑发布一个新版本，故障后仍可打开前一个成功版本。
- [ ] 日常观潮静态站重新发布后，历史图报和下载链接可用。
- [ ] 收盘后核对定时任务日志、生成日期和归档记录。

自动测试运行 `python -m pytest tests/test_report_studio.py -q`。PNG 测试需要项目的 ECharts 运行时、Playwright 浏览器以及 Pillow。
