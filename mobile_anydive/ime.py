import asyncio
import base64
import re
from time import monotonic

PACKAGE = "com.github.uiautomator"
KEYBOARD = PACKAGE + "/.AdbKeyboard"
APK = "/opt/androidworld/runtime/extra/uiautomator2/assets/app-uiautomator.apk"
APK_SHA256 = "6f85594700ad96de89d012b3767049c2c6988510b68b31b439dd2a6dd93a30c9"


async def ensure_keyboard(device):
    async def package_path():
        out = await device.call("shell", f"pm path {PACKAGE} || true")
        return out.decode().strip().removeprefix("package:").splitlines()

    paths = await package_path()
    if not paths:
        try:
            await device.call("install", APK, timeout=45)
        except RuntimeError as exc:
            raise RuntimeError(
                "无法安装镜像自带的 Unicode 输入法，请检查 UML 环境"
            ) from exc
        paths = await package_path()
    if len(paths) != 1 or not paths[0].startswith("/data/app/"):
        raise RuntimeError("无法定位 Unicode 输入法")
    digest = await device.shell("sha256sum", paths[0])
    if digest.partition(" ")[0] != APK_SHA256:
        raise RuntimeError("Unicode 输入法版本与镜像不匹配，未启用")


async def input_state(device):
    data = await device.call(
        "shell",
        "dumpsys input_method | grep -E '^  (mCurFocusedWindow=|mCurId=|mInputStarted=)'",
    )
    window = re.search(rb"mCurFocusedWindow=(\S+)", data)
    ready = (
        f"mCurId={KEYBOARD} ".encode() in data
        and b"mBoundToMethod=true" in data
        and b"mInputStarted=true" in data
    )
    return (window[1] if window else None), ready


async def insert_unicode(device, text, guard):
    original = await device.shell("settings", "get", "secure", "default_input_method")
    enabled = (await device.shell("ime", "list", "-s")).splitlines()
    window, _ = await input_state(device)
    if original not in enabled or not window or window == b"null":
        raise RuntimeError("未找到活动输入窗口，已暂停")
    guard()
    try:
        if KEYBOARD not in enabled:
            await device.shell("ime", "enable", KEYBOARD)
        if original != KEYBOARD:
            await device.shell("ime", "set", KEYBOARD)
        deadline = monotonic() + 6
        while True:
            active, ready = await input_state(device)
            guard()
            if active != window:
                raise RuntimeError("输入窗口已切换，未发送文本")
            if ready:
                break
            if monotonic() >= deadline:
                raise RuntimeError("输入法未连接到文本框，请重新聚焦")
            await asyncio.sleep(0.12)
        payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
        reply = await device.shell(
            "am",
            "broadcast",
            "--user",
            "current",
            "-p",
            PACKAGE,
            "-a",
            "ADB_KEYBOARD_INPUT_TEXT",
            "--es",
            "text",
            payload,
        )
        if not re.search(r"Broadcast completed: result=-1\b", reply):
            raise RuntimeError("输入法没有确认写入，已停止以免重复输入")
    finally:
        if original != KEYBOARD:
            await device.shell("ime", "set", original)
        if KEYBOARD not in enabled:
            await device.shell("ime", "disable", KEYBOARD)
