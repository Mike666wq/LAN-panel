"""共享常量、白名单与纯标准库输入校验器。"""

from datetime import UTC, datetime
import ipaddress
import re
from typing import Any

SCHEMA_VERSION = 4
MAX_BODY_BYTES = 262144  # 256 KiB
REPORT_STALE_AFTER_SECONDS = 900      # 15 分钟，与演示 stale 场景一致
OS_STALE_AFTER_SECONDS = 86400        # 24 小时，系统版本过期提示阈值
DISCOVERY_DEFAULT_TTL_SECONDS = 900   # 15 分钟，第一层观测快照默认有效期
DISCOVERY_MIN_TTL_SECONDS = 30
DISCOVERY_MAX_TTL_SECONDS = 86400
DISCOVERY_FUTURE_SKEW_SECONDS = 300   # 允许的时钟超前上限（5 分钟）
DISCOVERY_MAX_SNAPSHOT_BYTES = 262144
DISCOVERY_MAX_OBSERVATIONS = 512

OS_ICON_WHITELIST = frozenset({
    "macos",
    "windows-10",
    "windows-11",
    "linux",
    "ubuntu",
    "debian",
    "fedora",
    "archlinux",
    "linuxmint",
    "alpinelinux",
    "android",
    "ios",
    "openwrt",
    "truenas",
    "unraid",
    "openmediavault",
    "server",
    "hard-drive",
    "monitor",
    "proxmox",
})

DEVICE_GROUPS = frozenset({"网络设备", "服务主机", "个人终端", "智能设备", "远程节点"})
DEVICE_STATES = frozenset({"online", "offline", "sleeping", "unknown"})
INVENTORY_STATES = frozenset({"complete", "partial", "uncollected", "stale"})
OS_CONFIDENCES = frozenset({"confirmed", "manual", "pending", "unknown"})
SERVICE_STATES = frozenset({"running", "stopped", "failed", "idle", "completed", "registered", "unknown"})
SERVICE_EXPECTED_STATES = frozenset({"running", "stopped", "idle", "completed"})
CONFIRMATION_STATES = frozenset({"confirmed", "manual", "pending", "unknown"})
CHECK_STATES = frozenset({"ok", "failed", "untested", "stale", "unknown"})
LINK_EVIDENCES = frozenset({"observed", "configured", "manual", "unknown"})
REPORT_PROVENANCES = frozenset({"collected", "manual", "pending"})
ADDRESS_KINDS = frozenset({"ipv4", "ipv6", "overlay", "lan", "unknown"})
DISCOVERY_SOURCE_KINDS = frozenset({"host_neighbor", "router_clients", "configured_reachability"})
DISCOVERY_COMPLETENESS = frozenset({"partial", "authoritative_interface"})
DISCOVERY_EVIDENCE_CLASSES = frozenset({"active", "cached", "lease_only", "unreachable", "unknown"})
DISCOVERY_CONFIRMATIONS = frozenset({"pending", "confirmed", "ignored"})
DISCOVERY_PENDING_ACTIONS = frozenset({"create_new", "link", "dismiss"})
DISCOVERY_INTERFACE_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,31}$")

ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
PHOTO_KEY_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FORBIDDEN_REPORT_KEYS = frozenset({"command", "cmd", "exec", "shell", "script", "run", "sudo", "powershell"})
SENSITIVE_QUERY_KEYS = frozenset({
    "token", "access_token", "admin_token", "authorization", "api_key", "key",
    "password", "passwd", "passphrase", "private_key", "privatekey", "secret",
})

