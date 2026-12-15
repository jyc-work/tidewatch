# TW-LAB-001 · 连板高度与次日晋级及失败损失

后续设计见 [观潮条件收益研究与策略实验室](conditional-returns/README.md)。下文保留原实验的复跑与部署说明。

研究使用用户既有的 JoinQuant 冻结批次 `nboard_data_20261015_221008/nboard_data`。从八份「事件级」CSV 读取历史；每份文件名、行数、SHA-256 见 [协议](TW-LAB-001.protocol.json)。源文件不入 Git。唯一主比较固定为 4 板及以上对二板，另外描述各身位的晋级率和失败尾部。

## 本地复跑

在 TideWatch 根目录运行：

```powershell
$env:PYTHONPATH='src'
python -m tidewatch.research_lab --source 'C:/A_trade/QuantCodes/joinquant_strategies/data/nboard_data_20261015_221008/nboard_data'
python -m pytest -q
```

使用命令打印的结果目录打开 `index.html`。报告不需要外部脚本或行情接口。

## NAS 运行与回滚

源码与模板在现有 `src/tidewatch/`，协议放入 `docs/research/`，以部署账号在项目根目录运行：

```sh
umask 077
PYTHONPATH=src python3 -m tidewatch.research_lab --source data/research-input/nboard-20190101-20261015
```

源文件和生成产物位于 NAS Nginx 挂载目录之外。需要浏览 NAS 私有产物时，可用 SSH 下载，或用受控的本机目录打开 HTML。功能无定时服务和数据库迁移。回滚时撤回研究模块、模板和命令入口；既有归档目录可继续保留。全站发布器保护断板观察 JSON 的补丁可以单独回滚。

## 可交换的研究结果

产物包括 `protocol.json`、`manifest.json`、`sample.csv.gz`、`results.json`、`index.html`。清单记录来源文件、哈希、研究版本、计算文件与模板哈希、Git 基线及产物哈希。相同输入和代码得到相同研究版本。归档版本有损坏时拒绝静默复用。样本 CSV 含未评价记录，结果 JSON 含分组、年度、主比较和排除数。文件是 quant-lab 可核验的交换材料，进入其数据视图或封存准入需另行对齐字段及权限。
