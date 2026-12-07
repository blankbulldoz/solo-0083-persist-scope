export const opName = {read: '读取', write: '写入', fua: '强制落稳', flush: '同步', drain: '预算回写', cut: '模拟掉电'};
export const causeName = {evict: '淘汰', through: '直写', fua: '强制', flush: '同步', drain: '预算'};
export const modeName = {back: '易失回写', through: '直写落稳'};
export const placeName = {dirty: '易失', clean: '干净缓存', absent: '仅介质'};
export const versionName = version => version.write ?? '初始映像';
export const verdictName = {honored: '履约', breached: '违约', superseded: '被取代', absent: '标记缺席', pending: '待提交'};
export const triggerName = {commit: '标记落稳', cut: '掉电重判', read: '重新读取', supersede: '标记被改写'};
export const kindName = {pending: '未落稳', replaced: '被取代'};
