"""后台任务：发布/启动这类慢动作放到线程里跑，前端按 job id 轮询进度。

状态只活在本进程内；控制台重启后旧 job 消失，前端会拿到 not_found，
这比把半截状态写进 ``~/.panweb`` 更干净。
"""
import threading
import time
import uuid

from .errors import PanwebError

MAX_JOBS = 20
REQUEST_TTL = 30 * 60
_SNAPSHOT_TTL = 30 * 60
_JOBS = {}
_FLIGHT = {}
_REQUEST_JOBS = {}
_SNAPSHOTS = {}
_LOCK = threading.RLock()


def _expire_requests_locked(now):
    for request, (job_id, created) in list(_REQUEST_JOBS.items()):
        if now - created > REQUEST_TTL:
            _REQUEST_JOBS.pop(request, None)
    for job_id, (_, created) in list(_SNAPSHOTS.items()):
        if now - created > _SNAPSHOT_TTL:
            _SNAPSHOTS.pop(job_id, None)


def _evict_locked():
    """只淘汰终态任务；全在跑宁可暂时超限，也不能把轮询中的 job 弄丢。"""
    overflow = len(_JOBS) - MAX_JOBS
    if overflow <= 0:
        return
    for job_id in list(_JOBS):
        if overflow <= 0:
            break
        if _JOBS[job_id]["done"]:
            state = _JOBS.pop(job_id)
            _SNAPSHOTS[job_id] = (dict(state, steps=list(state["steps"])),
                                  time.monotonic())
            overflow -= 1


def start(kind, fn, key=None, request_id=None):
    """跑 ``fn(progress)``，返回 job id；异常收敛成错误 JSON，不吞掉。

    传入 ``key``（如端口/目录）时对同 kind/target 做 single-flight：
    运行中的重复请求直接复用同一个 job，避免同一应用被并发发布两次。
    ``request_id`` 在保留窗口内幂等，网络重试即使等到终态也复用原任务。
    """
    single = (kind, str(key)) if key is not None else None
    request = ((kind, request_id)
               if isinstance(request_id, str) and request_id else None)
    with _LOCK:
        now = time.monotonic()
        _expire_requests_locked(now)
        if request:
            existing_id = _REQUEST_JOBS.get(request, (None, 0))[0]
            if existing_id:
                return existing_id
        if single:
            existing = _JOBS.get(_FLIGHT.get(single))
            if existing and not existing["done"]:
                if request:
                    _REQUEST_JOBS[request] = (existing["id"], now)
                return existing["id"]
        job_id = uuid.uuid4().hex[:8]
        state = {"id": job_id, "kind": kind, "step": "准备中…", "steps": [],
                 "done": False, "ok": None, "result": None, "error": None,
                 "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                 "elapsed": 0.0}
        _JOBS[job_id] = state
        if single:
            _FLIGHT[single] = job_id
        if request:
            _REQUEST_JOBS[request] = (job_id, now)
        _evict_locked()

    def progress(message):
        with _LOCK:
            state["step"] = message
            if not state["steps"] or state["steps"][-1] != message:
                state["steps"].append(message)

    def run():
        began = time.time()
        try:
            result = fn(progress)
        except PanwebError as e:
            with _LOCK:
                state.update(ok=False, error=e.to_dict()["error"])
        except Exception as e:  # noqa: BLE001  后台线程不能把异常漏给解释器
            with _LOCK:
                state.update(ok=False, error={
                    "type": "internal_error", "message": str(e)})
        else:
            with _LOCK:
                state.update(ok=True, result=result)
        finally:
            with _LOCK:
                state.update(done=True, elapsed=round(time.time() - began, 1),
                             step="完成")
                if single and _FLIGHT.get(single) == job_id:
                    _FLIGHT.pop(single, None)

    threading.Thread(target=run, daemon=True,
                     name="panweb-job-%s" % job_id).start()
    return job_id


def get(job_id):
    """拿一份快照，避免调用方直接改内部状态。"""
    with _LOCK:
        snapshot = _SNAPSHOTS.get(job_id)
        state = _JOBS.get(job_id) or (snapshot[0] if snapshot else None)
        if not state:
            return None
        return dict(state, steps=list(state["steps"]))
