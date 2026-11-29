# 图表资产规范（Phase 4 · archify 优先）

> Phase 4 精读笔记的配图**默认走 archify**（独立的 archify 技能），不再手写内联 Mermaid。
> 两个条件分开判定：① 宿主未安装 archify、或图类型无 archify 对应（erDiagram/timeline/mindmap/
> quadrantChart/gantt/pie/gitGraph/classDiagram）→ 降级内联 Mermaid；② 在 ① 未命中时，项目有无
> 资产管线决定走 §1 还是 §4；管线在而 PNG 采集脚本缺位时仍走 §1，按 §1 第 3 步末尾的降级口径
> 自采。本规范总结自真实图资产管线的规模化实测；archify 的命令与参数若与已安装 archify 文档
> 冲突，以其文档为准。
> 本规范只管自制图；信源原图的保留判据、入库与署名见 [figure-sourcing](figure-sourcing.md)。

## 1. 项目有资产管线时（如 `docs/assets/`）

四件套单向链路，顺序不可逆（判据与决策见项目 `docs/.agents/doc-media-assets.md` 类文档）：

1. **文本源 SSOT**：`docs/assets/mermaid/<分类>/<slug>.mmd`——头部四行溯源注释（`%% source / %% slug / %% type / %% derived`），注释后图体与原笔记中被替换的 mermaid 块**逐字节一致**（字节一致断言是管线纪律；需修正语义时用 `%% fix:` 行显式记录）。
2. **archify 重绘**：读 `.mmd` 取拓扑与语义，**重新创作** archify JSON（新稳定 ID、领域措辞、自行布局——严禁机械照搬 Mermaid 样式），`deliver` 产出 `docs/assets/architecture/<分类>/<slug>.html`（整体替换，严禁手改 HTML）。
3. **PNG 采集**：项目采集脚本（如 `scripts/capture-arch-diagram.mjs`）产出 `<slug>-dark.png` / `<slug>-light.png`；**文档内嵌一律用暗色 PNG**（进 wiki 的文档只允许纯 markdown `![]()` 相对路径）。采集一律按 [browser-hygiene §11](browser-hygiene.md#11-浏览器使用纪律) 执行：**强制 Headless 模式、全篇多图与 dark/light 主题合并复用同一无头浏览器实例（严禁弹窗打开可见 Chrome 或每图重启浏览器）、采集完毕即刻关闭会话并执行 browser-hygiene §11 终扫**。项目无采集脚本时（管线在而脚本缺位——区别于 §4 的无管线整体降级档）：用 Playwright/Puppeteer 对交付 HTML 做元素级截图自采——条件：`?theme=dark|light` query 参数逐主题加载同一 HTML；做法：对页面 `<svg>` 元素截图、`device_scale_factor=2`、单一 headless 实例双主题顺序复用，launch 时把 user-data-dir（或 Playwright 的 launchPersistentContext 目录）指到本 lab 目录下，终扫才认得出它；坑位：运行时注入的 playwright 常与本机 ms-playwright 缓存版本错配（如需新版 headless-shell 而缓存为旧版 Chromium），以 `executable_path` 指向缓存内现存 Chromium 二进制逃生、不另下载，采集纪律仍全量适用本档。
4. **消费与登记**：笔记中「暗色 PNG + 图源 .mmd 链接 + 交互版 HTML 链接」三件引用；项目资产索引（如 `docs/assets/mermaid/README.md`）登记新行。资产与索引必须同一次 `git add`。

## 2. archify 快速创作要点（对照 archify 技能的 Fast authoring path）

- **类型映射**：`flowchart/graph` → `workflow`（组件图用 `architecture`）；流水线/血缘/治理 → `dataflow`；`sequenceDiagram` → `sequence`；`stateDiagram` → `lifecycle`。新 workflow 用 `schema_version: 2`（col = 逻辑秩 0..5，省略 viewBox 让编译器测量）。
- **构图纪律**：≤12 主节点；一条清晰主链，旁支从最近主链节点分出；`meta.quality_profile` 必须 `"showcase"`；`meta.locale: "zh-CN"`；2–3 张结论卡片（cards）承载图中说不完的机制要点；先自动路由，诊断叫加什么几何控制才加（一次最多一个）。
- **验收门**：优先单次执行 `finalize <type> <candidate.json> <output.html> --quality showcase --json`（一体完成 `validate --quality showcase` 9 项检查、`deliver` 冻结快照与 SHA-256 回执、strict `check` 及无头 `browser-check` 真实浏览器四视口 1440×900/1600×1000/1920×1080/2048×1320 containment 校验，无需额外开启 `visual-check` 截图窗口）。**validate/finalize 单图 ≤10 轮**是硬纪律；两轮聚焦修复无改善即停下如实报告。严禁调用会弹出桌面窗口的预览命令；Phase 4 绘图收尾与 Phase 5 交付前一律按 [browser-hygiene §11](browser-hygiene.md#11-浏览器使用纪律) 执行终扫：只回收本 lab 登记过、或命令行带本 lab 专属 user-data-dir 的实例，终扫断言本 lab 实例全部退出；archify 的 `browser-check` 与采集会话起的浏览器由发起它的工具自行关闭。

## 3. 实测硬约束（踩过的坑，按图型速查）

| 图型 | 硬约束 | 违反症状 |
| --- | --- | --- |
| 全部 | 按 `desktop-readability` 实测控制 viewBox 与字号；必要时缩窄布局或增大字号（930px 可视区 / 6px 最小投影字号） | desktop-readability 报 `projectedFontPx < 6` |
| 全部 | `visual-check` 固定四视口（1440×900、1600×1000、1920×1080、2048×1320）containment 须全过 | visual-check overflowY |
| dataflow | stageX 固定 `100+i×215`；stage0 节点宽 ≤152；相邻段节点宽度和 ≤ ~390 | bounds 越界 / 端点 stub <8px |
| dataflow | 多条流共享段间竖向通道时，标签须落在通道间隙的空窗内 | label-route-clearance 0px |
| workflow v2 | 同列纵向堆叠节点会把 intrinsic 高度撑爆（1259×1999 实测）——优先折叠进 sublabel 单行主链 | 高度爆炸 / readability 挂 |
| workflow v2 | `drop` 等 route 预设可能不可满足；先 auto，诊断后再设 | route-preset-conflict |
| architecture | 垂直链路两端显式 `fromSide/toSide`；上下相邻组件**中轴对齐**（同宽同 x）防 S 型微段 | micro-segment / endpoint-side |
| lifecycle | 相邻态间隙固定 ~36px 放不下标签——标签 `labelDy` 上移出态带；泳道能少则少（3 泳道高度即近 700） | label overlap / 垂直越界 |
| 全部 | 消费文档为进 wiki 的 markdown 时只用 `![]()`，`<picture>`/`<img>` 会 404 | wiki 图裂 |

## 4. 降级路径（无 archify、无对应图型或项目无资产管线）

- 无 archify、图型无对应，或项目无 `docs/assets/` 管线：笔记内联 Mermaid，遵循「概念图轻量、深色可读、subgraph 分层」原则，并在 lab 进度清单注明未入管线的原因（不写入正文）。
- 图类型无对应：原地保留 Mermaid（不建 .mmd，避免文本源双份）。
- 项目有 `docs/assets/` 管线但无 PNG 采集脚本：不入本档——按 §1 第 3 步降级口径元素级截图自采（管线内补件，不整体降级为内联 Mermaid）。
