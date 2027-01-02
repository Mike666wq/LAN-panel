"""离线 IEEE OUI 厂商查询（纯标准库，无网络请求）。

特性：
- 仅查询单播且非本地管理（非随机化，`first_octet & 0x02 == 0`）的合法 MAC 地址。
- 内置常用家庭/局域网设备 OUI 精简字典（零外部依赖即可工作）。
- 当宿主存在 `/usr/share/ieee-data/oui.csv` 时，按需惰性加载作为权威补充。
"""

from __future__ import annotations

import csv
from pathlib import Path
import re
from threading import Lock

DEFAULT_IEEE_OUI_CSV = Path("/usr/share/ieee-data/oui.csv")
_MAC_HEX_RE = re.compile(r"^[0-9a-f]{12}$")

# 精简内置 OUI（小写 6 位十六进制前缀 -> 简洁可读厂商名）。
BUILTIN_OUI_VENDORS: dict[str, str] = {
    # Apple
    "000393": "Apple",
    "000a95": "Apple",
    "001124": "Apple",
    "001451": "Apple",
    "0016cb": "Apple",
    "0017f2": "Apple",
    "0019e3": "Apple",
    "001b63": "Apple",
    "001cb3": "Apple",
    "001ec2": "Apple",
    "001ff3": "Apple",
    "0021e9": "Apple",
    "002241": "Apple",
    "002312": "Apple",
    "002332": "Apple",
    "00236c": "Apple",
    "0023df": "Apple",
    "002436": "Apple",
    "002500": "Apple",
    "00254b": "Apple",
    "0025bc": "Apple",
    "002608": "Apple",
    "00264a": "Apple",
    "0026b0": "Apple",
    "0026bb": "Apple",
    "040cce": "Apple",
    "1040f3": "Apple",
    "14109f": "Apple",
    "18e7f4": "Apple",
    "20c9d0": "Apple",
    "24ab81": "Apple",
    "28cfda": "Apple",
    "28cfe9": "Apple",
    "34159e": "Apple",
    "3c0754": "Apple",
    "40a6d9": "Apple",
    "4860bc": "Apple",
    "542696": "Apple",
    "600308": "Apple",
    "60c547": "Apple",
    "68a86d": "Apple",
    "705681": "Apple",
    "78ca39": "Apple",
    "7cd1c3": "Apple",
    "80ea96": "Apple",
    "843835": "Apple",
    "8c8590": "Apple",
    "907240": "Apple",
    "9801a7": "Apple",
    "a45e60": "Apple",
    "a483e7": "Apple",
    "ac87a3": "Apple",
    "b817c2": "Apple",
    "b8c75d": "Apple",
    "bc52b7": "Apple",
    "c82a14": "Apple",
    "d023db": "Apple",
    "dc2b2a": "Apple",
    "e0acCB": "Apple",  # normalized below
    "f01898": "Apple",
    "f4f15a": "Apple",
    # Xiaomi
    "04cf8c": "Xiaomi",
    "14f65a": "Xiaomi",
    "185936": "Xiaomi",
    "286c07": "Xiaomi",
    "34ce00": "Xiaomi",
    "40313c": "Xiaomi",
    "50642b": "Xiaomi",
    "508f4c": "Xiaomi",
    "584498": "Xiaomi",
    "640980": "Xiaomi",
    "64b473": "Xiaomi",
    "742344": "Xiaomi",
    "7811dc": "Xiaomi",
    "7c1dd9": "Xiaomi",
    "84f3eb": "Espressif",
    "8cbeBE": "Xiaomi",  # normalized below
    "98fae3": "Xiaomi",
    "9c99a0": "Xiaomi",
    "a4ba70": "Xiaomi",
    "ac233f": "Xiaomi",
    "b0e235": "Xiaomi",
    "c40bcb": "Xiaomi",
    "d4970b": "Xiaomi",
    "e4aaec": "Xiaomi",
    "f0b429": "Xiaomi",
    "f8a45f": "Xiaomi",
    "fc64ba": "Xiaomi",
    # ASUSTek / ASUS
    "049226": "ASUSTek",
    "08606e": "ASUSTek",
    "10bf48": "ASUSTek",
    "14dae9": "ASUSTek",
    "1c872c": "ASUSTek",
    "20cf30": "ASUSTek",
    "2c56dc": "ASUSTek",
    "305a3a": "ASUSTek",
    "382c4a": "ASUSTek",
    "40167e": "ASUSTek",
    "50465d": "ASUSTek",
    "54a050": "ASUSTek",
    "6045cb": "ASUSTek",
    "708bcd": "ASUSTek",
    "74d02b": "ASUSTek",
    "90e6ba": "ASUSTek",
    "ac220b": "ASUSTek",
    "bcEE7b": "ASUSTek",  # normalized below
    "c86000": "ASUSTek",
    "d850e6": "ASUSTek",
    "f46d04": "ASUSTek",
    # Intel
    "0013e8": "Intel",
    "001500": "Intel",
    "001b21": "Intel",
    "001e64": "Intel",
    "00216a": "Intel",
    "0024d7": "Intel",
    "185e0f": "Intel",
    "247703": "Intel",
    "3413e8": "Intel",
    "3c970e": "Intel",
    "4851b7": "Intel",
    "5cf9dd": "Intel",
    "648099": "Intel",
    "681729": "Intel",
    "7085c2": "Intel",
    "8086f2": "Intel",
    "8c8d28": "Intel",
    "a434d9": "Intel",
    "ac7ba1": "Intel",
    "b4d5bd": "Intel",
    "c85b76": "Intel",
    "d05099": "Intel",
    "e4a7a0": "Intel",
    "f48c50": "Intel",
    # Realtek
    "00e04c": "Realtek",
    "525400": "QEMU",
    "74da38": "Edimax",
    "801f02": "Edimax",
    "001ec9": "Dell",
    # Espressif (IoT / ESP32 / ESP8266)
    "18fe34": "Espressif",
    "240ac4": "Espressif",
    "2462ab": "Espressif",
    "30aea4": "Espressif",
    "3c6105": "Espressif",
    "3c71bf": "Espressif",
    "40f520": "Espressif",
    "5ccf7f": "Espressif",
    "600194": "Espressif",
    "807d3a": "Espressif",
    "a020a6": "Espressif",
    "a4cf12": "Espressif",
    "b4e62d": "Espressif",
    "bcddc2": "Espressif",
    "c44f33": "Espressif",
    "cc50e3": "Espressif",
    "dc4f22": "Espressif",
    "ecfabc": "Espressif",
    # TP-Link
    "001d0f": "TP-Link",
    "002719": "TP-Link",
    "14cc20": "TP-Link",
    "18a6f7": "TP-Link",
    "1c3bf3": "TP-Link",
    "30b5c2": "TP-Link",
    "50c7bf": "TP-Link",
    "60e327": "TP-Link",
    "647002": "TP-Link",
    "74da88": "TP-Link",
    "90f652": "TP-Link",
    "a0f3c1": "TP-Link",
    "b0487a": "TP-Link",
    "c04a00": "TP-Link",
    "d80d17": "TP-Link",
    "e894f6": "TP-Link",
    "f4f26d": "TP-Link",
    # Huawei / Honor
    "001882": "Huawei",
    "00259e": "Huawei",
    "00e0fc": "Huawei",
    "04c06f": "Huawei",
    "104780": "Huawei",
    "20f3a3": "Huawei",
    "286ed4": "Huawei",
    "4846fb": "Huawei",
    "5c4ca9": "Huawei",
    "70723c": "Huawei",
    "80fb06": "Huawei",
    "88cf98": "Huawei",
    "ac853d": "Huawei",
    "c8d15e": "Huawei",
    "e0247f": "Huawei",
    "f4559c": "Huawei",
    # Samsung
    "0000f0": "Samsung",
    "0012fb": "Samsung",
    "001599": "Samsung",
    "001632": "Samsung",
    "001a8a": "Samsung",
    "002119": "Samsung",
    "002637": "Samsung",
    "101dc0": "Samsung",
    "18227e": "Samsung",
    "244b81": "Samsung",
    "3423ba": "Samsung",
    "400e85": "Samsung",
    "5001bb": "Samsung",
    "68ebae": "Samsung",
    "78471d": "Samsung",
    "88329b": "Samsung",
    "a0821f": "Samsung",
    "bc20a4": "Samsung",
    "d022be": "Samsung",
    "e458e7": "Samsung",
    "f4428f": "Samsung",
    # Google
    "001a11": "Google",
    "1cF29a": "Google",  # normalized below
    "3c5ab4": "Google",
    "546009": "Google",
    "641666": "Google",
    "94eb2c": "Google",
    "a47733": "Google",
    "d86c63": "Google",
    "f4f5d8": "Google",
    "f4f5e8": "Google",
    # Raspberry Pi
    "28cdc1": "Raspberry Pi",
    "b827eb": "Raspberry Pi",
    "d83add": "Raspberry Pi",
    "dca632": "Raspberry Pi",
    "e45f01": "Raspberry Pi",
    # Synology
    "001132": "Synology",
    "9009d0": "Synology",
    # QNAP
    "00089b": "QNAP",
    "245ebe": "QNAP",
    # Ubiquiti
    "00156d": "Ubiquiti",
    "002722": "Ubiquiti",
    "0418d6": "Ubiquiti",
    "18e829": "Ubiquiti",
    "24a43c": "Ubiquiti",
    "44d9e7": "Ubiquiti",
    "687251": "Ubiquiti",
    "7483c2": "Ubiquiti",
    "788a20": "Ubiquiti",
    "802aa8": "Ubiquiti",
    "b4fbe4": "Ubiquiti",
    "dc9fdb": "Ubiquiti",
    "f09fc2": "Ubiquiti",
    "fcECda": "Ubiquiti",  # normalized below
    # Dell
    "001422": "Dell",
    "00188b": "Dell",
    "00219b": "Dell",
    "14feb5": "Dell",
    "180373": "Dell",
    "246e96": "Dell",
    "3417eb": "Dell",
    "549f35": "Dell",
    "b8ac6f": "Dell",
    "d4bed9": "Dell",
    "f01faf": "Dell",
    # Lenovo
    "00096b": "Lenovo",
    "0021cc": "Lenovo",
    "28d244": "Lenovo",
    "54e1ad": "Lenovo",
    "60d9c7": "Lenovo",
    "705a0f": "HP",
    "88708c": "Lenovo",
    "c81f66": "Dell",
    "e86a64": "Lenovo",
    "f0def1": "Lenovo",
    # HP
    "001708": "HP",
    "001a4b": "HP",
    "00237d": "HP",
    "101f74": "HP",
    "2c44fd": "HP",
    "3c4a92": "HP",
    "645106": "HP",
    "9c8e99": "HP",
    "d4c9ef": "HP",
    # Sony
    "00014a": "Sony",
    "000ad9": "Sony",
    "0013a9": "Sony",
    "0019c5": "Sony",
    "00248d": "Sony",
    "280dfc": "Sony",
    "709e29": "Sony",
    "a8e3ee": "Sony",
    "f8461c": "Sony",
    # Nintendo
    "0009bf": "Nintendo",
    "0017ab": "Nintendo",
    "001f32": "Nintendo",
    "0022d7": "Nintendo",
    "0025a0": "Nintendo",
    "34af2c": "Nintendo",
    "40f407": "Nintendo",
    "7cBB8a": "Nintendo",  # normalized below
    "98b6e9": "Nintendo",
    "b8ae6e": "Nintendo",
    "e84ece": "Nintendo",
    # MediaTek / Qualcomm / Broadcom
    "000c43": "MediaTek",
    "00037f": "Qualcomm",
    "001018": "Broadcom",
    # Netgear / D-Link / Linksys / MikroTik / Tenda
    "00146c": "Netgear",
    "001b2f": "Netgear",
    "20e52a": "Netgear",
    "c03f0e": "Netgear",
    "0015e9": "D-Link",
    "001e58": "D-Link",
    "14d64d": "D-Link",
    "0018f8": "Linksys",
    "00259c": "Linksys",
    "c05627": "Linksys",
    "4c5e0c": "MikroTik",
    "64d154": "MikroTik",
    "b869f4": "MikroTik",
    "c83a35": "Tenda",
    # Amazon / LG / Microsoft / VMware
    "00fc8b": "Amazon",
    "34d270": "Amazon",
    "74c246": "Amazon",
    "001c62": "LG",
    "10683f": "LG",
    "000d3a": "Microsoft",
    "00155d": "Microsoft",
    "0050f2": "Microsoft",
    "000c29": "VMware",
    "005056": "VMware",
}

