# tidewatch（观潮）

A 股市场图谱：**板块 / 游资 / 资金雷达**。
每个交易日收盘后离线出数，生成静态页面发布到 CDN。

> 设计文档：[DESIGN.md](DESIGN.md)（v0.6，含全部决策与验收合同）
> 前端设计：[docs/frontend-design.md](docs/frontend-design.md)（对标 OpenBit）
> 全站优化：[架构、性能与复用方案](docs/TIDEWATCH_OPTIMIZATION.md) · [实测基线与实施验收](docs/TIDEWATCH_OPTIMIZATION_ACCEPTANCE.md)
> 变更记录：[CHANGELOG.md](CHANGELOG.md)（每次需求 / 修改都追加）

## 快速开始

```bash
# 依赖（NAS 已有 requests / pyyaml；jinja2 供 P1 渲染用）
python3 -m pip install --user -e .

# 跑板块管道（默认「最近一个已收盘的交易日」）
PYTHONPATH=src python3 -m tidewatch.cli run --stage sectors --date 2026-09-30

# 查看结果
PYTHONPATH=src python3 -m tidewatch.cli show --date 2026-09-30

# 离线模式（读 data/raw 缓存，不打网络）
PYTHONPATH=src python3 -m tidewatch.cli run --stage sectors --use-cache

# 指定板块 / 强制重跑
PYTHONPATH=src python3 -m tidewatch.cli run --stage sectors \
    --codes 881101,881121,881273 --force
```

## 测试

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -t . -v
```

13 个单测，**全部离线**（基于 `tests/fixtures/`），不需要网络。

## 目录

```text
src/tidewatch/
├── http.py              # 限速器（按域名串行 + 抖动 + 退避）+ 多域名 fallback + 原始留档
├── utils.py             # 日志 / 时区 / 配置
├── calendar.py          # A 股交易日历（含节假日表）
├── datasource/
│   ├── base.py          # 数据源抽象
│   └── ths.py           # 同花顺（P0 主力源）
├── compute/momentum.py  # 1/5/20 日收益 + 强弱四段
├── store/db.py          # SQLite：全表溯源 + 运行账本 + 原子写入
├── pipeline/sectors.py  # 板块管道：抓取 → 校验 → 计算 → 落库
└── cli.py               # tidewatch run / show
config/config.yaml       # 配置（路径 / 限速 / 域名 / 样本）
mapping/seats.yaml       # 游资席位映射（证据分层）
tests/fixtures/          # 离线样本
```

## 关键纪律

NAS 的 `config/tgb_archive_url.local` 可存放 Tailscale 上的淘股吧档案 HTTPS 地址，也可在构建时设定 `TIDEWATCH_TGB_ARCHIVE_URL`。设置后导航会显示档案入口。

复利笔记「关注实盘」位于「研究」，支持把已核对的报单和日历离线导入私有档案。可通过 `TIDEWATCH_FOLLOW_ARCHIVE_URL` 设置私有档案地址。操作见 [关注实盘](docs/follow-archive.md)。

需要在资金雷达展示盘中异动时，在构建环境设置 `TIDEWATCH_INTRADAY_DIR`，指向 `daily-review/intraday.py` 的事件输出目录（采集默认写入该项目的 `tmp/intraday`）。构建只读目标交易日的腾讯沪深观察记录，和观潮同日的收盘池对照。未设置目录或目标日没有记录时，页面不显示该区块。允许通过此目录进入静态发布的事件应仅包含可公开的观察名单。

涨停和炸板复盘字段沿用观潮现有的东财池接口与收盘任务。新版采集会保存首封、末封、封单额和炸板次数。旧快照在有同日缓存时可通过现有 `run --stage radar --date YYYY-MM-DD --force --use-cache` 补采；`--use-cache` 优先使用缓存，缺缓存时仍走原接口。

资金雷达的池列表可以分页。页面顶部区分交易日和入库时间。若存在同日独立跌停复核，结果会另行显示。
银行和半导体支持东财 F10 成分股参考名单。用现有环境执行 `run --stage members` 后构建页面可刷新两份名单；该命令获取当前参考名单，不接受历史日期。

NAS 可通过现有用户 cron 运行 `PYTHONPATH=src python3 -m tidewatch.radar_live`。采集在交易时段更新 `dist/radar/live.json`，静态页面每 30 秒读取。部署脚本应串行运行此任务；页面会隐藏不完整或过期的盘中结果。跌停复核只对新浪沪深跌幅榜候选与腾讯行情做核对。收盘后可用 `--close-now` 手动核对当日数据。

**限速是硬要求，不是优化**（DESIGN §4.7）：东财对高频请求会临时封 IP。
`http.py` 已实现按域名串行限速（默认 1s + 抖动）、指数退避、多域名轮换。
开发期请优先用 `--use-cache`，不要反复打数据源。

**所有数据带溯源**：`sector_daily` 落 `source_provider` / `calculation_method` /
`input_hash` / `algorithm_version`；每次运行写 `run_ledger`（含实际命中域名）。
不同口径不会拼成同一条曲线（DESIGN §6.4）。

## NAS 代码同步

NAS 使用 `tidewatch-github-sync.timer` 每五分钟检查 GitHub 的 `main` 分支。同步目录为 `/volume1/docker/Python_Proj/tidewatch-releases/github-main`。手机上提交到 `main`，或将 PR 合并到 `main` 后，NAS 会自动拉取。脚本要求同步目录干净，并且只接受快进更新。网站构建和发布继续走现有流程。

```bash
systemctl --user list-timers tidewatch-github-sync.timer
journalctl --user -u tidewatch-github-sync.service -n 20
```

重新安装时，先从 GitHub 克隆 `main` 到同步目录，再将 `scripts/nas_git_sync.sh` 安装为 `~/bin/tidewatch-nas-git-sync.sh`。将 `config/tidewatch-github-sync.service` 和 `config/tidewatch-github-sync.timer` 放入 `~/.config/systemd/user/`，执行 `systemctl --user daemon-reload` 和 `systemctl --user enable --now tidewatch-github-sync.timer`。NAS 用户需启用 linger，以便退出 SSH 或重启后继续运行。

## 当前状态

- ✅ P0 完成：板块管道跑通（Windows + NAS 双端验证）
- ⏳ P1：东财数据源 · 概念板块映射 · Jinja2 渲染 · 中英双语 · 发布守门
- ⛔ 公网发布：待数据授权确认 + ICP 备案（DESIGN §11.4 / §12.1）
