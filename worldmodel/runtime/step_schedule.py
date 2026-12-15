"""仅为实时单拍请求申请 macOS 线程调度，空闲补算沿用普通调度。"""

from contextlib import contextmanager, nullcontext
import ctypes
from functools import cache
import sys

from worldmodel.schema.units import TICK_RATE


_STANDARD = 1
_TIME_CONSTRAINT = 2


@cache
def _mach():
    if sys.platform != "darwin":
        return None
    try:
        lib = ctypes.CDLL(None)
        lib.pthread_self.restype = ctypes.c_void_p
        lib.pthread_mach_thread_np.argtypes = [ctypes.c_void_p]
        lib.pthread_mach_thread_np.restype = ctypes.c_uint
        lib.thread_policy_get.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_int)]
        lib.thread_policy_set.argtypes = [ctypes.c_uint, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
        scale = (ctypes.c_uint * 2)()
        if lib.mach_timebase_info(scale) or not all(scale):
            return None
    except (AttributeError, OSError):
        return None
    # Mach 使用硬件时钟单位。每拍预计计算 5 毫秒，允许抢占，目标 8 毫秒。
    timing = (1_000_000_000 // TICK_RATE, 5_000_000, 8_000_000)
    policy = (ctypes.c_uint * 4)(*(ns * scale[1] // scale[0] for ns in timing), 1)
    return lib, policy


@contextmanager
def _periodic(lib, policy):
    port = lib.pthread_mach_thread_np(lib.pthread_self())
    timeshare = ctypes.c_int()
    count = ctypes.c_uint(1)
    default = ctypes.c_int()
    result = lib.thread_policy_get(port, _STANDARD, ctypes.byref(timeshare),
                                   ctypes.byref(count), ctypes.byref(default))
    # 调用方已使用专用调度或系统拒绝申请时保留原策略。
    if result or default.value or not timeshare.value or lib.thread_policy_set(port, _TIME_CONSTRAINT, policy, 4):
        yield
        return
    try:
        yield
    finally:
        if lib.thread_policy_set(port, _STANDARD, None, 0):
            raise RuntimeError("世界步结束后无法恢复标准线程调度")


def step_schedule(realtime):
    mach = _mach() if realtime else None
    return _periodic(*mach) if mach else nullcontext()
