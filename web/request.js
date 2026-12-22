"use strict";
const Net = {
  async json(path, options = {}) {
    const controller = new AbortController();
    const write = options.method === 'POST';
    const timer = setTimeout(() => controller.abort(), write ? 120000 : 20000);
    try {
      const response = await fetch(path, {...options, signal: controller.signal});
      let result;
      try { result = await response.json(); }
      catch { throw Error('服务返回异常，请刷新页面后重试'); }
      if (!response.ok) {
        const error = Error(result.error || '请求失败，请稍后重试');
        error.code = result.code;
        throw error;
      }
      return result;
    } catch (error) {
      if (error.name === 'AbortError' || error instanceof TypeError)
        throw Error(write ? '连接中断或超时，操作可能仍在执行；请刷新核对结果后再操作' : '暂时无法连接本地服务，请确认服务已启动后重试');
      throw error;
    } finally { clearTimeout(timer); }
  }
};
if (typeof module !== 'undefined') module.exports = Net;
