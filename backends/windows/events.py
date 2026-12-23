"""Windows Event Log queries. A failed query is never evidence of stability."""
import ctypes
import re
import time
from ctypes import wintypes
from datetime import datetime, timezone
from functools import lru_cache


@lru_cache(maxsize=1)
def _api():
    api = ctypes.WinDLL("wevtapi.dll", use_last_error=True, winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
    handle, dword = wintypes.HANDLE, wintypes.DWORD
    api.EvtQuery.argtypes = [handle, wintypes.LPCWSTR, wintypes.LPCWSTR, dword]
    api.EvtQuery.restype = handle
    api.EvtNext.argtypes = [handle, dword, ctypes.POINTER(handle), dword, dword, ctypes.POINTER(dword)]
    api.EvtNext.restype = wintypes.BOOL
    api.EvtRender.argtypes = [handle, handle, dword, dword, ctypes.c_void_p, ctypes.POINTER(dword), ctypes.POINTER(dword)]
    api.EvtRender.restype = wintypes.BOOL
    api.EvtClose.argtypes = [handle]
    api.EvtClose.restype = wintypes.BOOL
    return api


def _matches(channel: str, xpath: str, *, oldest=False) -> bool:
    api = _api()
    result = api.EvtQuery(None, channel, xpath, 0x101 if oldest else 0x201)  # channel path + direction
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        event, count = wintypes.HANDLE(), wintypes.DWORD()
        if not api.EvtNext(result, 1, ctypes.byref(event), 1500, 0, ctypes.byref(count)):
            error = ctypes.get_last_error()
            if error == 259:  # ERROR_NO_MORE_ITEMS
                return False
            raise ctypes.WinError(error)
        if not event or count.value != 1:
            raise OSError("Unvollständige Antwort des Windows-Ereignisprotokolls.")
        api.EvtClose(event)
        return True
    finally:
        api.EvtClose(result)


def _xml(event) -> str:
    size, used, count = 32768, wintypes.DWORD(), wintypes.DWORD()
    while True:
        text = ctypes.create_unicode_buffer(size)
        if _api().EvtRender(None, event, 1, ctypes.sizeof(text), text, ctypes.byref(used), ctypes.byref(count)):
            return text.value
        error = ctypes.get_last_error()
        if error != 122 or ctypes.sizeof(text) >= used.value:  # ERROR_INSUFFICIENT_BUFFER
            raise ctypes.WinError(error)
        size = used.value // ctypes.sizeof(ctypes.c_wchar) + 2


def _report_id(xml: str) -> str:
    match = re.search(r"<Data[^>]*>\s*\{?([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\}?\s*</Data>", xml)
    if match:
        return match[1].casefold()
    # A report without an id can not be recognized again. Its own record number makes it new.
    record = re.search(r"<EventRecordID>(\d+)</EventRecordID>", xml)
    return f"record {record[1] if record else xml}"


def _reports(when: str) -> set:
    """Ids of the GPU timeouts that Windows Error Reporting logged in this period."""
    api = _api()
    query = (f"*[System[TimeCreated[@SystemTime {when}] and EventID=1001 and Provider[@Name='Windows Error Reporting']] "
             "and EventData[Data='LiveKernelEvent' and (Data='116' or Data='117' or Data='141' or Data='142')]]")
    result = api.EvtQuery(None, "Application", query, 0x101)
    if not result:
        raise ctypes.WinError(ctypes.get_last_error())
    found = set()
    try:
        while True:
            batch, count = (wintypes.HANDLE * 64)(), wintypes.DWORD()
            if not api.EvtNext(result, len(batch), batch, 10000, 0, ctypes.byref(count)):
                error = ctypes.get_last_error()
                if error == 259:  # ERROR_NO_MORE_ITEMS
                    return found
                raise ctypes.WinError(error)
            try:
                found.update(_report_id(_xml(event)) for event in batch[:count.value])
            finally:
                for event in batch[:count.value]:
                    api.EvtClose(event)
    finally:
        api.EvtClose(result)


_known = None


def _timeout(start: str) -> bool:
    """Windows logs pending reports again after every boot and upload, with a new time. Only an unknown id is a new timeout."""
    global _known
    if _known is None:
        # The first call comes before any load. Later calls only read the short period unless a new id shows up.
        _known = _reports(f"< '{start}'")
    found = _reports(f">= '{start}'")
    if found - _known:
        _known |= _reports(f"< '{start}'")
    return bool(found - _known)


def check_health(since: float) -> None:
    try:
        # A fresh transaction must not immediately re-enter a recent TDR.
        now = time.time()
        if since > now + 1:
            raise RuntimeError("Systemzeit während der Prüfung zurückgesprungen.")
        start = datetime.fromtimestamp(min(since, now - 60), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
        time_filter = f"TimeCreated[@SystemTime >= '{start}']"
        # Query raw provider IDs. Text strings in event descriptions depend on the Windows locale.
        for channel, event, reason in (
            ("System", lambda: _matches("System", f"*[System[{time_filter} and ("
             "(EventID=4101 and Provider[@Name='Display']) or "
             "(EventID=41 and Provider[@Name='Microsoft-Windows-Kernel-Power']) or "
             "((Level=1 or Level=2) and Provider[@Name='amdkmdag' or @Name='amdwddmg' or "
             "@Name='amduw' or @Name='Microsoft-Windows-WHEA-Logger'])"
             ")]]"), "Treiber-Reset (TDR), Stromausfall oder schwerer Hardwarefehler"),
            ("Application", lambda: _timeout(start), "GPU-Timeout (LiveKernelEvent)"),
        ):
            if event():
                raise RuntimeError(f"{reason} im Windows-Ereignisprotokoll. Weitere Tests gestoppt.")
            # Empty, truncated and recently cleared logs cannot prove the monitored interval.
            if not _matches(channel, f"*[System[TimeCreated[@SystemTime <= '{start}']]]", oldest=True):
                raise RuntimeError(f"Windows-Protokoll {channel} deckt den Prüfzeitraum nicht ab.")
    except (OSError, ValueError, OverflowError) as err:
        raise RuntimeError(f"Windows-Ereignisprotokoll nicht prüfbar. System und Anwendung prüfen. {err}") from err
