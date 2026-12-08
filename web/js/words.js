export const opName = {read: '读取', write: '写入', fua: '强制落稳', flush: '同步', drain: '预算回写', cut: '模拟掉电'};
export const causeName = {evict: '淘汰', through: '直写', fua: '强制', flush: '同步', drain: '预算'};
export const modeName = {back: '易失回写', through: '直写落稳'};
export const placeName = {dirty: '易失', clean: '干净缓存', absent: '仅介质'};
export const classLabel = {coalesced: '合并取代', 'stable-overwritten': '已落稳再覆盖',
  'stable-intact': '仍在介质', pending: '尚在易失', lost: '掉电遗失'};
export const confirmationName = {volatile: '易失确认', through: '直写确认', fua: '强制确认'};
export const versionName = version => version.write ?? '初始映像';