DEVICE_CREATE_KEYS = frozenset({
    "id", "name", "kind", "group", "aliases", "model", "photo", "room",
    "placement", "connection", "addresses", "addressRecords", "gateway", "dns",
    "state", "seenAt", "inventory", "servicesCollected", "servicesCollectedAt",
    "servicesSource", "notes", "os", "services", "links",
})
DEVICE_UPDATE_KEYS = DEVICE_CREATE_KEYS | {"revision"} - {"id"}
PLACEMENT_KEYS = frozenset({"zone", "slot"})
OS_KEYS = frozenset({
    "id", "name", "version", "edition", "release", "build", "kernel",
    "arch", "cpuArch", "processArch", "productType", "source", "at",
    "confidence", "candidate",
})
SERVICE_KEYS = frozenset({
    "id", "name", "type", "version", "environment", "endpoint",
    "source", "at", "pinned", "state", "expectedState", "confirmation", "checks",
})
CHECK_KEYS = frozenset({
    "location", "target", "protocol", "state", "latencyMs", "detail", "at", "pathId",
})
LINK_KEYS = frozenset({"id", "from", "to", "label", "evidence", "source", "at"})
ADDRESS_RECORD_KEYS = frozenset({"address", "kind", "interface", "source", "at", "confirmation"})


class APIError(Exception):
    """带有 HTTP 状态码和机器可读错误码的接口异常。"""

    def __init__(self, status: int, message: str, *, code: str = "error",
                 details: dict[str, Any] | None = None, headers: dict[str, str] | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.details = details
        self.headers = headers or {}

    def to_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"error": self.message, "code": self.code}
        if self.details is not None:
            payload["details"] = self.details
        return payload


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_timestamp(value: Any, field: str, *, required: bool = False) -> str | None:
    if value is None:
        if required:
            raise APIError(422, f"{field} 不能为空", code="validation_error", details={"field": field})
        return None
    if not isinstance(value, str):
        raise APIError(422, f"{field} 必须是带时区的 ISO 8601 字符串", code="validation_error", details={"field": field})
    text = value.strip()
    if not text:
        if required:
            raise APIError(422, f"{field} 不能为空", code="validation_error", details={"field": field})
        return None
    normalized = text[:-1] + "+00:00" if text.endswith("Z") else text
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        raise APIError(422, f"{field} 不是合法的 ISO 8601 时间", code="validation_error", details={"field": field}) from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise APIError(422, f"{field} 必须包含时区信息", code="validation_error", details={"field": field})
    return dt.isoformat()


def parse_iso_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None and dt.utcoffset() is not None else None


def check_known_keys(obj: Any, allowed: frozenset[str], field: str) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise APIError(422, f"{field} 必须是 JSON 对象", code="validation_error", details={"field": field})
    unknown = sorted(set(obj.keys()) - allowed)
    if unknown:
        raise APIError(
            422,
            f"{field} 包含不支持的字段：{', '.join(unknown)}",
            code="unknown_field",
            details={"field": field, "unknown": unknown},
        )
    return obj


def clean_str(value: Any, field: str, *, required: bool = False, max_len: int = 200) -> str | None:
    if value is None:
        if required:
            raise APIError(422, f"{field} 不能为空", code="validation_error", details={"field": field})
        return None
    if not isinstance(value, str):
        raise APIError(422, f"{field} 必须是字符串", code="validation_error", details={"field": field})
    text = value.strip()
    if any(ord(ch) < 32 and ch not in ("\n", "\t") for ch in text) or "\x7f" in text:
        raise APIError(422, f"{field} 包含非法控制字符", code="validation_error", details={"field": field})
    if not text:
        if required:
            raise APIError(422, f"{field} 不能为空", code="validation_error", details={"field": field})
        return None
    if len(text) > max_len:
        raise APIError(422, f"{field} 长度不能超过 {max_len}", code="validation_error", details={"field": field})
    return text


def clean_id(value: Any, field: str, *, required: bool = True) -> str | None:
    text = clean_str(value, field, required=required, max_len=64)
    if text is None:
        return None
    if not ID_PATTERN.fullmatch(text):
        raise APIError(
            422,
            f"{field} 仅允许小写字母、数字、连字符和下划线（长度 1–64，以字母或数字开头）",
            code="invalid_id",
            details={"field": field},
        )
    return text


