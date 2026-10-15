# OiiOii 核心创作能力逆向与本地实现规格

调查日期：2026-10-13。目标：[OiiOii 中文站](https://www.oiioii.tv/zh/)。范围为短剧生成、Agent 控制和用户创作方式，不是首页像素复刻。本报告依据公开官网与公开分发的前端 JavaScript；没有登录、创建线上项目、消费积分或验证线上生成结果。

## 证据层级与限制

- **观察**：下载到的前端模块中存在的接口声明、调用参数、解析与显示逻辑。证明客户端具备该路径，不证明当前账号可用、服务器接受该参数或任务能够成功完成。
- **官方宣称**：官方功能与 FAQ 文案，可作为产品目标，不能等同于后端结构和质量实测。
- **推断/设计**：从上述信息形成的本地独立实现方案，不是恢复的原站代码。
- **未知**：服务器源码、系统提示词、模型路由策略、实际供应商连接、鉴权和生成质量。公开前端无法恢复这些内容。

公开脚本由普通 HTTP 工具下载；REA 用于静态解析、被动页面观察和生成 Evidence；本地创作应用应位于独立目录，不向 REA 的 domain/provider/CLI/MCP 注入影视生成能力。本文的实现规格与实际已完成功能分开陈述；实际范围见末尾与 README.md，REA Evidence ID 见证据章节。

源码来源目录为 `/tmp/oiioii-investigation/artifacts/`。以下 `evidence/artifacts/<文件名>` 表示该目录下的原始模块；如果应用目录保存了快照，则应保持同名相对路径。偏移为解码后 JavaScript 字符索引，不是文件字节偏移，不是行号。辅助索引：`/tmp/oiioii-investigation/core-snippets-fast.json`。应使用字符串索引和有界片段读取，不对数 MB 的压缩模块使用跨全文回溯正则。

## 用户怎样创作

**观察/官方入口**：首页存在“个人/自媒体、短漫剧、MV、游戏、电商、广告”创作方向，“技能、Agent、风格”和“资产、模板”选项，项目/工作室/资产/技能导航。创作入口包括自由画布、剧情故事创作、故事板做视频、角色设计和场景设计。[官网首页](https://www.oiioii.tv/zh/)

**官方宣称**：一句话或自有剧本进入制作流水线，依次产生剧本、角色、场景、分镜、视频、配乐与成片；支持漫剧、真人短剧、宣传片和游戏 CG。[剧情短片说明](https://www.oiioii.tv/zh/features/story-films)

**观察**：多集剧本并不是一个普通文本输入框。`evidence/artifacts/useMultiEpisodeScriptUpload-CM8tfD4B.js` 先判断 `logged`，新建 workspace，带入 `enable_agent_v5`、`suppress_global_im` 特性标志，然后提交 `scriptDocumentName`、`scriptStory`、`scriptDocumentUri`、`workspaceId`。流程受 `web_enable_multi_episode_script` 控制。不能据此宣称未登录即可使用线上多集功能。

**观察**：`evidence/artifacts/index-v2-jf2M5v9Y.js` 存在剧本拆集、剧集卡片、逐集上传/编辑、角色与场景资产提取、复用角色/场景库确认、资产就绪检查、资产预填充、逐集或批量创建 workspace。字段可见 `episodeSchema`、`scriptEpisodes`、`scriptId`、`episodeIndex`、`workspaceId`、`parentWorkspaceId`、`taskId`、`updatedAt`。`splitting`、`succeeded`、`failed` 是该模块可见的拆分状态。批量流程存在成功数/失败数及未完成资产分支，不能将批量提交直接显示为全部成功。

**推断/本地设计**：应提供三条创作路径：

1. 对话创作：故事想法 → Agent 提问和建议 → 审阅剧本 → 建立角色/场景 → 分镜 → 生成 → 合成。
2. 多集制作：导入或粘贴完整剧本 → 拆集 → 共享资产库 → 逐集分镜 → 批量任务与局部重跑。
3. 画布制作：直接选择已有资产/分镜，修改提示词、参考图、首尾帧和镜头顺序，再生成选定部分。

## 短剧能力的关键表示

**官方宣称**：剧本包含故事结构、人物弧线、对白、场景；自动拆成带机位、视觉指导和节奏的制作面板，并生成图片/视频提示词。[剧本编写](https://www.oiioii.tv/zh/features/script-writing)

**官方宣称**：角色有多视角设定图与个人角色库，可跨项目复用；场景有可复用资产及天气、光照、时段变体。[角色设计](https://www.oiioii.tv/zh/features/character-design)、[场景设计](https://www.oiioii.tv/zh/features/scene-design)

**官方宣称**：视频支持首尾帧、风格/内容参考图、批量并发；画布支持联动编辑。[视频生成](https://www.oiioii.tv/zh/features/video-generation)、[动画画布](https://www.oiioii.tv/zh/features/canvas)

**推断/本地设计**：核心应是可持久化的项目事实，而不是七个角色轮流输出自由文本。建议表示：

| 对象 | 必要事实 | 关联与版本 |
|---|---|---|
| Project | 名称、创意、语言、比例、风格 | 拥有剧集、对话、任务、资产 |
| Episode | 编号、文本、对白、剧情目标 | 指向共享人物/场景，拥有镜头 |
| Character | 名称、描述、外观约束、参考图 | 稳定 ID、多视角素材、版本 |
| Scene | 环境、道具、时段、天气、光照 | 稳定 ID、基础场景及变体 |
| Storyboard/Shot | 顺序、时长、动作、机位、提示词 | 人物/场景引用、首尾帧、生成版本 |
| MediaAsset | 文件、类别、来源、摘要、元数据 | 生成任务及所用输入版本 |
| Task | 类型、状态、输入版本、输出/错误 | 所属 Agent 实例、工具调用、审批 |
| Timeline | 镜头版本、入出点、音轨 | 合成版本及导出文件 |

单镜头更新应把关联合成标为过期；保留旧资产和上次成功成片。更新人物设定后，显示受影响镜头并让用户决定重跑范围。上述失效规则为本地设计，尚未恢复原站具体规则。

## Agent 管理：已观察到什么

**官方宣称**：艺术总监、编剧、角色设计师、场景师、动画师、剪辑师、音效师组成团队并共享场景图。[工作原理](https://www.oiioii.tv/zh/how-it-works)

这七项是营销与职责描述。不能把它们直接映射成已经证实的七个固定运行实例，更不能宣称已恢复它们的 prompt。前端可见的是对话、Agent 身份、工具调用、指定 Agent 消息、审批及中断控制。

**观察**：`evidence/artifacts/manager-Bm5fRXm5.js` 的消息提交调用包含：

```text
SubmitMessageToAgent({
  workspaceId,
  conversationId,
  submitMessages,
  devOptions,
  localMcp   // 受本地 sandbox 特性开关控制
})
```

`evidence/artifacts/chat-runtime-C51ln6Oh.js` 中消息的 `additional_kwargs` 可包含 `sourceMessageId`、`targetAgentName`、`triggerType`、`workspaceReferences`、`skillIds`、`web_workflow_tag`；某功能开关关闭时会删除前三个字段。指定 Agent 是可见消息路由能力，不等于任意自定义 Agent 的创建/删除后台已被证明。

**观察**：`evidence/artifacts/manager-Bm5fRXm5.js` 的 interrupt 调用使用 `{conversationId}`；只有返回 `interrupted` 才设置对话 completed，并尝试取消 desktop MCP。它的 `tryToResumeConversation` 与 `resumeConversation` 当前直接返回 false。因此不要仅因函数命名声称该客户端实现了任务断点恢复。

**推断/本地设计**：Agent 管理需区分定义与运行实例。定义包含角色说明、可用工具、允许的 skill、模型配置；实例包含 `agentInstanceId`、`conversationId`、所属任务、当前状态与消息。状态可设计为 queued/running/waiting_user/waiting_approval/succeeded/failed/interrupted。对话流应显示计划、产物、工具事件、待回答问题和审批，用户能指定 Agent、回答、批准/拒绝、中断。自定义定义 CRUD 是新增本地功能，不能标为原站已验证功能。

## 审批身份与用户回答

**观察**：`evidence/artifacts/index-MX5SWLfX.js` 字符索引约 325777 的 `zb` 解析器要求以下非空字符串：

```text
agentInstanceId, approvalRequestId, blockedToolCallId,
sourceConversationId, waitingMessageId, workspaceId
```

还要求至少一个有效 `storyboardUris`，只接受以 `hogi://storyboard/` 开头的 URI；`storyboardIndexes` 只保留属于该 URI 集且数值合法的项。后续逻辑检查 `sourceConversationId` 是否匹配当前对话，并区分 `backendDispatchedUris` 和本地 pending/dispatched 集合。审批不能只靠一个布尔值或镜头编号绑定。

**观察**：审批 UI 的提交参数可见 `action: approve/reject`、`agentInstanceId`、`messageId`、`autoApproveInWorkspace`、`requiredPoints`。其中费用用于审批前积分检查；拒绝、中断、完成派发等显示状态有独立分支。上述是 UI/helper 层字段，不是已验证服务端完整 schema。

**观察**：回答 UI 支持自由文本、多个问题、表格回答与图片；helper 参数可见 `humanMessageContent` 或 `humanMessage`、`displayText`、`messageId`、`agentInstanceId`、`optionArgs`，后者出现 `multipleQuestionsAnswer`、`tableAnswer`、`optionChoosed`、`optionIndex`。本地实现应保留问答身份，防止过期问题继续驱动新任务。

**推断/本地设计**：审批应绑定项目、对话、运行实例、待处理工具调用、输入版本及一次性 approval ID；重复答复幂等，过期审批明确拒绝。批准后才能派发需要批准的生成任务。自动批准为 workspace 范围设置并在界面明确显示，不把一次批准扩成永久全局权限。

## Skills 的真实表示

**观察**：`evidence/artifacts/skill-popover-entry-B4igLVUJ.js` 可见 `skillId`、`skillKey`、`runtimeSkillId`、`skillName`、`description`、`localizations`、`targetAgentNames`/`targetAgents`、`useCases`；预览包括图片/视频、作者信息。存在“我的技能”、收藏/分享以及 `web_enable_workspace_skill_distiller` 分支，不能仅按按钮把所有分支视为实际开通。

**观察**：`evidence/artifacts/index-MX5SWLfX.js` 的 skill 问答回传 `skillSelectionAnswer`，并通过 `skillKey` 查选定技能。`evidence/artifacts/chat-runtime-C51ln6Oh.js` 将选择传入 `skillIds`，还保存 workflow tag。显示 ID、运行 ID 与 key 是不同字段，不能统一成一个名称字符串。

**推断/本地设计**：skill 是带稳定 key、版本、目标角色、说明和步骤的可复用工作流程；本地应可选择、保存、检索、绑定 Agent。涉及 skill 内容重放时固定版本或摘要，不用同名最新版静默替换旧任务输入。不要声称拿到服务器 skill 包的完整内容。

## 公开前端接口目录

以下路径来自 `evidence/artifacts/home-account-contracts-f9Kap8MW.js`，是客户端声明，不是经登录实测的调用。未在这里确定 HTTP 方法、base URL 拼接、完整响应及鉴权方式。本地 API 可采用自己的明确契约，无需照抄服务端名称。

| 分类 | 前端可见路径 |
|---|---|
| 多集 | `/workspace/create_multi_episode_script`、`/workspace/break_multi_episode_script`、`/workspace/extract_episode_assets` |
| 资产复用/结构 | `/workspace/confirm_multi_episode_library_reuse`、`/workspace/update_multi_episode_schema`、`/workspace/add_workspace_to_script`、`/workspace/replace_card_asset` |
| 导入 | `/workspace/import_script_document`、`/workspace/import_text_node_document` |
| Agent | `/agent_sa_v2/submit_message_to_agent`、`/agent_sa_v2/interrupt_agent`、`/agent_sa_v2/submit_agent_user_answer` |
| 前置条件/费用 | `/agent_sa_v2/plan_storyboard_prerequisites`、`/agent_sa_v2/plan_storyboard_media_prerequisites`、`/agent_sa_v2/quote_action_points`、`/agent_sa_v2/submit_action` |
| 更新订阅 | `/workspace_sa_v2/subscribe_workspace` |
| 技能目录/草稿 | `/workspace/list_available_skills`、`/workspace/infer_skill_metadata`、`/workspace/save_skill_draft`、`/workspace/get_skill_draft`、`/workspace/list_skill_drafts`、`/workspace/delete_skill_draft` |
| 用户技能 | `/workspace/save_user_skill`、`/workspace/delete_user_skill`、`/workspace/update_user_skill_favorite`、`/workspace/create_skill_share_token`、`/workspace/get_shared_skill`、`/workspace/increment_skill_usage_count` |

`evidence/artifacts/create_multi_episode_script_idl-O5_GeRLA.js` 观察到创建多集剧本的验证器：`workspaceId` 必填；`scriptDocumentUri` 必须为 `hogi://document/` URI；`scriptDocumentName`、`scriptStory` 可选；`episodeVideoSettings.ratio` 可为 `1:1`、`2:3`、`3:2`、`3:4`、`4:3`、`9:16`、`16:9`；`styleUri` 可为 `hogi://style/<数字>` 或 HTTP(S)。这里的 hogi URI 是目标产品资产身份，不应直接当本地文件路径。

`evidence/artifacts/index-v2-jf2M5v9Y.js` 约 5733669 可见拆集参数 `sourceScriptId`、`scriptDocumentName`、`scriptDocumentUri`、`scriptStory`、`workspaceId`，返回后读取 `workspaceDocument.episodeSchema`。这支持多集工作流的结构判断；不证明所有字段都是服务端必填。

## 本地实现分期与验收

**规格，不是完成状态**：独立应用需本地持久化项目、资产与任务，提供制作台、剧集/分镜、Agent 控制、技能与设置。默认无需原站账户，也不调用原站私有 API。模型接口需用户自己的供应商配置或本地模型；原站前端模型名无法恢复供应商密钥、真实端点、内部 prompts 和选路规则。

第一阶段应完成可复查的闭环：创建项目 → 产生结构化剧本 → 提取角色/场景 → 分镜 → 审批 → 任务执行 → 素材落盘 → 成片导出。没有真实模型时可以提供明确标记的演示数据，但不能称为已实现真实 AI 短剧生成；示例图片串接的视频也必须说明其来源和方式。

第二阶段实现多集共享库、资产变体、指定 Agent、问答/审批、skills、失败重试与局部重跑。第三阶段接入真实图片/视频/语音/音乐模型，验证参考图、首尾帧、预算、取消、并发上限和文件有效性。剪辑可由本地媒体工具完成，但需准确记录输入顺序、时长、音轨和实际输出。

验收至少覆盖：刷新恢复项目；不同剧集共享人物身份；过期审批不继续任务；中断后不新增派发；单镜头失败不覆盖上次成功素材；局部重跑更新成片版本；导出文件可播放；演示模式和真实模型模式在界面及结果中明确区分。真实 provider、成本、耗时和跨镜头一致性均需单独实测，不能用模拟 Agent 作为证明。

## 仍需验证

登录后的短漫剧制作页、Agent 可编辑范围、真实任务事件与响应 schema、批量并发限制、服务端取消的效力、文件导入格式限制、实际模型参数与质量、跨集一致性、音画同步和字幕均未完成线上验证。公开说明中“零漂移”“几分钟完成”等属于产品宣称。[FAQ](https://www.oiioii.tv/zh/faq) 宣称 MP4 与素材图片导出、单镜头重生成、多镜头长叙事；该描述不构成本地实现已达标的证据。


## REA Evidence 与覆盖

- `evidence/rea-targets.json`：`ev_c176c4d83b59a70ab0817f37ae3ff383ec86c5c72241eecf8d2593e4a2ffb3bf`，浏览器目标发现。
- `evidence/rea-drama-page.json`：`ev_4e36d873e3f4f19cc22d943a581f849f964368cbe29e970b9234e617dde5f278`，短漫剧页面被动观察；不含登录态创作验证，观察窗口开始之前的网络活动未知。
- `evidence/rea-static.json`：`ev_f34ec670965f6a8661cc2ffe4352d55a64788d777c946fde7c68b611bc0f9e83`，273个已下载模块的清单身份，精确静态解析其中8个核心模块，265个模块未解析；动态路径和服务端事实未知。完整 Evidence 保留，摘要见 `evidence/rea-static-summary.json`。
- 原始脚本来源与 SHA-256 见 `evidence/manifest.json`；模块名为网页本次部署快照，可能随更新变化。
- `evidence/drama-desktop.png` 是普通浏览器截图；切换短漫剧由普通 Playwright 执行，REA 仅负责随后被动观察，不负责点击。

## 本地第一版实际范围

已实现范围与运行说明见 README.md。七职责配置、显式阶段路由、输入版本失效、审批和 SQLite 持久化均是独立重建方案，不能反推原站后端。未恢复原站系统提示词、模型权重、成本策略或服务端调度器。未登录目标站、未调用目标站付费生成接口。
