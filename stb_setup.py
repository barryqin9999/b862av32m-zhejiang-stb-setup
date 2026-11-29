#!/usr/bin/env python3
"""Interactive maintenance for an owner's B862AV3.2-M over an existing ADB connection."""

import argparse
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parent
MODEL = "B862AV3.2-M"
FIRMWARE = "Mobile/aosp_pineappleCMCC_province_nontee/pineappleCMCC:9/PD2A.190115.032/ANP-C2P-CMCC-20230523-210034:userdebug/"
APK = ROOT / "tvlauncher-1.6.2.apk"
APK_SHA = "baf6bb4be96862054b07a90053eca1fa8d9c40eeed4f4d8cc65e2a34ca50eb32"
LAUNCHER = "com.tvlauncher"
HOME = LAUNCHER + "/.MainActivity"
PRODUCT_CONFIG = "com.zte.android.productcfg"
FALLBACK_CLASS = PRODUCT_CONFIG + ".FallbackHome"
FALLBACK = PRODUCT_CONFIG + "/.FallbackHome"
DISTRIBUTION = (
    "com.homecdn.pdown", "com.homecdn.pservice", "com.komect.video.plive",
    "com.komect.video.pguard", "com.zte.helper", "com.cmcc.mid.softdetector",
    "com.android.chinamobile.migu.ott.ad.update",
)
OPERATOR = (
    "com.yst.whitebox", "com.chinamobile.middleware.auth",
    "com.android.chinamobile.zj.ott.adpro", "com.android.chinamobile.migu.ott.ad",
    "com.istv.appstore", *DISTRIBUTION, "com.zte.zteplayer",
    "com.xtest", "com.zjbb2025", "me.efesser.flauncher",
)
MANAGEMENT = ("com.tr069", "com.zznode.itms")
UPDATER = ("com.ztestb.updater", "com.ztestb.upgrade")
VOICE = ("com.iflytek.xiri", "com.iflytek.xiri2.system")
UNINSTALL = frozenset((*DISTRIBUTION, *MANAGEMENT, *UPDATER))
NATIVE_SERVICES = {"tr069": "原生 TR-069", "softdetector": "原生运营商探测服务"}
ALL_PACKAGES = (*OPERATOR, *MANAGEMENT, *UPDATER, *VOICE, LAUNCHER)
TASKS = (
    ("launcher", "安装 TV Launcher 并选择主页应用", True),
    ("operator", "卸载分发与上报应用，停用其他运营商应用和官方桌面回拉", True),
    ("management", "卸载 TR-069 / ITMS 应用并检查原生服务", True),
    ("updater", "卸载中兴升级应用", True),
    ("voice", "停用讯飞语音助手", False),
    ("dns", "核对并修正当前有线 DHCP 的 IPv4 / IPv6 DNS", True),
    ("adb", "检查 ADB 状态与重启后的维护连接", True),
    ("settings", "打开系统设置，在系统支持时由用户取消进入密码", True),
    ("reboot", "本次操作结束后立即重启测试", False),
)
ENABLED_STATES = {
    0: "default-state", 1: "enable", 2: "disable",
    3: "disable-user", 4: "disable-until-used",
}
COMPONENT = re.compile(r"[\w.]+/[\w.$]+", re.ASCII)
SERIAL = re.compile(r"[a-zA-Z0-9_.:%\[\]-]+", re.ASCII)


class SetupError(Exception):
    pass


