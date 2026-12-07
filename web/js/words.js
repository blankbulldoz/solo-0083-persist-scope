export const opName = {read: '读取', write: '写入', fua: '强制落稳', flush: '同步', drain: '预算回写', cut: '模拟掉电'};
export const causeName = {evict: '淘汰', through: '直写', fua: '强制', flush: '同步', drain: '预算', spill: '缓冲腾位'};
export const modeName = {back: '易失回写', through: '直写落稳', persist: '持久受保护'};
export const placeName = {dirty: '易失', clean: '干净缓存', absent: '仅介质', protected: '受保护'};
export const sourceName = {cache: '读缓存命中', medium: '介质读取', buffer: '受保护缓冲'};
export const versionName = version => version.write ?? '初始映像';
