# 复利笔记

「研究」默认打开「复利笔记」`/follow/`，同栏可切换到「淘股吧档案」`/taoguba/`。点击博主进入独立页面，可查看已归档赛季、比赛帖子和收益日历。已关联报单的日期直接显示，其他日期收在「仅有收益数据」下。日历中的报单链接按作者、交易日和笔记标识核对。

## 本机运行

将目录切到观潮仓库并安装项目后执行：

```text
tidewatch-follow import data/follow_archive/input/reviewed.json
tidewatch-follow build
tidewatch-follow serve
```

也可在设置 `PYTHONPATH=src` 后使用 `python -m tidewatch.follow_archive`。默认档案地址是 `http://127.0.0.1:8715/`。数据库保存在 `data/follow_archive/archive.sqlite3`，供浏览器访问的档案目录是 `data/follow_archive/site`。

预览完整导航时，先在单独目录构建观潮主站，再运行 `tidewatch-follow build` 和 `tidewatch-follow serve --port 8716 --tidewatch-dist <主站构建目录>`。如已有淘股吧静态档案，可加 `--taoguba-site <淘股吧的 site 目录>`，在同一站点查看两份档案。独立档案可用 `build --research-url <研究页地址>` 添加返回链接。

正式部署时，先构建私有档案，再用 `tidewatch-follow integrate --tidewatch-home <主站首页文件> --main-origin <观潮 HTTPS 源> --taoguba-url <淘股吧私有 HTTPS 地址> --output <私有档案发布目录>` 套用观潮导航。发布目录由现有私有 HTTPS 服务提供。将 `TIDEWATCH_FOLLOW_ARCHIVE_URL` 配为发布后的「复利笔记」地址，主站「研究」将直接进入该地址。淘股吧首页的「复利笔记」使用同一私有服务的 `/follow/` 路径。数据库、抓包和收件目录留在发布目录之外。

## 导入抓包

正常打开「关注」并进入其中一篇报单，再点作者头像、加载收益日历、打开需要归档的日期。Fiddler 工具栏的 **Save** 可保存 SAZ。使用下列命令直接导入已验证的复利笔记字段结构。也可传入带响应正文的 HAR。

```text
tidewatch-follow import-fulibiji data/follow_archive/input/capture.saz --observed-at 2026-12-12T14:00:00+08:00
tidewatch-follow build
```

导入用关注流中的笔记关联确认博主，再保存同批抓包里的报单详情和收益日历。净资产、仓位、收益和出入金取自报单摘要响应。日历链接取自来源的 `notebookId`，只有本地存在对应作者和日期的报单时才显示。SAZ 中如果包含对应报单的第一张 PNG 或 JPEG 响应，私有档案会一并显示。示例时间应替换成实际采样时间。

打开博主页的帖子和比赛页面会为档案补充个人帖子列表、分页覆盖和比赛排名快照。排名按博主、赛季及成绩日期保存。即使已抓到某个赛季的部分交易日，也应以源站已捕获页数和具体日期判断覆盖程度。

### 本机自动导入

把正常登录小程序后保存的 SAZ 或带响应正文的 HAR 放到 `data/follow_archive/inbox/`。新增关注的批次要包含「我的关注」及新博主的主页、笔记和比赛视图。可定时运行下列命令，或手动执行一次。

```text
tidewatch-follow sync-captures --research-url /follow/
```

命令按文件内容去重，普通收件文件需静置一分钟，脚本原子写入且文件名带校验和的 Fiddler 抓包可立即导入。保留抓包原件，不含复利笔记有效响应的文件跳过。校验通过的批次入库后更新本机站点。只含列表摘要的批次会保留已取得的详情正文和报单字段。失败的文件留在收件目录，下次可重试。定时任务可将输出追加到本机 `data/follow_archive/capture-sync.log`。

### 回补原始报单截图

`backfill-images` 从已归档的报单详情和个人帖子响应提取图片链接。下载仅访问已验证的 HTTPS 图片域名，移除已知的 CDN 缩放参数，并校验 PNG/JPEG 正文。已有的归档图会保留至原图校验通过。图片以内容哈希命名并单独存放，页面按需加载。