class Adb:
    def __init__(self, executable):
        self.executable = executable
        self.serial = None

    def run(self, *args, device=False, timeout=20):
        command = [self.executable]
        if device:
            command.extend(("-s", self.serial))
        try:
            result = subprocess.run(
                [*command, *args], capture_output=True, text=True, encoding="utf-8",
                errors="replace", timeout=timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SetupError(f"ADB 无法完成 {args[0]}：{error}") from error
        if result.returncode:
            raise SetupError((result.stderr or result.stdout).strip() or f"{args[0]} 失败")
        return result.stdout.strip()

    def shell(self, *args, timeout=20):
        return self.run("shell", shlex.join(args), device=True, timeout=timeout)

    def prop(self, name):
        return self.shell("getprop", name)

    def devices(self):
        return {
            fields[0]: fields[1] for line in self.run("devices").splitlines()[1:]
            if len(fields := line.split()) >= 2 and SERIAL.fullmatch(fields[0])
        }


def endpoint(value):
    match = re.fullmatch(r"([0-9.]+)(?::([0-9]+))?", value)
    if not match:
        raise ValueError("请输入局域网 IPv4 地址或 IPv4:端口")
    host = ipaddress.IPv4Address(match[1])
    port = int(match[2] or 5555)
    if (not host.is_private or host.is_loopback or host.is_unspecified
            or host.is_multicast or host.is_reserved or not 1 <= port <= 65535):
        raise ValueError("地址或端口不在支持的局域网范围")
    return f"{host}:{port}"


def mdns_targets(output):
    targets = set()
    for line in output.splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1].rstrip(".") in ("_adb._tcp", "_adb-tls-connect._tcp"):
            try:
                targets.add(endpoint(fields[2]))
            except ValueError:
                continue
    return sorted(targets)


def choose_device(adb, args):
    if args.address:
        adb.serial = endpoint(args.address)
        devices = adb.devices()
        if devices.get(adb.serial) in (None, "offline"):
            print(adb.run("connect", adb.serial))
            devices = adb.devices()
    elif args.serial:
        if not SERIAL.fullmatch(args.serial) or args.serial.startswith("-"):
            raise SetupError("ADB 序列号格式不正确")
        adb.serial = args.serial
        devices = adb.devices()
    else:
        devices = adb.devices()
        try:
            ads = mdns_targets(adb.run("mdns", "services"))
        except SetupError:
            ads = []
        candidates = [(serial, state, False) for serial, state in devices.items()]
        candidates += [(address, "局域网 ADB 广播", True) for address in ads if address not in devices]
        if not candidates:
            raise SetupError("没有发现已开启调试的盒子。可用 --address 直接指定地址，或连接 USB。")
        for index, (serial, state, _) in enumerate(candidates, 1):
            print(f"  {index}. {serial}  {state}")
        if len(candidates) == 1 and not candidates[0][2]:
            selection = candidates[0]
        else:
            answer = input("选择自己的设备编号（回车退出） ").strip()
            if not answer.isdigit() or not 1 <= int(answer) <= len(candidates):
                raise SetupError("未选择设备")
            selection = candidates[int(answer) - 1]
        adb.serial, _, advertised = selection
        if advertised:
            print(adb.run("connect", adb.serial))
            devices = adb.devices()
    status = devices.get(adb.serial)
    if status == "unauthorized":
        raise SetupError("ADB 已开启，请在盒端确认这台电脑的连接授权。")
    if status != "device":
        raise SetupError("ADB 连接不可用，请核对设备地址、端口和当前连接。")


def identity(adb):
    model = adb.prop("ro.product.model")
    release = adb.prop("ro.build.version.release")
    if model != MODEL or release != "9":
        raise SetupError(f"检测到 {model or '未知型号'} / Android {release or '?'}，首版仅支持 {MODEL} / Android 9。")
    return {
        "model": model,
        "fingerprint": adb.prop("ro.build.fingerprint"),
        "hardware_serial": adb.prop("ro.serialno"),
    }


def confirmed(prompt):
    return input(prompt + " [y/N] ").strip().lower() == "y"


def menu():
    selected = {key for key, _, default in TASKS if default}
    while True:
        for index, (key, title, _) in enumerate(TASKS, 1):
            print(f"  {index}. [{'x' if key in selected else ' '}] {title}")
        response = input("输入编号切换（可空格分隔），回车预览，q 退出 ").strip()
        if not response:
            return selected
        if response.lower() == "q":
            return set()
        choices = response.split()
        if not all(choice.isdigit() and 1 <= int(choice) <= len(TASKS) for choice in choices):
            print("请输入菜单中列出的编号。")
            continue
        for index in {int(choice) for choice in choices}:
            selected.symmetric_difference_update({TASKS[index - 1][0]})


def home_component(adb):
    result = adb.shell("cmd", "package", "resolve-activity", "--brief", "--user", "0",
                       "-a", "android.intent.action.MAIN", "-c", "android.intent.category.HOME")
    return next((line for line in reversed(result.splitlines()) if COMPONENT.fullmatch(line)), None)


