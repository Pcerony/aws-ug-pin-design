# AWS UG Pin 项目最新进度与跨对话同步快照（2026-12-15）

> **用途**：确保主工作区、线上发布分支（`origin/main` → https://pin.heisei.space/ ）以及全部 4 个协作对话（总控 / 网站更新 / 装饰盖板 / 结构与打印）对齐同一份最新基线与工程规范。

---

## 一、 工程协作规则全面调整（2026-12-15 生效）

1. **全面停用 `codex` CLI 委派**：不再调用任何外部 `codex` / `Claude X` CLI 工具。
2. **全部工作由本机 Antigravity 原生模型直接完成**：主对话负责架构规划、核心实现、集成验证与发布；繁琐、批量或独立的小型子任务可通过 `invoke_subagent(..., Model: "flash")` 委派本地 **Flash** 子代理高效完成，随后由主模型审查验收。
3. **双目录协同约定**：
   * 源码、CAD 与多轮历史工程目录：`/Users/heisei/Library/CloudStorage/OneDrive-个人/Desktop/amazon工作/pin`
   * 线上发布与静态站干净工作区（跟踪 `origin/main` → `Pcerony/aws-ug-pin-design`）：`/Users/heisei/.codex/worktrees/pin-stage-publish-20261010`
   * 每次有关键定版或需要发布上线时，必须保持两侧的 `base-studio.html`、`docs/` 与干净的 `3d-base/christmas-v3/` 交付件（不含临时切片缓存）完全同步。

---

## 二、 圣诞 / 雪地 v3 统一基线（已同步并上线）

### 1. 网页端（`base-studio.html` & `index.html`）
* **线上工坊入口**：https://pin.heisei.space/base-studio.html （默认直接打开 **`圣诞`** 场景；支持 `?theme=meadow|cloud|christmas` 参数直达各主题，支持导出分色分件 STL）。
* **首页下载区**：https://pin.heisei.space/#base-3d-print 已上线 **圣诞雪地 v3（7 盘全套 A1 mini 3MF + 分盘 3MF + 关键 STL）** 预览与直接下载。

### 2. 底座结构与装配接口（v3 冻结版）
* **干净矩形外框**：`80.0 × 90.0 mm`（`X ∈ [-40.0, +40.0]`，`Y ∈ [-50.0, +40.0]`，转角 `R = 2.0 mm`），底座总高 `H = 6.40 mm`。
* **四面倾斜墙体落位**：
  * 前/后山墙 `1 / 6`（`60.0 × 60.0 × 2.0 mm`）：基准 `Y = ±21.20 mm`，外倾 `6.41°`（`asin(4.2 / 37.6)`）。
  * 左/右侧墙 `9 / 3`（`50.0 × 37.6 × 2.0 mm`）：内收至基准 `X = ±16.20 mm`，外倾 `6.41°`，确保顶沿严格收于山墙屋檐斜边内侧。
* **上下层定位柱（已避让蝴蝶扣）**：
  * 外圈 12 根 `Ø3.60 × 1.80 mm` 定位柱。
  * 中心精简为 Y 轴 2 根定位柱 `(0.0, +7.5)` 与 `(0.0, -7.5)`（避让向内侵入至 `|X| = 5.85 mm` 的左右侧墙蝴蝶扣）。
* **右前转角铭牌**：保留 `R = 2.0 mm` 连续外圆角（`nameplate_front_v3.stl` + `nameplate_side_v3.stl`）。

### 3. 雪地盖板重建与 A1 mini 7 盘打印件（`3d-base/christmas-v3/`）
* **雪地与网页版对齐修复（2026-12-15）**：
  * 恢复紧贴四面倾斜墙体（含内收后 `X = ±16.20 mm` 侧墙与 `Y = ±21.20 mm` 山墙）外侧的完整内圈雪堆，按 3D 倾斜墙体 + `0.35 mm` 法向间隙精准开窗。
  * 修正雪地地面高度对齐（`dz = -4.40 mm` 对齐 `2.60 mm` 盖板顶面），保留所有低矮雪丘。
  * 主树 `901` 雪座微调至 `2.25 mm`，确保树顶星与合页屋顶 `12` 之间保有安全净空（`~1.82 mm`）。
  * **雪人独立分盘**：`xmas_snowman_v3` 已拆出至第 3 盘独立打印（雪地盖板保留浅定位凹槽）。
* **A1 mini 7 盘切片清单（总耗时 `166m 50s`，总耗材 `38.35 g` PLA，18 个实体，0 警告）**：
  * 全套 7 盘合一工程：`3d-base/christmas-v3/a1mini_christmas_complete_v3.3mf`
  * 第 1 盘（结构底座）：`3d-base/christmas-v3/a1mini_plate1_chassis_80x90_v3.3mf`
  * 第 2 盘（雪地盖板 + 身份牌支架）：`3d-base/christmas-v3/a1mini_plate2_xmas_snow_cover_v3.3mf`
  * 第 3 盘（独立雪人，带 4 mm brim）：`3d-base/christmas-v3/a1mini_plate3_xmas_snowman_v3.3mf`
  * 第 4–6 盘（圣诞树 / 礼盒 / 树顶星与蝴蝶结）：均含于全套 7 盘 `.3mf`（独立 STL 位于 `3d-base/christmas-v3/stls/`）
  * 第 7 盘（右前转角铭牌）：`3d-base/christmas-v3/a1mini_plate7_nameplates_v3.3mf`

---

## 三、 各工作线当前状态总览

| 工作线 | 对应对话 / 入口 | 当前最新进展 |
| :--- | :--- | :--- |
| **总控** | [【总控】AWS UG Pin 项目总控与规格锁死](conversation://ab582e0f-d274-41d7-8887-b041e9c911ed) | 已切换为全本地 Antigravity + Flash 子代理协作模式；已完成跨目录同步与线上发布。 |
| **网站更新** | [【网站更新】尺寸定稿、图纸同步与底座展示](conversation://46167b07-cb70-4fe1-ae06-3674ea9b0a4f) | 5 页面（首页 / 底座工坊 / 尺寸与组装 / 工厂导出 / 历史档案）已同步圣诞 v3 与锁死尺寸。 |
| **装饰盖板** | [【底座 · 装饰盖板】场景造型与视觉设计](conversation://199d44ec-185b-4501-93ec-974b9f1e1c82) | 已完成圣诞雪地/礼物/树/星/雪人、云端及草坪造型与 `80×90` 双柱接口适配。 |
| **结构与打印** | [【底座 · 结构与打印】结构件、装配与 A1 mini 3D 打印优化](conversation://136b00d3-bb09-4030-adf1-adb7828dc3f0) | 已完成圣诞 v3 重建、`3/9` 内圈雪堆恢复、雪人独立分盘与 Bambu Studio CLI 全 7 盘 0 警告切片。 |
