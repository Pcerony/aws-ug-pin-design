(function (root, factory) {
  const config = factory();
  if (typeof module === 'object' && module.exports) module.exports = config;
  else root.AWSUGAcquisitionRules = config;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  /**
   * AWS UG Pin 获取机制与底座集齐配置（单一数据源）
   * 规则文本确定后，直接替换各 step 的 title / reward / rule 即可上线，无需修改页面结构。
   */
  return {
    previewMode: true,
    previewBadge: '6 步打卡示例',
    previewHint: '当前为发布会规则示例；正式条件确定后仅更新 assets/js/acquisition-rules.js 即可无缝上线。',
    checkinSteps: [
      {
        step: 1,
        code: '01',
        tileIndex: 0,
        tileLabel: '后左',
        milestone: '第 1 步 · 1 个月',
        reward: '1 前山墙 + 后左地皮',
        rule: '示例：首次参与社区活动打卡，解锁前山墙与首片「后左」底座。',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-1-style-reference.png'
      },
      {
        step: 2,
        code: '02',
        tileIndex: 1,
        tileLabel: '后中',
        milestone: '第 2 步 · 3 个月',
        reward: '3 右侧墙 + 后中地皮',
        rule: '示例：连续阶段打卡共建社区，解锁右侧墙与「后中」底座。',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-3-v02-block-joints-small-type.png'
      },
      {
        step: 3,
        code: '03',
        tileIndex: 2,
        tileLabel: '后右',
        milestone: '第 3 步 · 6 个月',
        reward: '6 后山墙 + 后右地皮',
        rule: '示例：累计半程分享或协作，解锁后山墙与「后右」底座。',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-6-v03-relocated-joint.png'
      },
      {
        step: 4,
        code: '04',
        tileIndex: 3,
        tileLabel: '前左',
        milestone: '第 4 步 · 9 个月',
        reward: '9 左侧墙 + 前左地皮',
        rule: '示例：持续深度参与话题与组织，解锁左侧墙与「前左」底座。',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-9-v02-block-joints-small-type.png'
      },
      {
        step: 5,
        code: '05',
        tileIndex: 4,
        tileLabel: '前中',
        milestone: '第 5 步 · 12 个月',
        reward: '12 屋顶 + 前中地皮',
        rule: '示例：达成年度核心里程碑，解锁合页屋顶与「前中」底座。',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-12-v02-block-joints-small-type.png'
      },
      {
        step: 6,
        code: '06',
        tileIndex: 5,
        tileLabel: '前右',
        milestone: '第 6 步 · 全勤成屋',
        reward: '完整 6/6 底座 + 定制铭牌',
        rule: '示例：完成全部 6 步打卡，6 片独立底座合围为完整 3D 打印底座，并可定制转角铭牌。',
        image: 'designs/accessories/2027-house-roles/leader.png'
      }
    ],
    ecosystemPillars: [
      {
        id: 'open-source',
        icon: 'code-2',
        title: '开源共创',
        desc: '后期全面开放底座接口与 3D 设计工程，社区成员可自行设计主题地皮。'
      },
      {
        id: 'points',
        icon: 'award',
        title: '积分兑换',
        desc: '支持使用社区积分兑换个性化底座与限定配件。'
      },
      {
        id: 'seasonal',
        icon: 'sparkles',
        title: '期间限定',
        desc: '定期推出节日或大会期间限定底座（如云端、新圣诞、花园及未来限定版）。'
      }
    ]
  };
});
