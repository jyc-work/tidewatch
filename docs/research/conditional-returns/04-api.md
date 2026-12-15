# 04　接口契约 ｜ v1 草案

拟议前缀 `/api/research/lab/v1`。JSON 使用 UTF-8，字段 snake_case。所有接口先校验私有身份和对象权限。示例 ID 均为占位，例子不代表线上调用。

| 方法与相对路径 | 责任 | 成功结果 |
|---|---|---|
| GET /catalog?snapshot_id=… | 获取模式、日期边界、字段、算子、单位、版本和禁用原因 | 200，字段含 id、type、offsets、operators、unit、enabled、reason |
| GET /coverage?field=…&snapshot_id=… | 返回按年和板序的总数、可用数、缺口区间与原因 | 200，含共同覆盖可选区间 |
| POST /hypotheses | 保存 title、source_ref、prediction、falsification | 201，返回 hypothesis_id |
| POST /preview | 接收实验配置，仅执行输入校验和样本预览 | 200，返回 snapshot_id、base_n、common_n、steps、warnings |
| POST /runs | 接收实验配置，必传 Idempotency-Key | 202，返回 run_id、revision_id、state、fingerprint、status_url |
| GET /runs?hypothesis_id=…&cursor=… | 实验库，按创建时间及 ID 倒序 | 200，items、next_cursor |
| GET /runs/{id} | 状态、起止时刻、数据版本、错误及报告链接 | 200，queued、running、succeeded、failed 或 cancelled |
| POST /runs/{id}/cancel | 取消本人排队或运行中任务，worker 在安全点退出 | 202，已终止任务返回当前状态 |
| GET /runs/{id}/result | 只读完整统计与限制 | 200，未就绪 409 |
| GET /runs/{id}/samples?cell=…&status=…&cursor=…&limit=10 | 查询命中或排除样本，游标绑定运行与筛选签名 | 200，items、total、next_cursor，最大 100 条 |
| GET /runs/{id}/export?format=… | 按权限导出 config、report 或 samples | 200，JSON、HTML 或 CSV。CSV 文本列防公式注入 |

## 请求

[默认请求](public-board.json) 依赖公开股池、证券状态、日历与未复权日线。[首封请求](baseline.json) 另需公开首封时间。[交互请求](interaction.json) 额外依赖经过核验的日度封板率。三个 JSON 均为模板。前端从目录绑定已核验的公开 snapshot_id 与实际共同覆盖 start、end 后才可提交。服务端拒绝占位符、非公开或混合来源及超覆盖区间，返回 422 SOURCE_NOT_ALLOWED 或 OUT_OF_COVERAGE。目录、预览、缓存、复跑与导出执行相同来源校验。

- universe 固定为 CN_MAIN_NON_ST。预览、运行和克隆均拒绝其他范围，返回 422 UNIVERSE_NOT_ALLOWED。不得通过筛选条件或旧缓存重新纳入风险警示股。
- boards 的 4 表示 4+，允许值 1、2、3、4。每个事件只能属于一组。axes 支持 0 到 2 个维度，枚举轴用 categories，连续轴用严格升序的 edges，等于边界归右侧。每轴最多 10 组。
- filters 最多 12 个。示例 `{"field":"seal_rate","offset":-1,"op":"gte","value":0.7}` 表示 T−1 封板率至少 70%。支持 eq、in、lt、lte、gt、gte、between，between 两端包含。offset 只接受目录明确开放的非正交易日偏移。
- 仅允许白名单字段，拒绝未知属性、重复轴、类型不匹配、非法日期、越界比例、非有限数字和未启用模式。primary_metric 必须包含在 metrics 内。首版网页仅接受 explore，不能用参数切换到封存集。
- 计算上限由服务端配置。建议每用户最多 2 个排队任务，NAS 初始 1 个并发 worker。超预算返回可调整项，无隐式抽样。

## 结果契约

每个分组和单元格共用同一结构。以下为测试夹具的一个小组，完整结果另含 protocol、snapshot、funnel、groups、cells、contrasts、by_year、quality、limitations、trial_count、artifact_hashes。可空值必须附原因。

```json
{
  "cell_id": "early",
  "events": 3,
  "evaluated": 2,
  "sessions": 1,
  "instruments": 2,
  "excluded": {"suspended": 1},
  "metrics": {
    "open_gap": {"n": 2, "mean": 0.01, "median": 0.01, "ci95": null, "reason": "too_few_sessions"},
    "promotion_rate": {"n": 2, "numerator": 1, "value": 0.5}
  },
  "warnings": ["small_sample"],
  "evidence": "exploratory"
}
```

events 计入组别的全部事件，sessions 和 instruments 按可评价集去重。每个指标附有效分母。contrasts 记录左右组、估计量、差值、区间、有效重采样次数及多重比较范围。后端传小数，前端负责百分比和百分点展示。

## 异常与兼容

错误统一返回 `{"code":"PIT_VIOLATION","field":"seal_rate","message":"当前时点尚不可见","request_id":"test-1","retryable":false}`。不暴露本地路径、堆栈和来源令牌。

| HTTP | 错误与行为 |
|---|---|
| 401 / 403 / 404 | 未登录、权限不足、资源不可见或不存在。跨用户对象统一返回 404 |
| 409 | 幂等键冲突、快照已撤回、任务尚未就绪。页面保留配置 |
| 422 | PIT_VIOLATION、FIELD_UNAVAILABLE、MODE_DISABLED、INVALID_BIN、NO_COMMON_COVERAGE，定位到字段。正常零命中仍返回成功 |
| 429 / 503 | 队列限流或依赖异常，遵守 Retry-After，沿用原幂等键重试 |

新增可选字段保持 v1，修改单位、分母或时间语义时升级相应研究版本，破坏接口结构时升 API 主版本。