def launcher_home(component):
    return component in (HOME, f"{LAUNCHER}/{LAUNCHER}.MainActivity")


def installed_packages(adb):
    return {line[8:] for line in adb.shell("pm", "list", "packages", "--user", "0").splitlines()
            if line.startswith("package:")}


def enabled_state(adb, package):
    result = adb.shell("dumpsys", "package", package)
    match = re.search(r"^\s*User 0:.*?\benabled=([0-4])\b", result, re.MULTILINE)
    if not match:
        raise SetupError(f"无法读取 {package} 的用户 0 启用状态")
    return int(match[1])


def fallback_state(adb):
    output = adb.shell("dumpsys", "package", PRODUCT_CONFIG)
    if FALLBACK not in output and FALLBACK_CLASS not in output:
        return None
    user = re.search(r"(?m)^( +)User 0:[^\n]*\n((?:(?!^\1\S)[^\n]*\n?)*)", output)
    if not user:
        raise SetupError("无法读取官方 HOME 组件的用户 0 状态")
    for title, state in (("disabledComponents", 3), ("enabledComponents", 1)):
        section = re.search(rf"(?m)^( +){title}:\s*\n((?:\1 +[^\n]+\n?)*)", user[2])
        if section and FALLBACK_CLASS in {line.strip() for line in section[2].splitlines()}:
            return state
    return 0


def resolver(text):
    default = re.search(r"^\s*Default network:\s+(\d+)\s*$", text, re.MULTILINE)
    if not default:
        return None
    net_id = default[1]
    network = re.search(rf"^\s*{net_id}[ \t]+PHYSICAL[ \t]+eth0\s*$"
                        r"(.*?)(?=^\s*\d+[ \t]+[A-Z]+[ \t]|\Z)", text, re.MULTILINE | re.DOTALL)
    if not network:
        return None
    section = network[1]
    if re.search(r"^\s*No DNS servers defined\s*$", section, re.MULTILINE):
        return net_id, []
    addresses = re.search(r"^\s*DNS servers:[^\n]*\n((?:[ \t]+\S+[ \t]+[<\d][^\n]*\n)+)",
                          section + "\n", re.MULTILINE)
    if not addresses:
        return None
    try:
        return net_id, [str(ipaddress.ip_address(line.split()[0])) for line in addresses[1].splitlines()]
    except ValueError:
        return None


def lease_dns(props):
    if props.get("dhcp.eth0.result") != "ok":
        return None
    candidates = [(f"dhcp.eth0.dns{i}", 4) for i in (1, 2)]
    if props.get("dhcp6c.eth0.result") == "CONNECTED":
        candidates.extend((f"dhcp6c.eth0.dns{i}", 6) for i in (1, 2))
    result = []
    for prop, version in candidates:
        try:
            address = ipaddress.ip_address(props.get(prop, ""))
        except ValueError:
            continue
        if address.version != version or address.is_unspecified or address.is_multicast or address.is_loopback:
            continue
        scope = getattr(address, "scope_id", None)
        if scope and (scope != "eth0" or not address.is_link_local):
            continue
        value = str(address)
        if version == 6 and address.is_link_local and not scope:
            value += "%eth0"
        if value not in result:
            result.append(value)
    return result


def set_resolver(adb, net_id, addresses):
    if addresses:
        result = adb.shell("ndc", "resolver", "setnetdns", net_id, "", *addresses)
    else:
        result = adb.shell("ndc", "resolver", "clearnetdns", net_id)
    if not re.match(r"^200\b", result):
        raise SetupError(f"netd 未确认 DNS 写入：{result}")
    if resolver(adb.shell("dumpsys", "netd")) != (net_id, addresses):
        raise SetupError("DNS 写入之后的实际解析器状态与预期不同")


def network_snapshot(adb):
    return {
        "mode": adb.prop("persist.sys.ethernet.mode"),
        "private_dns": adb.shell("settings", "get", "global", "private_dns_mode"),
        "ip": adb.shell("ip", "addr", "show", "dev", "eth0"),
        "routes_v4": adb.shell("ip", "-4", "route", "show", "dev", "eth0"),
        "routes_v6": adb.shell("ip", "-6", "route", "show", "dev", "eth0"),
        "resolver": resolver(adb.shell("dumpsys", "netd")),
    }


