export const opName = {read: '读取', write: '写入', fua: '强制落稳', flush: '同步', drain: '预算回写', cut: '模拟掉电'};
export const causeName = {evict: '淘汰', through: '直写', fua: '强制', flush: '同步', drain: '预算'};
export const modeName = {back: '易失回写', through: '直写落稳'};
export const admissionName = {lru: '完整 LRU 准入', reuse: '重访确认准入'};
export const decisionName = {hit: '缓存命中', admit: '准入缓存', bypass: '旁路未纳管'};
export const reasonName = {
  'shared-lru': '命中共享 LRU',
  'shared-lru-miss': '缺失即完整准入',
  'resident-lru': '驻留命中并提升 LRU',
  'first-encounter-cold-scan': '首次冷读只记历史',
  'reread-confirmed': '历史确认重访后准入',
};
export const placeName = {dirty: '易失', clean: '干净缓存', absent: '仅介质'};
export const versionName = version => version.write ?? '初始映像';