```powershell
python -m tidewatch.follow_archive backfill-images data/follow_archive/input data/follow_archive/inbox --report data/follow_archive/image-coverage.json
```

缺口清单中的 `detail_missing` 表示需要打开对应日期的报单详情，`download_failed` 表示已找到链接但下载或校验失败，可重试。reference_mismatch 表示源站日历引用与报单的作者或交易日对不上，两条记录分别保留。完整抓包保存在私有数据目录，图片链接和登录信息不会进入发布文件。

Windows 可用 `scripts/sync_follow_archive.ps1` 串联导入、补图和渲染。对于只打开了历史报单的增量抓包，可通过 `-IdentityCapture` 指定同一微信账号的已核对关注列表 SAZ。新增关注时重新采集关注列表和新博主主页。添加 `-FiddlerExecAction` 并指向 Classic 自带的 `ExecAction.exe` 可在 Fiddler 已运行时保存会话。该选项使用 Fiddler 的 `dump` 命令，先校验上一次的文件副本，新一批保存后由 Fiddler 清空会话列表。省略该选项时，脚本处理手动保存到收件目录的抓包。

指定 `-NasHost`、`-NasDirectory`、`-MainOrigin` 和 `-TaogubaUrl` 时，脚本通过 SSH 发布，先写图片，再替换页面，旧页面保存在发布目录之外。

### 手动映射

在 Fiddler Classic 选中自己有权限查看的相关会话，导出带响应正文的 HAR 1.2。原始抓包放在本机忽略目录中。下列命令只读文件，不请求小程序服务器：

```text
tidewatch-follow inspect-har data/follow_archive/input/capture.har
tidewatch-follow import-har data/follow_archive/input/capture.har data/follow_archive/input/mapping.json
tidewatch-follow build
```

`inspect-har` 显示候选会话的索引、已确认的接口路径和 JSON 字段类型。SAZ 使用 `inspect-saz` 和 `import-saz`。映射使用从响应 `data` 开始的 JSON Pointer。每条规则指定 `entry`、`endpoint`、`kind`、可选的 `rows` 和 `fields`。列表由 `rows` 定位，`fields` 中的指针相对于单行。固定值可用 `{"literal":"已人工核对的值"}`。以下字段路径仅演示映射语法，实际路径以本机抓包的结构为准。

```json
{
  "observed_at": "2026-12-12T14:00:00+08:00",
  "records": [
    {
      "entry": 7,
      "endpoint": "/wechat/user/getUserProfile",
      "kind": "authors",
      "fields": {"id": "/authorId", "name": "/displayName"}
    }
  ]
}
```

也可以直接导入人工核对后的批次。批次根包含 `version: 1`、`source: "fulibiji"`、带时区的 `observed_at`，以及如下数组。除版本和数组外，记录字段使用字符串。

| 数组 | 必填字段 | 可选字段 |
|---|---|---|
| `authors` | `id`、`name` | |
| `notes` | `id`、`author_id`、带时区的 `published_at`、`title` | `trade_date`、`contest_id`、`body`、`daily_return`、`net_assets`、`position`、`cash_flow`、`screenshot`、`source_reference` |
| `calendar` | `author_id`、`contest_id`、`trade_date`、`daily_return` | `contest_name`、`note_id`、`source_note_id`、`source_reference` |
| `results` | `author_id`、`contest_id`、`trade_date`、`rank` | `group_count`、`group_type`、`total_return`、`total_profit`、`net_assets`、`source_reference` |
| `post_pages` | `author_id`、`page`、`total_pages`、`total_posts` | `source_reference` |
| `coverage` | `author_id`、`trade_date`、`status` | |

`screenshot` 支持人工核对过的 PNG 或 JPEG data URL，最大 5 MiB。日期覆盖状态支持 `observed`、`not_published`、`failed` 和 `unavailable`。每批每种自然键最多一条。导入保存允许字段的历史修订，旧批次不能覆盖较新的状态。原始 HAR 留在输入目录，构建输出渲染后的 HTML 和独立图片文件。
