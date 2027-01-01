"""只读结构化主机报告解析、规范化与平台识别（macOS / Linux / Windows）。"""

from datetime import UTC
import hashlib
import json
from typing import Any

from .schema import (
    APIError,
    OS_ICON_WHITELIST,
    REPORT_PROVENANCES,
    check_known_keys,
    clean_bool,
    clean_enum,
    clean_int,
    clean_str,
    normalize_address_records,
    parse_iso_dt,
    parse_timestamp,
    reject_forbidden_report_keys,
    validate_services,
)

REPORT_ENVELOPE_KEYS = frozenset({"revision", "provenance", "source", "reportedAt", "report"})
REPORT_BODY_KEYS = frozenset({
    "platform", "hostname", "hardwareModel", "addresses", "os",
    "services", "servicesCollected", "notes",
})
REPORT_OS_KEYS = frozenset({
    # 通用
    "name", "version", "edition", "release", "build", "kernel", "arch", "cpuArch", "processArch",
    # macOS sw_vers
    "productName", "productVersion", "buildVersion",
    # Linux os-release
    "id", "ID", "versionId", "VERSION_ID", "prettyName", "PRETTY_NAME",
    "idLike", "ID_LIKE", "buildId", "BUILD_ID",
    # Windows Win32_OperatingSystem
    "caption", "Caption", "productType", "ProductType",
    "displayVersion", "DisplayVersion", "buildNumber", "BuildNumber",
    "osArchitecture", "OSArchitecture", "Version",
})

LINUX_ICON_MAP = {
    "debian": "debian",
    "ubuntu": "ubuntu",
    "fedora": "fedora",
    "arch": "archlinux",
    "archlinux": "archlinux",
    "linuxmint": "linuxmint",
    "alpine": "alpinelinux",
    "alpinelinux": "alpinelinux",
    "openwrt": "openwrt",
    "proxmox": "proxmox",
    "pve": "proxmox",
    "truenas": "truenas",
    "unraid": "unraid",
    "openmediavault": "openmediavault",
}


def _canonicalize_for_hash(value: Any, *, key: str | None = None) -> Any:
    """仅用于指纹去重：把时间戳字段统一转为 UTC ISO，不修改对外保留的原始时区写法。"""
    if isinstance(value, dict):
        return {k: _canonicalize_for_hash(v, key=k) for k, v in value.items()}
    if isinstance(value, list):
        return [_canonicalize_for_hash(item) for item in value]
    if isinstance(value, str) and key in ("reportedAt", "at", "seenAt", "servicesCollectedAt"):
        dt = parse_iso_dt(value)
        if dt is not None:
            return dt.astimezone(UTC).isoformat()
    return value