_NORMALIZED_BUILTIN_OUI: dict[str, str] = {k.lower(): v for k, v in BUILTIN_OUI_VENDORS.items()}

_CSV_LOCK = Lock()
_CSV_CACHE: dict[str, str] | None = None
_CSV_CACHE_PATH: Path | None = None


def _normalize_mac_hex(mac: str | None) -> str | None:
    if not mac or not isinstance(mac, str):
        return None
    stripped = re.sub(r"[:\-.]", "", mac.strip()).lower()
    if not _MAC_HEX_RE.fullmatch(stripped):
        return None
    if stripped in ("000000000000", "ffffffffffff"):
        return None
    first_octet = int(stripped[0:2], 16)
    # 多播或本地管理（随机化）MAC 不查 OUI
    if (first_octet & 0x01) or (first_octet & 0x02):
        return None
    return stripped


def _load_oui_csv(csv_path: Path) -> dict[str, str]:
    """解析 IEEE 标准 oui.csv 文件（Registry,Assignment,Organization Name,Organization Address）。"""
    mapping: dict[str, str] = {}
    try:
        with csv_path.open("r", encoding="utf-8", errors="replace", newline="") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                assignment = (row.get("Assignment") or "").strip().lower()
                org = (row.get("Organization Name") or "").strip()
                if len(assignment) == 6 and org:
                    mapping.setdefault(assignment, org)
    except OSError:
        return {}
    return mapping


def _get_csv_oui_map(csv_path: Path = DEFAULT_IEEE_OUI_CSV) -> dict[str, str]:
    global _CSV_CACHE, _CSV_CACHE_PATH
    with _CSV_LOCK:
        if _CSV_CACHE is not None and _CSV_CACHE_PATH == csv_path:
            return _CSV_CACHE
        if csv_path.is_file():
            loaded = _load_oui_csv(csv_path)
        else:
            loaded = {}
        _CSV_CACHE = loaded
        _CSV_CACHE_PATH = csv_path
        return loaded


def lookup_oui_vendor(mac: str | None, *, oui_csv_path: Path | None = None) -> str | None:
    """根据 MAC 地址离线查询 IEEE OUI 厂商名；无效、多播或随机化 MAC 返回 None。"""
    hex_mac = _normalize_mac_hex(mac)
    if hex_mac is None:
        return None
    prefix = hex_mac[:6]
    builtin = _NORMALIZED_BUILTIN_OUI.get(prefix)
    if builtin is not None:
        return builtin
    csv_map = _get_csv_oui_map(oui_csv_path or DEFAULT_IEEE_OUI_CSV)
    return csv_map.get(prefix)