def snapshot(adb, device, targets, check_fallback):
    present = installed_packages(adb)
    return {
        "format": 1, "device": device, "home": home_component(adb),
        "launcher_was_present": LAUNCHER in present,
        "states": {package: enabled_state(adb, package) for package in targets if package in present},
        "fallback": fallback_state(adb) if check_fallback else None,
        "network": network_snapshot(adb), "changes": [], "apk_backups": {},
    }


def save(path, state):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                     prefix="状态-", suffix=".tmp", delete=False) as output:
        json.dump(state, output, ensure_ascii=False, indent=2)
        output.write("\n")
    Path(output.name).replace(path)


def apply_home(adb, state, record):
    if hashlib.sha256(APK.read_bytes()).hexdigest() != APK_SHA:
        raise SetupError("TV Launcher APK 哈希与已核验版本不一致")
    if not state["launcher_was_present"]:
        record("launcher", LAUNCHER)
        response = adb.run("install", str(APK), device=True, timeout=100)
        if response.splitlines()[-1:] != ["Success"]:
            raise SetupError(response or "安装未成功")
    else:
        package = adb.shell("dumpsys", "package", LAUNCHER)
        if not re.search(r"^\s*versionName=1\.6\.2\s*$", package, re.MULTILINE):
            raise SetupError("已有其他版本的 TV Launcher，保留现有安装")
    response = adb.shell("am", "start", "--user", "0", "-W", "-n", HOME)
    if "Status: ok" not in response:
        raise SetupError(response or "桌面无法打开")
    if not state["launcher_was_present"]:
        input("请在电视上勾选主页应用并保存，完成后按回车 ")
    if not launcher_home(home_component(adb)):
        record("home", HOME)
        adb.shell("cmd", "package", "set-home-activity", "--user", "0", HOME)
    if not launcher_home(home_component(adb)):
        raise SetupError("新桌面未成为默认 HOME，暂停涉及桌面的清理")


def file_sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def backup_apks(adb, package, journal):
    dump = adb.shell("dumpsys", "package", package)
    version = re.search(r"^\s*versionCode=(\d+)\b", dump, re.MULTILINE)
    if not version:
        raise SetupError("无法确认要卸载的应用版本")
    response = adb.shell("pm", "path", "--user", "0", package)
    paths = [line[len("package:"):] for line in response.splitlines() if line.startswith("package:/")]
    if not paths or len(paths) != len(set(paths)) or any(not path.endswith(".apk") for path in paths):
        raise SetupError("无法取得完整的安装包路径")
    folder = journal.with_suffix("") / package
    folder.mkdir(parents=True)
    checksums = []
    for index, remote in enumerate(paths):
        device_hash = adb.shell("sha256sum", remote).split()
        local = folder / f"{index}.apk"
        adb.run("pull", remote, str(local), device=True, timeout=180)
        if not device_hash or file_sha256(local) != device_hash[0].lower():
            raise SetupError("安装包备份的校验值与盒子原件不一致")
        checksums.append(device_hash[0].lower())
    rom_paths = ("/system/", "/vendor/", "/product/", "/odm/", "/oem/", "/system_ext/")
    return {"rom": all(path.startswith(rom_paths) for path in paths), "sha256": checksums,
            "version": version[1]}


def clean_packages(adb, targets, state, journal, record):
    active_home = home_component(adb)
    complete = True
    for package in targets:
        if package not in state["states"]:
            print(f"  {package} 不在当前用户安装列表")
            continue
        if package in OPERATOR[:2] + ("me.efesser.flauncher",) and not launcher_home(active_home):
            print(f"  {package} 暂缓，先完成 TV Launcher HOME 验证")
            complete = False
            continue
        remove = package in UNINSTALL
        if not remove and state["states"][package] >= 2:
            print(f"  {package} 已停用")
            continue
        try:
            if remove:
                backup = backup_apks(adb, package, journal)
                state["apk_backups"][package] = backup
                record("uninstall", package)
                response = adb.shell("pm", "uninstall", "-k", "--user", "0", "--versionCode",
                                     backup["version"], package, timeout=60)
                if response.splitlines()[-1:] != ["Success"] or package in installed_packages(adb):
                    raise SetupError(response if response and response != "Success" else "卸载状态未通过验证")
            else:
                record("package", package)
                adb.shell("pm", "disable-user", "--user", "0", package)
                if enabled_state(adb, package) != 3:
                    raise SetupError("停用状态未通过验证")
        except (SetupError, OSError) as error:
            print(f"  {package} 未完成：{error}")
            complete = False
            continue
        print(f"  {package} {'已从用户 0 卸载' if remove else '已停用'}")
    return complete