def canonical_report_fingerprint(payload: dict[str, Any]) -> str:
    canonical_obj = _canonicalize_for_hash(payload)
    canonical = json.dumps(canonical_obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _first(obj: dict[str, Any], *keys: str) -> Any:
    for k in keys:
        if k in obj and obj[k] is not None:
            return obj[k]
    return None


def _opt_str(obj: dict[str, Any], *keys: str, field: str, max_len: int = 120) -> str | None:
    value = _first(obj, *keys)
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        value = str(value)
    return clean_str(value, field, max_len=max_len)


def _opt_product_type(obj: dict[str, Any]) -> int | None:
    value = _first(obj, "productType", "ProductType")
    if value is None:
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    return clean_int(value, "report.os.productType", minimum=1)


def _classify_macos(raw_os: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    name = _opt_str(raw_os, "productName", "name", field="report.os.productName") or "macOS"
    version = _opt_str(raw_os, "productVersion", "version", field="report.os.productVersion")
    build = _opt_str(raw_os, "buildVersion", "build", field="report.os.buildVersion")
    kernel = _opt_str(raw_os, "kernel", field="report.os.kernel")
    cpu_arch = _opt_str(raw_os, "cpuArch", field="report.os.cpuArch")
    process_arch = _opt_str(raw_os, "processArch", field="report.os.processArch")
    arch = _opt_str(raw_os, "arch", field="report.os.arch") or cpu_arch
    warnings: list[str] = []
    if cpu_arch and process_arch and cpu_arch.lower() != process_arch.lower():
        warnings.append(
            f"进程架构（{process_arch}）与主机 CPU 架构（{cpu_arch}）不同（可能为 Rosetta 转译），已分开记录"
        )
    os_info = {
        "id": "macos",
        "name": name,
        "version": version,
        "edition": None,
        "release": None,
        "build": build,
        "kernel": kernel,
        "arch": arch,
        "cpuArch": cpu_arch,
        "processArch": process_arch,
        "productType": None,
        "candidate": None,
    }
    return os_info, [], warnings


def _classify_linux(raw_os: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    distro_id = _opt_str(raw_os, "id", "ID", field="report.os.id")
    version_id = _opt_str(raw_os, "versionId", "VERSION_ID", "version", field="report.os.versionId")
    pretty_name = _opt_str(raw_os, "prettyName", "PRETTY_NAME", "name", field="report.os.prettyName")
    id_like = _opt_str(raw_os, "idLike", "ID_LIKE", field="report.os.idLike")
    build_id = _opt_str(raw_os, "buildId", "BUILD_ID", "build", field="report.os.buildId")
    kernel = _opt_str(raw_os, "kernel", field="report.os.kernel")
    cpu_arch = _opt_str(raw_os, "cpuArch", field="report.os.cpuArch")
    arch = _opt_str(raw_os, "arch", field="report.os.arch") or cpu_arch
    process_arch = _opt_str(raw_os, "processArch", field="report.os.processArch")

    key = distro_id.lower() if distro_id else None
    icon = LINUX_ICON_MAP.get(key) if key else None
    if icon is None and (distro_id or pretty_name or kernel):
        icon = "linux"

    warnings: list[str] = []
    if key and key not in LINUX_ICON_MAP and id_like:
        warnings.append(f"发行版 ID '{distro_id}' 未在专属图标白名单内，已回退为通用 linux 图标（ID_LIKE 仅作家族参考：{id_like}）")

    name = pretty_name or (distro_id if distro_id else "Linux")
    os_info = {
        "id": icon if icon in OS_ICON_WHITELIST else "linux",
        "name": name,
        "version": version_id,
        "edition": None,
        "release": id_like,
        "build": build_id,
        "kernel": kernel,
        "arch": arch,
        "cpuArch": cpu_arch,
        "processArch": process_arch,
        "productType": None,
        "candidate": None,
    }
    return os_info, [], warnings


def _classify_windows(raw_os: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    caption = _opt_str(raw_os, "caption", "Caption", "name", field="report.os.caption")
    product_type = _opt_product_type(raw_os)
    display_version = _opt_str(raw_os, "displayVersion", "DisplayVersion", field="report.os.displayVersion")
    raw_version = _opt_str(raw_os, "version", "Version", field="report.os.version")
    build = _opt_str(raw_os, "buildNumber", "BuildNumber", "build", field="report.os.buildNumber")
    arch = _opt_str(raw_os, "osArchitecture", "OSArchitecture", "arch", field="report.os.osArchitecture")
    cpu_arch = _opt_str(raw_os, "cpuArch", field="report.os.cpuArch")
    process_arch = _opt_str(raw_os, "processArch", field="report.os.processArch")
    kernel = _opt_str(raw_os, "kernel", field="report.os.kernel")
    edition = _opt_str(raw_os, "edition", field="report.os.edition")

    cap_lower = (caption or "").lower()
    caption_is_server = "windows server" in cap_lower or "server" in cap_lower
    caption_is_win11 = "windows 11" in cap_lower
    caption_is_win10 = "windows 10" in cap_lower
    caption_is_desktop = caption_is_win11 or caption_is_win10

    pt_is_server = product_type in (2, 3)
    pt_is_desktop = product_type == 1

    conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []
    candidate: str | None = None
    icon: str | None = None
    force_pending = False

    if (pt_is_server and caption_is_desktop) or (pt_is_desktop and caption_is_server):
        force_pending = True
        conflicts.append({
            "type": "os_product_type_conflict",
            "field": "os",
            "message": f"Windows ProductType（{product_type}）与 Caption（{caption}）矛盾，已保持待确认",
        })
        warnings.append("Windows ProductType 与 Caption 矛盾，未自动判定桌面版或 Server")
        candidate = f"Caption={caption} 与 ProductType={product_type} 矛盾，待人工核对"
        name = "Windows"
        version = None
    elif build == "26100" and product_type is None:
        # 关键约束：构建号 26100 不能单凭构建区分 Windows 11 24H2 和 Windows Server 2025。
        force_pending = True
        icon = None
        version = None
        name = "Windows"
        candidate = "构建号 26100 可能为 Windows 11 24H2 或 Windows Server 2025，缺少 ProductType，待确认"
        warnings.append(candidate)
    elif pt_is_server or (caption_is_server and product_type is None):
        icon = "server"
        name = caption or "Windows Server"
        version = display_version or (raw_version if raw_version != build else None)
        if product_type is None:
            force_pending = True
            candidate = "缺少 ProductType，仅按 Caption 暂标为 Server 待确认"
            warnings.append(candidate)
    elif pt_is_desktop:
        if caption_is_win11:
            icon = "windows-11"
        elif caption_is_win10:
            icon = "windows-10"
        else:
            icon = None
            force_pending = True
            candidate = "ProductType=1（工作站），但缺少明确 Windows 10/11 标题，待确认"
            warnings.append(candidate)
        name = caption or "Windows"
        version = display_version or (raw_version if raw_version != build else None)
    else:
        force_pending = True
        icon = None
        name = caption or "Windows"
        version = None
        candidate = "缺少 ProductType，无法确认 Windows 桌面或 Server 版本"
        warnings.append(candidate)

    os_info = {
        "id": icon,
        "name": name,
        "version": version,
        "edition": edition,
        "release": display_version or raw_version,
        "build": build,
        "kernel": kernel,
        "arch": arch,
        "cpuArch": cpu_arch,
        "processArch": process_arch,
        "productType": product_type,
        "candidate": candidate,
    }
    if force_pending:
        os_info["_force_pending"] = True
    return os_info, conflicts, warnings


def _classify_generic(raw_os: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]], list[str]]:
    raw_id = _opt_str(raw_os, "id", "ID", field="report.os.id")
    icon = raw_id if raw_id in OS_ICON_WHITELIST else None
    os_info = {
        "id": icon,
        "name": _opt_str(raw_os, "prettyName", "PRETTY_NAME", "productName", "caption", "Caption", "name",
                         field="report.os.name"),
        "version": _opt_str(raw_os, "productVersion", "versionId", "VERSION_ID", "displayVersion",
                            "version", field="report.os.version"),
        "edition": _opt_str(raw_os, "edition", field="report.os.edition"),
        "release": _opt_str(raw_os, "release", "idLike", "ID_LIKE", field="report.os.release"),
        "build": _opt_str(raw_os, "buildVersion", "buildNumber", "BuildNumber", "buildId", "BUILD_ID",
                          "build", field="report.os.build"),
        "kernel": _opt_str(raw_os, "kernel", field="report.os.kernel"),
        "arch": _opt_str(raw_os, "arch", "osArchitecture", "OSArchitecture", field="report.os.arch"),
        "cpuArch": _opt_str(raw_os, "cpuArch", field="report.os.cpuArch"),
        "processArch": _opt_str(raw_os, "processArch", field="report.os.processArch"),
        "productType": _opt_product_type(raw_os),
        "candidate": None,
    }
    warnings: list[str] = []
    if raw_id and icon is None:
        warnings.append(f"未知系统图标键 '{raw_id}'，已忽略")
    return os_info, [], warnings


def parse_host_report(payload: Any) -> dict[str, Any]:
    """解析并校验结构化只读主机报告。绝不执行任何提交内容。"""
    reject_forbidden_report_keys(payload)
    envelope = check_known_keys(payload, REPORT_ENVELOPE_KEYS, "body")
    revision = envelope.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
        raise APIError(422, "revision 必须是正整数", code="validation_error", details={"field": "revision"})

    provenance = clean_enum(envelope.get("provenance"), REPORT_PROVENANCES, "provenance", default="manual")
    source = clean_str(envelope.get("source"), "source", max_len=120) or (
        "主机报告" if provenance == "collected" else "手工输入报告"
    )
    reported_at = parse_timestamp(envelope.get("reportedAt"), "reportedAt", required=False)

    body = check_known_keys(envelope.get("report"), REPORT_BODY_KEYS, "report")
    platform = (clean_str(body.get("platform"), "report.platform", max_len=32) or "unknown").lower()
    if platform not in ("macos", "linux", "windows", "android", "ios", "openwrt", "other", "unknown"):
        raise APIError(422, f"不支持的报告平台：{platform}", code="validation_error", details={"field": "report.platform"})

    hostname = clean_str(body.get("hostname"), "report.hostname", max_len=120)
    hardware_model = clean_str(body.get("hardwareModel"), "report.hardwareModel", max_len=120)
    notes = clean_str(body.get("notes"), "report.notes", max_len=1000)

    has_addresses = "addresses" in body and body["addresses"] is not None
    default_conf = "confirmed" if (provenance == "collected" and reported_at) else (
        "manual" if provenance == "manual" else "pending"
    )
    address_records = (
        normalize_address_records(
            body["addresses"], "report.addresses",
            default_source=source, default_confirmation=default_conf,
        ) if has_addresses else None
    )
    if address_records is not None and reported_at:
        for rec in address_records:
            if rec["at"] is None:
                rec["at"] = reported_at

    has_os = "os" in body and body["os"] is not None
    os_info: dict[str, Any] | None = None
    conflicts: list[dict[str, Any]] = []
    warnings: list[str] = []
    if has_os:
        raw_os = check_known_keys(body["os"], REPORT_OS_KEYS, "report.os")
        if platform == "macos":
            os_info, c, w = _classify_macos(raw_os)
        elif platform == "linux":
            os_info, c, w = _classify_linux(raw_os)
        elif platform == "windows":
            os_info, c, w = _classify_windows(raw_os)
        else:
            os_info, c, w = _classify_generic(raw_os)
        conflicts.extend(c)
        warnings.extend(w)

        force_pending = bool(os_info.pop("_force_pending", False))
        if force_pending or reported_at is None or provenance == "pending":
            confidence = "pending"
            if reported_at is None:
                warnings.append("报告未提供 reportedAt 观测时间，已标记为待确认，未伪造观测时间")
        elif provenance == "manual":
            confidence = "manual"
        else:
            confidence = "confirmed"
        os_info["confidence"] = confidence
        os_info["source"] = source
        os_info["at"] = reported_at
        os_info["conflicts"] = list(conflicts)
    elif reported_at is None:
        warnings.append("报告未提供 reportedAt 观测时间，未伪造观测时间")

    has_services_collected = "servicesCollected" in body and body["servicesCollected"] is not None
    services_collected = clean_bool(body.get("servicesCollected"), "report.servicesCollected") if has_services_collected else None
    has_services = "services" in body and body["services"] is not None
    if services_collected is False and has_services:
        raise APIError(
            422,
            "servicesCollected=false 时不得同时提交 services 列表",
            code="services_collection_conflict",
            details={"field": "report.services"},
        )
    if services_collected is True and not has_services:
        raise APIError(
            422,
            "servicesCollected=true 时必须显式提供 services 列表（空清单请传 []）",
            code="services_collection_missing",
            details={"field": "report.services"},
        )
    services: list[dict[str, Any]] | None = None
    if has_services:
        services = validate_services(body["services"], "report.services")
        if services_collected is None and len(services) == 0:
            raise APIError(
                422,
                "提交空 services 数组时必须显式指定 servicesCollected=true，避免误清空现有服务",
                code="services_collection_ambiguous",
                details={"field": "report.servicesCollected"},
            )
        for svc in services:
            svc["source"] = source
            svc["at"] = reported_at
            svc["confirmation"] = default_conf
            if reported_at is None and svc.get("state") == "running":
                # 无观测时间的报告不得宣称服务“当前正在运行”。
                svc["state"] = "unknown"
                warnings.append(f"服务「{svc['name']}」缺少观测时间 reportedAt，状态已降为 unknown")

    normalized_for_hash = {
        "provenance": provenance,
        "source": source,
        "reportedAt": reported_at,
        "platform": platform,
        "hostname": hostname,
        "hardwareModel": hardware_model,
        "addresses": address_records,
        "os": os_info,
        "servicesCollected": services_collected,
        "services": services,
        "notes": notes,
    }
    fingerprint = canonical_report_fingerprint(normalized_for_hash)

    return {
        "revision": revision,
        "provenance": provenance,
        "source": source,
        "reportedAt": reported_at,
        "platform": platform,
        "hostname": hostname,
        "hardwareModel": hardware_model,
        "addresses": address_records,
        "os": os_info,
        "servicesCollected": services_collected,
        "services": services,
        "notes": notes,
        "conflicts": conflicts,
        "warnings": warnings,
        "fingerprint": fingerprint,
        "canonicalPayload": normalized_for_hash,
    }
