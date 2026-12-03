# 公开索引维护边界

本仓库和 MOD 源码仓库各自核验来源、直接写入公开索引，不互相发送事件或调用对方工作流。入口和凭据配置见 [README](../README.md)。

## 字段所有权

固定目标是 `CH3NGY2/Overcooked-2-HostUtilities-Stable-Releases` 与 `CH3NGY2/Overcooked-2-HostUtilities-Beta-Releases` 的 `main/update.json`。

| 维护仓库 | 入口 | 允许修改的字段 |
| --- | --- | --- |
| MOD 源码 | AutoBuild 发布成功后调用 UpdateIndex，或手动 UpdateIndex | `mod.releases`；首次初始化时补齐客户端 envelope |
| 资源源码 | ReleaseResources 与 Sync2Gitee 均成功后调用 SyncResourceIndex，或手动 SyncResourceIndex | `resources.releases` |
| 资源源码 | 仅手动 UpdateAuxiliaryIndexes | 选择 `proxies`、`modsettingsmanager` 或两项 |

资源和辅助写入器只更新已有文件，缺文件跳过，不创建频道索引。只有 MOD 首次发布/修复负责初始化客户端必需的 schema、频道、仓库描述、平台模板和空列表；它不查询资源 Release，也不从本仓库读取代理目录。已有其他字段保持原样，MOD 不裁剪资源历史。

`proxies.json` 在本仓库 main 单独维护，不随提交自动写入索引。目录包含统一 Pages 的 Release、Raw 路径及管理器大陆 Release 路由的 16 条代理。MOD 读取首份清单时使用客户端内置地址，随后从清单读取 Release 代理。两个发布仓更新后，可在统一 Pages 项目重试生产部署，重新复制两份清单。

## Gitee 上传成功门禁

自动资源发布按 `release → sync-2-gitee → update-index` 串行执行。`Sync2Gitee.yml` 通过 `workflow_call` 接收本次 Tag 和 `GITEE_TOKEN`，从该公开 GitHub Release 下载三份固定附件，再由 `nICEnnnnnnnLee/action-gitee-release@v2.0.0` 上传到 `ch3ngyz/Overcooked-2-HostUtilities-Resources`。以同步 Workflow 成功为准，不增加 Gitee 回读、大小或 SHA256 verify。

`update-index` 同时依赖 `release` 和 `sync-2-gitee` 的成功结果；任何上游失败、取消或跳过均不自动写索引。原 GitHub 发布前及索引来源校验保持不变，手动索引/dry-run 也不额外访问 Gitee。

GitHub 已公开而镜像失败时，只修复并重跑同步阶段，或手动运行 Sync2Gitee 指定原 Tag；不重新构建或移动 GitHub Tag，不自动删除已有 Gitee Release/附件。同步成功后再重跑索引或手动运行 SyncResourceIndex。独立手动 Sync2Gitee 只上传，不自动写索引；人工修复索引前应先确认相应同步 Workflow 成功。Gitee 上已存在同 Tag 的部分镜像需人工处理，不在同步中自动覆盖。

## 资源记录来源

`scripts/update_index.py` 的可选 `--resource-source-ref` 只接受完整 40 位提交 SHA；留空从远端 main 读取 `current-resource-info.json`。指定提交缺失/无声明即失败，不回退 main，不按 Tag 寻找其他提交。可选 `--tag` 必须与声明逐字相同。

- 声明提供 `version`（从 Tag 推导）、`tag`、`minModVersion`、`resourceFormat`、`changelog` 和可选 `changelogs`。
- 声明读取大号资源源码仓，Release 由小号 `CH3NGY2/Overcooked-2-HostUtilities-ResourceFiles` 提供，和客户端索引中的下载坐标一致。精确读取该 Tag 的公开、非 prerelease Release。小号镜像缺失或仍为草稿时停止索引更新。附件同步后可手动重跑 SyncResourceIndex。
- 三份固定附件为 `HostUtilities.Resources.zip`、`HostUtilities.Resources.manifest`、`release-metadata.json`。官方 API 提供大小/digest；无合法 digest 时下载计算，metadata 始终下载核验。
- metadata 的版本、Tag、最低 MOD 和格式必须与声明一致，ZIP/manifest 摘要和 ZIP 大小必须与官方资产相符。真实 `sourceCommit` 来自已发布包，不用日志修订提交 SHA 覆盖。
- `publishedAt` 来自公开 Release 的 UTC `published_at`。两个日志摘要按选定声明重新生成；修正日志不要求重发包，但旧包的兼容条件不能仅靠索引修改。

