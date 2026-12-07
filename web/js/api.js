const prefix = '/api/steadiness';

export async function request(route, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
  };
  let response;
  try {
    response = await fetch(prefix + route, options);
  } catch {
    throw new Error('无法连接稳界服务。');
  }
  const result = await response.json();
  if (!response.ok) throw new Error(result.message || '请求失败。');
  return result;
}
