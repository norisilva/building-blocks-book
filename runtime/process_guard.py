"""Ties child processes to the life of this process, so a killed parent leaves no orphan.

Windows: a Job Object with KILL_ON_JOB_CLOSE; the kernel closes the job handle when this process ends,
however it ends. Linux: PR_SET_PDEATHSIG in the child. Other POSIX systems have no such hook; there the
children are stopped only on an orderly shutdown (Ctrl+C, SIGTERM).
"""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
from typing import Any

IS_WINDOWS = os.name == "nt"
IS_LINUX = sys.platform.startswith("linux")
_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
_PR_SET_PDEATHSIG = 1


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _kernel32() -> Any:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    return kernel32


def _die_with_parent() -> None:
    """Runs in the Linux child before exec: ask the kernel for SIGKILL when the parent dies."""
    ctypes.CDLL(None, use_errno=True).prctl(_PR_SET_PDEATHSIG, signal.SIGKILL)


class ChildGuard:
    """Owns what keeps the children bound to this process; one per environment."""

    def __init__(self) -> None:
        self._kernel32 = _kernel32() if IS_WINDOWS else None
        self._job = self._create_kill_on_close_job() if IS_WINDOWS else None

    def popen_options(self) -> dict[str, Any]:
        return {"preexec_fn": _die_with_parent} if IS_LINUX else {}

    def adopt(self, child: subprocess.Popen[Any]) -> None:
        if self._job is None:
            return
        assigned = self._kernel32.AssignProcessToJobObject(self._job, int(child._handle))
        if not assigned and child.poll() is None:
            raise ctypes.WinError(ctypes.get_last_error())

    def close(self) -> None:
        if self._job is not None:
            self._kernel32.CloseHandle(self._job)
            self._job = None

    def _create_kill_on_close_job(self) -> int:
        job = self._kernel32.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _ExtendedLimitInformation()
        limits.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        configured = self._kernel32.SetInformationJobObject(
            job, _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION, ctypes.byref(limits), ctypes.sizeof(limits)
        )
        if not configured:
            raise ctypes.WinError(ctypes.get_last_error())
        return job