def disable_fallback(adb, state, record):
    if state["fallback"] in (None, 3):
        return
    if not launcher_home(home_component(adb)):
        raise SetupError("须先验证 TV Launcher 为默认 HOME")
    record("fallback", FALLBACK)
    adb.shell("pm", "disable", "--user", "0", FALLBACK)
    if fallback_state(adb) != 3:
        raise SetupError("官方 HOME 回拉组件的停用状态未通过验证")
    print("  官方 HOME 回拉组件已停用")


def stop_native_service(adb, device, name, record):
    prop = "init.svc." + name
    title = NATIVE_SERVICES[name]
    if adb.prop(prop) not in ("running", "restarting"):
        return
    if device["fingerprint"] != FIRMWARE or adb.shell("id", "-u") != "0":
        raise SetupError(f"{title} 仍运行，停止它需要已核验固件上的现有 root 会话")
    record("service", name)
    adb.shell("stop", name)
    for _ in range(6):
        if adb.prop(prop) == "stopped":
            print(f"  {title} 已停止，本次只改变运行状态")
            return
        time.sleep(0.5)
    raise SetupError(f"{title} 停止状态未通过验证")


def correct_dns(adb, state, device, record):
    network = state["network"]
    if network["mode"] != "DHCP":
        raise SetupError("已备份当前有线配置。手动地址模式保留，自动恢复尚未接入。")
    if device["fingerprint"] != FIRMWARE:
        raise SetupError("当前固件未核验 netd 写入方式")
    if network["private_dns"] not in ("null", "off"):
        raise SetupError("存在显式私有 DNS 设置。保留用户策略，请在系统设置中确认。")
    if adb.shell("id", "-u") != "0":
        raise SetupError("当前会话没有已授权的 root 权限，已完成只读检查")
    if not network["resolver"]:
        raise SetupError("当前默认网络不是可识别的 eth0")
    properties = dict(re.findall(r"^\[([^]]+)\]: \[([^]]*)\]$", adb.shell("getprop"), re.MULTILINE))
    if properties.get("persist.sys.ethernet.mode") != "DHCP":
        raise SetupError("地址获取模式已变化，请重新检查")
    desired = lease_dns(properties)
    net_id, current = network["resolver"]
    if not desired:
        raise SetupError("尚未得到有效 DHCP DNS，等待租约后重试")
    if resolver(adb.shell("dumpsys", "netd")) != (net_id, current):
        raise SetupError("网络状态已变化，请重新检查")
    if desired != current:
        record("dns", net_id)
        set_resolver(adb, net_id, desired)
    print("  实际解析器与当前 DHCP DNS 一致")


def verify(adb):
    print(f"  默认 HOME {home_component(adb) or '未识别'}")
    for prop in ("init.svc.adbd", "init.svc.box_debug_guard", "persist.sys.ethernet.mode", "init.svc.tr069",
                 "init.svc.XiRiSVCAll", "init.svc.softdetector"):
        print(f"  {prop} = {adb.prop(prop) or '未报告'}")
    present = installed_packages(adb)
    for label, packages in (("运营商", OPERATOR), ("网管", MANAGEMENT),
                            ("升级", UPDATER), ("语音", VOICE)):
        enabled = [p for p in packages if p in present and enabled_state(adb, p) in (0, 1)]
        print(f"  {label}仍启用 {'、'.join(enabled) if enabled else '无'}")
    remaining = sorted(UNINSTALL & present)
    print(f"  目标卸载项仍安装 {'、'.join(remaining) if remaining else '无'}")
    print(f"  实际有线 DNS {resolver(adb.shell('dumpsys', 'netd'))}")


