# Project Handoff

## 2026-12-15 圣诞雪地 v3 与全本地协作规则

- **跨对话同步准绳**：[2026-12-15 进度同步](docs/SYNC_STATUS_2026_12_15.md)、[分工接口契约](docs/BASE_SPLIT_CONTRACT.md) 与 [最终尺寸规范](docs/FINAL_DIMENSIONS.md)。
- **工程执行铁律**：全面停用外部 `codex` / `Claude X` CLI；所有代码、CAD、测试与发布均由 Antigravity 本机模型原生完成（小任务可调用 `flash` 子代理）。
- **圣诞 v3 最新基线**：`80 × 90 mm` 洁净矩形底盘（`3/9` 侧墙内收至 `X = ±16.20 mm`）、重建贴墙内圈雪堆、独立第 3 盘雪人、`R = 2.0 mm` 转角铭牌；A1 mini 7 盘工程位于 [3d-base/christmas-v3/](3d-base/christmas-v3/)，线上工坊 [base-studio.html](base-studio.html) 默认打开圣诞场景。

## 2026-12-09 最终尺寸锁死与 3D 打印底座

9 片 / 8 件套以[最终尺寸规范](docs/FINAL_DIMENSIONS.md)和[工程图](docs/assets/final_pin_dimensions.jpg)为唯一准绳，[最终尺寸 JSON](specs/final-locked-2026-12-09.json)为结构化记录。V0.12 参数化文件与下方发布、设计记录均为历史参考，不覆盖最终尺寸，也不构成本阶段的发布授权。

[底座工坊](base-studio.html)保留交互建模与 STL 导出；[3D 打印底座与测试件](3d-base/)面向 Bambu Lab A1 mini，采用凹槽固定、免拆蝴蝶扣。本阶段底座仅纳入 4 片墙体和 3 枚角色小 Pin，不含屋顶 12。

## Stage Complete: 2026-10-10

The owner accepted metal 9 V02 and the repaired 12 V02 for this stage and requested website synchronization and GitHub publication. Current metal assets: `2026-10-10-metal-clean-rebuild/badge-9-v02-clean-balanced.png` and `badge-12-v02-even-silver.png`. Keep 1 V03, 3 V05, 6 V01 and all three puzzle role palettes unchanged. The homepage and 3D metal collection now use the reviewed images. Do not generate further revisions without a new request. V0.12 geometry is unchanged and productionReady remains false.

Publish the current working website and necessary collection resources, not the old GitHub website design. The OneDrive checkout has a damaged internal checkpoint ref; use the clean publication checkout `/Users/heisei/.codex/worktrees/pin-stage-publish-20261010` rather than deleting refs or resetting the source repository. Preserve unrelated local modifications. The historical task override below records the earlier generation phase.

## Latest Task Override: 2026-10-10

Read `docs/handoff-2026-10-10-metal-quality.md` FIRST. It supersedes historical visual directions below wherever they conflict.
The active task is to regenerate ONLY metal badges 9 and 12 through the ChatGPT WEBSITE, rebuilding pristine materials from clean earlier references in fresh conversations. Badge 3 V05 is accepted and must not change; preserve 1 V03 and 6 V01 too. Latest 9 V06 and 12 V04 were rejected for material quality, not principally layout. Do not feed those degraded images back as edit inputs.
Keep the selected broad silver rim with engraved text, low-saturation blue, small original house mascots and their original poses. Wall lettering is ivory raised type, NOT black; roof 12 background and lettering are orange. Current balanced 3/9 typography overrides the old blanket 50% rule.
The owner has authorized routine browser/computer operations without repeated permission questions. If the required tool is missing, report a connection blocker, not missing authorization. Do not silently substitute internal image generation, API or another provider for the requested webpage workflow. No new images have been generated for the 2026-10-10 task yet.
Preserve the website until replacement images are reviewed. Do not publish, commit unrelated changes or overwrite historical images. Approved V0.12 geometry remains immutable.

## Historical Series Guidance

Read `项目核心规范与Agent协作指南.md` and `specs/approved/house-v012.json` before design or geometry work.
The project owner approved V0.12 dimensions on 2026-10-07. Do not use historical 28x34 mm dimensions or workbench defaults.
The current phase is series development for badges 3, 6, 9 and 12, following the selected numeral 1 visual baseline: `designs/number-one/2026-10-08-kahn-refinement/04-smooth-arch-left-aligned-type.png`.
Read `docs/design-system-2026-10-08.md` and `docs/next-stage-generation.md` before generating. The owner selected this style on 2026-10-08; it is not an approved manufacturing drawing or outline.
Generate badges individually. Schemes 2 and 5 from 2026-10-07 are historical preferences, not current directions. Use the selected numeral 1 image only as a series style reference; use the target badge's approved SVG for geometry. Do not mix historical styles or copy numeral 1 onto other badges.
Use smooth orange/blue/ivory enamel and polished silver structure. Current lettering and blue saturation follow the latest task override above, not the historical black-lettering prompts. Keep aws / UG / LEADER left-aligned, with LEADER scaled to UG's width. Do not restore stone texture, masonry seams, stairs or tiny windows.
AI generation cannot guarantee precise outlines. Define final boundaries with approved SVG paths; change only interior artwork.
Preserve original images and unknown local changes. `output/` contains temporary tests, not published design assets.
Do not generate images, alter the website or publish changes unless requested for that stage. Preserve historical records rather than treating their old prompts as current instructions.
Use `node scripts/export-approved.mjs` to regenerate approved contours. Review any legacy site generator before it overwrites unified pages.
