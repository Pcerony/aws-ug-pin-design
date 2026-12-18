(function (root, factory) {
  const config = factory();
  if (typeof module === 'object' && module.exports) module.exports = config;
  else root.AWSUGAcquisitionRules = config;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  return {
    checkinSteps: [
      {
        step: 1,
        milestone: '第 1 步 · 1 个月',
        reward: '1 前山墙 + 后左地皮',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-1-style-reference.png'
      },
      {
        step: 2,
        milestone: '第 2 步 · 3 个月',
        reward: '3 右侧墙 + 后中地皮',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-3-v02-block-joints-small-type.png'
      },
      {
        step: 3,
        milestone: '第 3 步 · 6 个月',
        reward: '6 后山墙 + 后右地皮',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-6-v03-relocated-joint.png'
      },
      {
        step: 4,
        milestone: '第 4 步 · 9 个月',
        reward: '9 左侧墙 + 前左地皮',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-9-v02-block-joints-small-type.png'
      },
      {
        step: 5,
        milestone: '第 5 步 · 12 个月',
        reward: '12 屋顶 + 前中地皮',
        image: 'designs/house-series/2026-10-09-block-puzzle-branch/badge-12-v02-block-joints-small-type.png'
      },
      {
        step: 6,
        milestone: '第 6 步 · 全勤成屋',
        reward: '完整 6/6 + 定制铭牌',
        image: 'designs/accessories/2027-house-roles/leader.png'
      }
    ],
    ecosystemPillars: [
      {
        id: 'open-source',
        title: '开源共创',
        desc: '开放底座接口，支持社区自创主题'
      },
      {
        id: 'points',
        title: '积分兑换',
        desc: '社区积分兑换个性底座与限定件'
      },
      {
        id: 'seasonal',
        title: '期间限定',
        desc: '云端、新圣诞、花园及未来限定版'
      }
    ]
  };
});