def open_settings(adb):
    result = adb.shell("am", "start", "--user", "0", "-W", "-a", "android.settings.SETTINGS",
                       "-p", "com.android.settings")
    if "Status: ok" not in result:
        raise SetupError("未能打开系统设置，请在电视上用遥控器进入原厂设置")
    print("  已打开原厂设置。有官方取消密码选项时，可使用现有凭据登录后修改。")


def recheck_after_reboot(adb, device):
    before = adb.shell("cat", "/proc/sys/kernel/random/boot_id")
    adb.run("reboot", device=True)
    for attempt in range(25):
        time.sleep(4)
        try:
            if attempt % 3 == 0 and ":" in adb.serial:
                adb.run("connect", endpoint(adb.serial), timeout=8)
            if adb.devices().get(adb.serial) != "device":
                continue
            after = adb.shell("cat", "/proc/sys/kernel/random/boot_id", timeout=8)
            if after == before or adb.prop("sys.boot_completed") != "1":
                continue
        except (SetupError, ValueError):
            continue
        if identity(adb) != device:
            raise SetupError("重启后连接的设备指纹或序列号有变化")
        print("已验证同一设备完成重启并重新连接。")
        verify(adb)
        return
    raise SetupError("等待重启重连超时。若 DHCP 已换地址，请重新选择同一设备并运行 --verify。")


def restore_apks(adb, package, journal, backup):
    if package in installed_packages(adb):
        return
    if backup["rom"]:
        adb.shell("cmd", "package", "install-existing", "--user", "0", package)
    else:
        files = []
        for index, digest in enumerate(backup["sha256"]):
            local = journal.with_suffix("") / package / f"{index}.apk"
            if not local.is_file() or file_sha256(local) != digest:
                raise SetupError(f"APK 备份缺失或校验失败：{local}")
            files.append(str(local))
        if not files:
            raise SetupError("备份没有 APK 文件")
        command = "install" if len(files) == 1 else "install-multiple"
        result = adb.run(command, "--user", "0", "-r", *files, device=True, timeout=180)
        if result.splitlines()[-1:] != ["Success"]:
            raise SetupError(result or "重新安装失败")
    if package not in installed_packages(adb):
        raise SetupError("重新安装后用户 0 仍未报告该应用")


def restore(adb, device, path):
    state = json.loads(path.read_text(encoding="utf-8"))
    if state.get("format") != 1 or not device["hardware_serial"] or state.get("device") != device:
        raise SetupError("备份与当前设备身份不匹配")
    if not confirmed(f"恢复 {path} 中已记录的操作？"):
        return 0
    failures = []
    changes = sorted(reversed(state["changes"]), key=lambda change: change[0] == "service")
    for kind, item in changes:
        try:
            if kind == "uninstall" and item in UNINSTALL:
                restore_apks(adb, item, path, state["apk_backups"][item])
            if kind in ("package", "uninstall") and item in state["states"] and item in ALL_PACKAGES:
                action = ENABLED_STATES[state["states"][item]]
                if enabled_state(adb, item) != state["states"][item]:
                    adb.shell("pm", action, "--user", "0", item)
                    if enabled_state(adb, item) != state["states"][item]:
                        raise SetupError("应用状态未恢复到备份值")
            elif kind == "fallback" and item == FALLBACK and state["fallback"] in (0, 1):
                adb.shell("pm", ENABLED_STATES[state["fallback"]], "--user", "0", item)
                if fallback_state(adb) != state["fallback"]:
                    raise SetupError("组件状态未恢复到备份值")
            elif kind == "service" and item in NATIVE_SERVICES:
                if device["fingerprint"] != FIRMWARE or adb.shell("id", "-u") != "0":
                    raise SetupError("恢复服务需要同一已核验固件上的现有 root 会话")
                adb.shell("start", item)
                if adb.prop("init.svc." + item) != "running":
                    raise SetupError(f"{NATIVE_SERVICES[item]} 尚未报告 running，请核对服务状态")
            elif kind == "home" and (old := state.get("home")) and COMPONENT.fullmatch(old):
                if not old.startswith("android/"):
                    adb.shell("cmd", "package", "set-home-activity", "--user", "0", old)
                    if home_component(adb) != old:
                        raise SetupError("默认 HOME 未恢复到备份值")
                else:
                    print("  原先由系统提供桌面选择，请在系统设置中重新选择默认桌面。")
            elif kind == "dns":
                print("  DNS 是当前会话的运行配置，请通过重新联网刷新租约。")
            elif kind == "launcher":
                print("  如需移除本次新增的桌面，请在确认备用 HOME 可用后从系统设置卸载。")
        except (SetupError, OSError) as error:
            print(f"  恢复 {item} 失败：{error}")
            failures.append(item)
    verify(adb)
    return int(bool(failures))


