// Native IPC only. Bound active work and discard aborted queued requests.
const desktopReady = new Promise(resolve => {
    if (window.pywebview && window.pywebview.api) resolve();
    else window.addEventListener('pywebviewready', resolve, {once: true});
});
const desktopQueue = [];
let desktopActive = 0;
let desktopAvailable = false;
desktopReady.then(() => { desktopAvailable = true; pumpDesktopQueue(); });
function pumpDesktopQueue() {
    while (desktopAvailable && desktopActive < 6 && desktopQueue.length) {
        const task = desktopQueue.shift();
        if (task.signal && task.signal.aborted) { task.abort(); continue; }
        desktopActive++;
        Promise.resolve().then(() => window.pywebview.api.request(task.path, task.method, task.body))
            .then(result => task.resolve(new Response(result.body, {
                status: result.status, headers: {'Content-Type': 'application/json'}
            })))
            .catch(task.reject)
            .finally(() => {
                task.cleanup();
                desktopActive--;
                pumpDesktopQueue();
            });
    }
}
window.fetch = function(path, options = {}) {
    return new Promise((resolve, reject) => {
        const signal = options.signal;
        const task = {
            path: String(path), method: (options.method || 'GET').toUpperCase(),
            body: options.body || null, signal, resolve, reject,
            cleanup: () => { if (signal) signal.removeEventListener('abort', task.abort); },
            abort: () => {
                const index = desktopQueue.indexOf(task);
                if (index >= 0) desktopQueue.splice(index, 1);
                task.cleanup();
                reject(new DOMException('请求已取消', 'AbortError'));
            }
        };
        if (signal && signal.aborted) return task.abort();
        if (desktopQueue.length >= 64) return reject(new Error('任务繁忙，请稍后重试'));
        if (signal) signal.addEventListener('abort', task.abort, {once: true});
        desktopQueue.push(task);
        pumpDesktopQueue();
    });
};
document.addEventListener('click', async event => {
    const link = event.target.closest('a[href]');
    if (!link) return;
    event.preventDefault();
    const url = link.getAttribute('href');
    if (!url || !url.startsWith('https://')) return;
    await desktopReady;
    try { await window.pywebview.api.open_link(url); }
    catch (error) { alert('无法打开资料：' + error.message); }
});