只合并 `resources.releases`：相同数字版本整体原位替换，输出使用核验的实际 Tag；新版本插首位，最多五条。保留资源节点其他属性和所有非资源字段。自动发布传本次冻结 SHA；手动同步可用 main 或指定提交，规则相同。

## 代理与 Mod Settings

`scripts/update_auxiliary_indexes.py` 是统一入口。`--target` 可选 `proxies`、`modsettingsmanager`、`both`、`mod-release-notes`。所有选定来源先通过校验，再预检两份目标索引。`both` 每份索引一次 PUT 合并代理和 Mod Settings 两个根字段。`mod-release-notes` 按 Stable、Beta 各自索引中的 Tag 读取同仓库的 Release 正文，只写入 `mod.releases[].changelogs`。两个渠道的所有在索引版本都必须含 12 个非空语言段落，校验完成后才开始写入。

代理目录仅允许 `id/name/platform/purposes/template/enabled` 字段，校验唯一 ID、用途和 HTTPS 模板。仓库路径模板只允许 GitHub raw，用于 Release 的模板不能混入 raw 占位符；模板语义与客户端 `UpdateProxyTemplate` 保持一致。

Mod Settings 从小号的 `CH3NGY2/Overcooked-2-ModSettings` 自动采集。流程按 Release 的 UTC 发布时间降序选择最近两次正式发布，草稿与预发布不参与选取。两份清单均写入 `modsettingsmanager.releases`，其中每条包含 `tag`、`version`、`publishedAt`、`changelogs` 和 `assets`。

- `tag` 和 `publishedAt` 来自 GitHub Release。Tag 为小写 `v` 加二至四段数字，插件实际版本须与 Tag 补齐四段后相同。
- `changelogs` 取各版本 Release 正文中游戏支持的一级语言区段，保留区段的 Markdown。对应键为 `en-us`、`de`、`fr`、`it`、`ko-kr`、`es`、`zh-cn`、`zh-tw`、`ru`、`ja-jp`、`pl`、`pt-br`。无正文的语言不生成条目，完全没有可识别区段时校验失败。
- `assets` 中单条记录为 `name`、`size` 和 `sha256`。ZIP 必须是该 Tag 的 `OC2ModSettings-{tag}.zip`，大小和 SHA256 取 GitHub 附件元数据并与下载内容复核。ZIP 上限为 25 MiB，供 Pages 构建直接镜像。
- 静态 PE 读取器验证唯一 `OC2ModSettings.dll` 的程序集和 `BepInPlugin` GUID、版本。ZIP 条目和布局继续按客户端安装约定验证，DLL 上限为 16 MiB。

街机 MOD 客户端与 Pages 构建均需读取此列表。Pages 使用小号发布仓的原始 Tag 和文件名生成静态下载路径。

## 并发、失败与恢复

本仓库资源/辅助 jobs 共用 `public-resource-index-writer`；MOD 使用自身的串行组。GitHub concurrency 只在仓库内有效，跨仓库没有共享锁，因此双方都使用 Contents SHA 乐观并发控制，冲突后重新读取最新索引再合并自己拥有的字段。

先预检两个目标，再逐个写入；已有文件必须是 JSON 对象，损坏的 JSON 或 `null` 不是缺文件。仅 404 按缺失处理，权限、限流和服务错误失败。资源/辅助 PUT 的 409 最多尝试五次，冲突后文件被删除则跳过，不重建。内容相同不提交；写后只核验本次负责字段，允许另一个独立写入器推进其他字段。

这不是跨仓库原子事务：一边成功、另一边失败时，已完成提交仍有效。修复凭据/来源后重跑同一索引入口可补齐；资源 Release 已公开时只修索引，不重新发包或移动 Tag。`--dry-run` 仍读取并核验真实来源及拟议合并，不执行 PUT；仅检查令牌配置不等于远程权限已验证。

API 凭据仅由 `GH_TOKEN` 环境变量提供，认证 API 不跟随重定向；公共资产下载不附带写入令牌。工作流将输入作为环境变量/参数数据处理，不拼入 shell 源码。公开源码不依赖相邻私有 checkout、本地测试或私有通知服务。