def clean_enum(value: Any, allowed: frozenset[str], field: str, *, default: str | None = None) -> str:
    if value is None and default is not None:
        return default
    if not isinstance(value, str) or value not in allowed:
        raise APIError(
            422,
            f"{field} 取值非法，允许：{', '.join(sorted(allowed))}",
            code="invalid_enum",
            details={"field": field},
        )
    return value


def clean_bool(value: Any, field: str, *, default: bool | None = None) -> bool:
    if value is None and default is not None:
        return default
    if not isinstance(value, bool):
        raise APIError(422, f"{field} 必须是布尔值", code="validation_error", details={"field": field})
    return value


def clean_int(value: Any, field: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise APIError(422, f"{field} 必须是整数", code="validation_error", details={"field": field})
    if minimum is not None and value < minimum:
        raise APIError(422, f"{field} 不能小于 {minimum}", code="validation_error", details={"field": field})
    return value


def clean_string_list(value: Any, field: str, *, max_items: int = 64, max_len: int = 120) -> list[str]:
    if not isinstance(value, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(value) > max_items:
        raise APIError(422, f"{field} 数量不能超过 {max_items}", code="validation_error", details={"field": field})
    result: list[str] = []
    seen: set[str] = set()
    for idx, item in enumerate(value):
        text = clean_str(item, f"{field}[{idx}]", required=True, max_len=max_len)
        if text not in seen:
            seen.add(text)
            result.append(text)
    return result


def infer_address_kind(addr: str) -> str:
    try:
        ip = ipaddress.ip_address(addr.split("%", 1)[0])
        return "ipv4" if ip.version == 4 else "ipv6"
    except ValueError:
        return "unknown"


def validate_address_str(value: Any, field: str) -> str:
    text = clean_str(value, field, required=True, max_len=128)
    assert text is not None
    if any(ch.isspace() for ch in text):
        raise APIError(422, f"{field} 不能包含空白字符", code="validation_error", details={"field": field})
    try:
        ip = ipaddress.ip_address(text.split("%", 1)[0])
        if "%" not in text:
            return str(ip)
    except ValueError:
        pass
    return text


def normalize_address_records(
    value: Any,
    field: str,
    *,
    default_source: str = "手动登记",
    default_confirmation: str = "manual",
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(value) > 64:
        raise APIError(422, f"{field} 数量不能超过 64", code="validation_error", details={"field": field})
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, str | None]] = set()
    for idx, raw in enumerate(value):
        item_field = f"{field}[{idx}]"
        if isinstance(raw, str):
            addr = validate_address_str(raw, item_field)
            rec = {
                "address": addr,
                "kind": infer_address_kind(addr),
                "interface": None,
                "source": default_source,
                "at": None,
                "confirmation": default_confirmation,
            }
        else:
            obj = check_known_keys(raw, ADDRESS_RECORD_KEYS, item_field)
            addr = validate_address_str(obj.get("address"), f"{item_field}.address")
            kind = clean_enum(obj.get("kind"), ADDRESS_KINDS, f"{item_field}.kind",
                              default=infer_address_kind(addr))
            iface = clean_str(obj.get("interface"), f"{item_field}.interface", max_len=64)
            source = clean_str(obj.get("source"), f"{item_field}.source", max_len=120) or default_source
            at = parse_timestamp(obj.get("at"), f"{item_field}.at")
            conf = clean_enum(obj.get("confirmation"), CONFIRMATION_STATES,
                              f"{item_field}.confirmation", default=default_confirmation)
            rec = {
                "address": addr,
                "kind": kind,
                "interface": iface,
                "source": source,
                "at": at,
                "confirmation": conf,
            }
        key = (rec["address"], rec["interface"])
        if key not in seen:
            seen.add(key)
            records.append(rec)
    return records


def address_list_from_records(records: list[dict[str, Any]]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for rec in records:
        addr = rec["address"]
        if addr not in seen:
            seen.add(addr)
            result.append(addr)
    return result


def default_os() -> dict[str, Any]:
    return {
        "id": None,
        "name": None,
        "version": None,
        "edition": None,
        "release": None,
        "build": None,
        "kernel": None,
        "arch": None,
        "cpuArch": None,
        "processArch": None,
        "productType": None,
        "source": None,
        "at": None,
        "confidence": "unknown",
        "candidate": None,
        "conflicts": [],
    }


def validate_os_icon(icon_id: Any, field: str = "os.id") -> str | None:
    if icon_id is None:
        return None
    text = clean_str(icon_id, field, max_len=64)
    if text is None:
        return None
    if text not in OS_ICON_WHITELIST:
        raise APIError(
            422,
            f"{field} 不在系统图标白名单内：{text}",
            code="invalid_os_icon",
            details={"field": field, "allowed": sorted(OS_ICON_WHITELIST)},
        )
    return text


def validate_photo_key(value: Any, field: str = "photo") -> str | None:
    text = clean_str(value, field, max_len=64)
    if text is None:
        return None
    if not PHOTO_KEY_PATTERN.fullmatch(text):
        raise APIError(422, f"{field} 不是合法的素材键", code="validation_error", details={"field": field})
    return text


def validate_os_patch(raw: Any, field: str = "os") -> dict[str, Any]:
    obj = check_known_keys(raw, OS_KEYS, field)
    patch: dict[str, Any] = {}
    if "id" in obj:
        patch["id"] = validate_os_icon(obj["id"], f"{field}.id")
    for key in ("name", "version", "edition", "release", "build", "kernel",
                "arch", "cpuArch", "processArch", "source", "candidate"):
        if key in obj:
            patch[key] = clean_str(obj[key], f"{field}.{key}", max_len=240 if key == "candidate" else 120)
    if "productType" in obj:
        pt = obj["productType"]
        if pt is None:
            patch["productType"] = None
        else:
            patch["productType"] = clean_int(pt, f"{field}.productType", minimum=1)
    if "at" in obj:
        patch["at"] = parse_timestamp(obj["at"], f"{field}.at")
    if "confidence" in obj:
        patch["confidence"] = clean_enum(obj["confidence"], OS_CONFIDENCES, f"{field}.confidence")
    return patch


def validate_placement_patch(raw: Any, field: str = "placement") -> dict[str, Any]:
    if raw is None:
        return {"zone": None, "slot": None}
    obj = check_known_keys(raw, PLACEMENT_KEYS, field)
    patch: dict[str, Any] = {}
    for key in ("zone", "slot"):
        if key in obj:
            patch[key] = clean_str(obj[key], f"{field}.{key}", max_len=80)
    return patch


def validate_checks(raw: Any, field: str) -> list[dict[str, Any]]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(raw) > 32:
        raise APIError(422, f"{field} 数量不能超过 32", code="validation_error", details={"field": field})
    checks: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        cf = f"{field}[{idx}]"
        obj = check_known_keys(item, CHECK_KEYS, cf)
        latency = obj.get("latencyMs")
        if latency is not None:
            if isinstance(latency, bool) or not isinstance(latency, (int, float)) or latency < 0:
                raise APIError(422, f"{cf}.latencyMs 必须是非负数值", code="validation_error", details={"field": f"{cf}.latencyMs"})
        checks.append({
            "location": clean_str(obj.get("location"), f"{cf}.location", required=True, max_len=120),
            "target": clean_str(obj.get("target"), f"{cf}.target", max_len=240),
            "protocol": clean_str(obj.get("protocol"), f"{cf}.protocol", max_len=64),
            "state": clean_enum(obj.get("state"), CHECK_STATES, f"{cf}.state", default="unknown"),
            "latencyMs": latency,
            "detail": clean_str(obj.get("detail"), f"{cf}.detail", max_len=240),
            "at": parse_timestamp(obj.get("at"), f"{cf}.at"),
            "pathId": clean_str(obj.get("pathId"), f"{cf}.pathId", max_len=64),
        })
    return checks


def validate_services(raw: Any, field: str = "services") -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(raw) > 200:
        raise APIError(422, f"{field} 数量不能超过 200", code="validation_error", details={"field": field})
    result: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for idx, item in enumerate(raw):
        sf = f"{field}[{idx}]"
        obj = check_known_keys(item, SERVICE_KEYS, sf)
        sid = clean_id(obj.get("id"), f"{sf}.id", required=False)
        if sid:
            if sid in seen_ids:
                raise APIError(422, f"提交的 services 中存在重复 ID：{sid}", code="duplicate_service_id")
            seen_ids.add(sid)
        result.append({
            "id": sid,
            "name": clean_str(obj.get("name"), f"{sf}.name", required=True, max_len=120),
            "type": clean_str(obj.get("type"), f"{sf}.type", max_len=64),
            "version": clean_str(obj.get("version"), f"{sf}.version", max_len=80),
            "environment": clean_str(obj.get("environment"), f"{sf}.environment", max_len=64),
            "endpoint": clean_str(obj.get("endpoint"), f"{sf}.endpoint", max_len=240),
            "source": clean_str(obj.get("source"), f"{sf}.source", max_len=120) or "手动登记",
            "at": parse_timestamp(obj.get("at"), f"{sf}.at"),
            "pinned": clean_bool(obj.get("pinned"), f"{sf}.pinned", default=False),
            "state": clean_enum(obj.get("state"), SERVICE_STATES, f"{sf}.state", default="unknown"),
            "expectedState": (
                None
                if obj.get("expectedState") is None
                else clean_enum(obj.get("expectedState"), SERVICE_EXPECTED_STATES, f"{sf}.expectedState")
            ),
            "confirmation": clean_enum(obj.get("confirmation"), CONFIRMATION_STATES,
                                       f"{sf}.confirmation", default="manual"),
            "checks": validate_checks(obj.get("checks"), f"{sf}.checks"),
        })
    return result


def validate_links(raw: Any, device_id: str, field: str = "links") -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        raise APIError(422, f"{field} 必须是数组", code="validation_error", details={"field": field})
    if len(raw) > 128:
        raise APIError(422, f"{field} 数量不能超过 128", code="validation_error", details={"field": field})
    result: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for idx, item in enumerate(raw):
        lf = f"{field}[{idx}]"
        obj = check_known_keys(item, LINK_KEYS, lf)
        src = clean_id(obj.get("from"), f"{lf}.from", required=True)
        dst = clean_id(obj.get("to"), f"{lf}.to", required=True)
        assert src is not None and dst is not None
        if src == dst:
            raise APIError(422, f"{lf} 禁止自环（from 与 to 相同：{src}）", code="self_loop_link")
        if device_id not in (src, dst):
            raise APIError(
                422,
                f"{lf} 必须包含当前设备 {device_id} 作为 from 或 to",
                code="unrelated_link",
            )
        if (src, dst) in seen_pairs:
            raise APIError(422, f"{lf} 存在重复接入关系：{src} -> {dst}", code="duplicate_link")
        seen_pairs.add((src, dst))
        result.append({
            "id": clean_id(obj.get("id"), f"{lf}.id", required=False),
            "from": src,
            "to": dst,
            "label": clean_str(obj.get("label"), f"{lf}.label", max_len=120) or "",
            "evidence": clean_enum(obj.get("evidence"), LINK_EVIDENCES, f"{lf}.evidence", default="manual"),
            "source": clean_str(obj.get("source"), f"{lf}.source", max_len=120) or "手动登记",
            "at": parse_timestamp(obj.get("at"), f"{lf}.at"),
        })
    return result


def reject_forbidden_report_keys(value: Any, path: str = "body") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            if isinstance(k, str) and k.strip().lower() in FORBIDDEN_REPORT_KEYS:
                raise APIError(
                    422,
                    f"只读主机报告禁止包含命令执行字段：{path}.{k}",
                    code="forbidden_command_field",
                    details={"field": f"{path}.{k}"},
                )
            reject_forbidden_report_keys(v, f"{path}.{k}")
    elif isinstance(value, list):
        for idx, item in enumerate(value):
            reject_forbidden_report_keys(item, f"{path}[{idx}]")