def main():
    parser = argparse.ArgumentParser(description="B862AV3.2-M 授权 ADB 半交互配置")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--serial", help="已连接设备的 ADB 序列号")
    target.add_argument("--address", help="已开启 ADB 的盒子局域网 IPv4 地址，可带端口")
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--verify", action="store_true", help="只读核对")
    operation.add_argument("--restore", type=Path, help="从备份恢复应用和 HOME")
    parser.add_argument("--adb", help="指定官方 adb 程序路径")
    args = parser.parse_args()
    bundled = ROOT / "platform-tools" / "adb.exe"
    executable = args.adb or shutil.which("adb") or (str(bundled) if sys.platform == "win32" and bundled.is_file() else None)
    if not executable:
        raise SetupError("请安装 Android SDK Platform Tools，或用 --adb 指定路径。")
    adb = Adb(executable)
    choose_device(adb, args)
    device = identity(adb)
    print(f"已选 {adb.serial}  {device['model']} / Android 9")
    if args.verify:
        verify(adb)
        return 0
    if not device["hardware_serial"] or device["hardware_serial"].lower() in ("unknown", "null"):
        raise SetupError("缺少可用于恢复核对的设备硬件序列号")
    if ":" in adb.serial and adb.prop("ro.adb.secure") != "1":
        if not confirmed("设备未报告 ADB 主机认证。确认这是你自己的设备，且当前连接位于隔离维护网络？"):
            return 1
    if args.restore:
        return restore(adb, device, args.restore)
    selected = menu()
    if not selected:
        return 0
    print("已选项目")
    for key, title, _ in TASKS:
        if key in selected:
            print(f"  {title}")
    if not confirmed("备份当前状态并执行这些项目（含已勾选的用户 0 卸载）？"):
        return 0
    targets = tuple(package for key, packages in
                    (("operator", OPERATOR), ("management", MANAGEMENT),
                     ("updater", UPDATER), ("voice", VOICE))
                    if key in selected for package in packages)
    state = snapshot(adb, device, targets, "operator" in selected)
    backup = ROOT / "stb-setup-backups"
    backup.mkdir(exist_ok=True)
    path = backup / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ.json")
    save(path, state)
    print(f"备份 {path}")

    def record(kind, item):
        state["changes"].append([kind, item])
        save(path, state)

    failed = False
    if "launcher" in selected:
        try:
            apply_home(adb, state, record)
        except (SetupError, OSError) as error:
            print(f"桌面步骤未完成：{error}")
            failed = True
    failed |= not clean_packages(adb, targets, state, path, record)
    steps = (
        ("operator", "官方 HOME 回拉", lambda: disable_fallback(adb, state, record)),
        ("operator", "原生运营商探测", lambda: stop_native_service(adb, device, "softdetector", record)),
        ("management", "原生 TR-069", lambda: stop_native_service(adb, device, "tr069", record)),
        ("dns", "DNS", lambda: correct_dns(adb, state, device, record)),
        ("settings", "系统设置", lambda: open_settings(adb)),
    )
    for key, title, step in steps:
        if key not in selected:
            continue
        try:
            step()
        except SetupError as error:
            print(f"{title} 未完成：{error}")
            failed = True
    if "adb" in selected:
        print("  ADB 当前可用。重启后是否仍可用，以实际重连结果为准。")
    if "reboot" in selected:
        recheck_after_reboot(adb, device)
    else:
        verify(adb)
    return int(failed)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (SetupError, OSError, ValueError, EOFError, KeyboardInterrupt) as error:
        print(f"停止：{error}", file=sys.stderr)
        sys.exit(1)
