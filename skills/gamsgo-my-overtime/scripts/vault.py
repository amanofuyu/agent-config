"""仅使用当前系统用户的凭据库，不从明文文件、命令行或环境变量读取凭据。"""
import ctypes as c
import json
import re
import sys

SERVICE = "gamsgo-my-overtime.work.v1"
ACCOUNT = "current-user"


class Problem(Exception):
    """可以直接向使用者展示的错误信息。"""


def valid_token(value):
    if not isinstance(value, str) or not re.fullmatch(r"ggw_pat_[a-zA-Z0-9_-]{20,160}", value):
        raise Problem("请从 Work 的「API 接入」复制完整的个人 API Token，不要复制遮罩、网址或登录凭据。")
    return value


def apple(action, raw):
    # 直接调用 Security.framework，避免凭据出现在进程参数或子进程输出中。
    sec = c.CDLL("/System/Library/Frameworks/Security.framework/Security")
    core = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr, u32, char = c.c_void_p, c.c_uint32, c.c_char_p
    common = [ptr, u32, char, u32, char]
    find = sec.SecKeychainFindGenericPassword
    find.argtypes = common + [c.POINTER(u32), c.POINTER(ptr), c.POINTER(ptr)]
    new = sec.SecKeychainAddGenericPassword
    new.argtypes = common + [u32, char, c.POINTER(ptr)]
    modify = sec.SecKeychainItemModifyAttributesAndData
    modify.argtypes = [ptr, ptr, u32, char]
    delete = sec.SecKeychainItemDelete
    delete.argtypes = [ptr]
    free = sec.SecKeychainItemFreeContent
    free.argtypes = [ptr, ptr]
    core.CFRelease.argtypes = [ptr]
    core.CFRelease.restype = None
    service, account = SERVICE.encode(), ACCOUNT.encode()
    args = (None, len(service), service, len(account), account)
    length, data, item = u32(), ptr(), ptr()

    def check(status):
        if status:
            raise Problem("系统钥匙串操作失败（%d）。请检查解锁状态和对本机 Python 的访问授权。" % status)

    try:
        read = action == "get"
        status = find(*args, c.byref(length) if read else None,
                      c.byref(data) if read else None, c.byref(item))
        if status == -25300:
            if action == "set":
                check(new(*args, len(raw), raw, None))
            return None
        check(status)
        if action == "set":
            check(modify(item, None, len(raw), raw))
        elif action == "delete":
            check(delete(item))
        elif read and data:
            return c.string_at(data, length.value)
    finally:
        if data:
            free(None, data)
        if item:
            core.CFRelease(item)


def windows(action, raw):
    from ctypes import wintypes as w
    ptr = c.c_void_p

    class Credential(c.Structure):
        _fields_ = [
            ("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
            ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME),
            ("CredentialBlobSize", w.DWORD), ("CredentialBlob", ptr),
            ("Persist", w.DWORD), ("AttributeCount", w.DWORD), ("Attributes", ptr),
            ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR),
        ]

    api = c.WinDLL("Advapi32.dll", use_last_error=True)
    cp = c.POINTER(Credential)
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(cp)]
    api.CredWriteW.argtypes = [cp, w.DWORD]
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    api.CredFree.argtypes = [ptr]
    api.CredFree.restype = None
    if action == "set":
        buf = c.create_string_buffer(raw)
        value = Credential(Type=1, TargetName=SERVICE, UserName=ACCOUNT,
                           CredentialBlobSize=len(raw), CredentialBlob=c.cast(buf, ptr),
                           Persist=2)  # CRED_PERSIST_LOCAL_MACHINE，仅限本机同一用户。
        if api.CredWriteW(c.byref(value), 0):
            return None
    elif action == "delete":
        if api.CredDeleteW(SERVICE, 1, 0):
            return None
    else:
        result = cp()
        if api.CredReadW(SERVICE, 1, 0, c.byref(result)):
            try:
                return c.string_at(result.contents.CredentialBlob, result.contents.CredentialBlobSize)
            finally:
                api.CredFree(result)
    code = c.get_last_error()
    if code == 1168 and action != "set":
        return None
    raise Problem("Windows 凭据管理器操作失败（%d）。请在自己的 Windows 账户内重试。" % code)


def store(action, raw=None):
    if action not in ("get", "set", "delete"):
        raise Problem("凭据操作无效。")
    try:
        if sys.platform == "darwin":
            return apple(action, raw)
        if sys.platform == "win32":
            return windows(action, raw)
    except (OSError, AttributeError, c.ArgumentError):
        raise Problem("系统凭据库不可用。未启用明文保存。") from None
    raise Problem("连接 Work 需要使用 macOS 或 Windows。")


def load():
    raw = store("get")
    if not raw:
        raise Problem("还没连接 Work。请本人在本机独立终端运行本技能的 setup 命令。")
    try:
        data = json.loads(raw)
        if type(data["uid"]) is int and data["uid"] > 0:
            return valid_token(data["token"]), data["uid"]
    except (ValueError, TypeError, KeyError):
        pass
    raise Problem("本机凭据不完整，请重新连接。")


def save(token, uid):
    raw = json.dumps({"token": valid_token(token), "uid": uid}).encode("ascii")
    store("set", raw)
    if load() != (token, uid):
        raise Problem("系统凭据读回未通过，请检查凭据库。")
