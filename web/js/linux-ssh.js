/**
 * 第二层：单台已核实 Linux 设备的单次只读 SSH 采集独立表单与接线模块。
 *
 * 安全设计：
 * - 无全局副作用、无直接网络请求（fetch/XHR/WebSocket/sendBeacon），全部通过回调传递：
 *     - onSaveBinding(deviceId, payload, { signal }) -> PUT /api/devices/{id}/ssh-binding
 *     - onCollect(deviceId, payload, { signal })     -> POST /api/devices/{id}/collect/linux-ssh
 *     - onAuthRequired(info)                         -> 401 面板管理令牌失效时回调宿主鉴权状态机
 * - 允许本机回环（localhost / 127.0.0.1 / [::1]）、严格私有内网 IP（RFC 1918 / IPv6 ULA）HTTP 或外部 HTTPS 打开凭据提交。
 * - 不提供任意主机输入：仅允许从当前设备已绑定的私有单播 IP 字面量中选择。
 * - 不提供任何命令/脚本/代理/隧道/agent/路径参数。
 * - 密码、私钥文本、本地私钥文件内容与加密口令仅在本次操作内存中持有：
 *   禁止写入 localStorage/sessionStorage/Cookie/URL/history/dataset/window/console/日志/异常，
 *   并在提交完成/失败/取消/清空/切换方式或地址/退出/刷新/401/销毁时立即清空。
 * - 每次异步操作携带 monotonic requestSeq + deviceId + AbortController，严格防止跨设备串台。
 * - 已知非 Linux 设备不渲染采集操作；未知系统设备必须经管理员勾选核实为 Linux 后才解锁。
 */

export const SSH_USERNAME_PATTERN = /^[a-zA-Z_][a-zA-Z0-9._-]{0,31}$/;
export const SSH_FINGERPRINT_PATTERN = /^SHA256:[A-Za-z0-9+/]{43}$/;
export const SSH_HOST_KEY_TYPES = Object.freeze([
  "ssh-ed25519",
  "ecdsa-sha2-nistp256",
  "ecdsa-sha2-nistp384",
  "ecdsa-sha2-nistp521",
  "rsa-sha2-256",
  "rsa-sha2-512",
  "ssh-rsa",
]);
export const MAX_PRIVATE_KEY_BYTES = 32768;
export const MAX_SECRET_LEN = 512;

const PRIVATE_KEY_BEGIN_RE = /-----BEGIN (?:OPENSSH|RSA|EC|ENCRYPTED|DSA)? ?PRIVATE KEY-----/;
const PRIVATE_KEY_END_RE = /-----END (?:OPENSSH|RSA|EC|ENCRYPTED|DSA)? ?PRIVATE KEY-----/;

const LINUX_OS_IDS = new Set([
  "linux",
  "ubuntu",
  "debian",
  "fedora",
  "archlinux",
  "linuxmint",
  "alpinelinux",
  "openwrt",
  "proxmox",
  "truenas",
  "unraid",
  "openmediavault",
]);

const NON_LINUX_OS_IDS = new Set([
  "macos",
  "windows-10",
  "windows-11",
  "android",
  "ios",
]);

const LINUX_NAME_RE = /\b(linux|ubuntu|debian|fedora|arch(?:\s*linux)?|alpine|openwrt|proxmox|pve|truenas|unraid|openmediavault|centos|rhel|rocky|almalinux|suse|opensuse|manjaro|nixos|kali|raspbian|mint)\b/i;
const NON_LINUX_NAME_RE = /\b(macos|mac\s+os|darwin|os\s*x|windows|win10|win11|android|ios|ipados|freebsd|openbsd|netbsd|esxi|vmware\s+esxi)\b/i;

const FORBIDDEN_SECRET_PATTERNS = [
  /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----/g,
  /\b(bearer)\s+[A-Za-z0-9._~+/=-]{8,}/gi,
  /\b([A-Z0-9_]*(?:PASS(?:WORD|WD)?|SECRET|TOKEN|API[_-]?KEY|PRIVATE[_-]?KEY)[A-Z0-9_]*)\s*[:=]\s*[^\s,;'"<>]+/gi,
];

function redactMessage(raw, secrets = []) {
  let out = raw === null || raw === undefined ? "" : String(raw);
  for (const re of FORBIDDEN_SECRET_PATTERNS) {
    out = out.replace(re, "[已脱敏]");
  }
  for (const s of secrets) {
    if (typeof s === "string" && s.length >= 3) {
      out = out.split(s).join("[已脱敏]");
    }
  }
  return out.slice(0, 400);
}

function isLoopbackHost(hostname) {
  if (typeof hostname !== "string") return false;
  const h = hostname.trim().toLowerCase();
  return h === "localhost" || h === "127.0.0.1" || h === "::1" || h === "[::1]";
}

/**
 * 允许 HTTPS 页面（如外部反向代理），或本机回环/严格私有内网 IP（RFC 1918 / IPv6 ULA）HTTP。
 */
export function isTrustedTransport(loc = globalThis.location) {
  if (!loc || typeof loc.protocol !== "string") {
    return { trusted: false, reason: "无法确认当前页面传输协议，已禁用凭据提交。" };
  }
  const proto = loc.protocol.toLowerCase();
  if (proto === "https:") {
    return { trusted: true, reason: null };
  }
  if (proto === "http:") {
    const hostname = typeof loc.hostname === "string" ? loc.hostname : "";
    if (isLoopbackHost(hostname) || validatePrivateTargetIp(hostname).ok) {
      return { trusted: true, reason: null };
    }
  }
  return {
    trusted: false,
    reason: "当前页面通过非回环、非私有内网的明文 HTTP 访问。为防止凭据暴露于公网或非受信域名，已阻止提交；请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问。",
  };
}

const MOBILE_NON_SSH_IDS = new Set(["android", "ios", "ipados"]);
const MACOS_OS_IDS = new Set(["macos", "darwin", "osx", "os-x"]);
const WINDOWS_OS_IDS = new Set(["windows", "windows-10", "windows-11", "windows-server", "win32"]);
const MACOS_NAME_RE = /\b(macos|mac\s+os|darwin|os\s*x)\b/i;
const WINDOWS_NAME_RE = /\b(windows|win10|win11|win\s*server)\b/i;

/**
 * 判定设备操作系统是否适用第二层跨平台 SSH 自动识别与采集（Linux / macOS / Windows OpenSSH）：
 * - "linux_confirmed":    明确 Linux
 * - "multi_os_supported": 明确 macOS 或 Windows OpenSSH
 * - "non_linux":          移动终端等不适用 SSH 探测的系统（Android/iOS/iPadOS）
 * - "unknown":            未知/待确认，允许通过 SSH 自动识别系统、硬件与服务
 */
export function classifyDeviceOsEligibility(device) {
  const os = device?.os && typeof device.os === "object" ? device.os : {};
  const id = typeof os.id === "string" ? os.id.trim().toLowerCase() : "";
  const name = typeof os.name === "string" ? os.name.trim() : "";
  const kernel = typeof os.kernel === "string" ? os.kernel.trim() : "";

  if ((id && MOBILE_NON_SSH_IDS.has(id)) || (/\b(android|ios|ipados)\b/i.test(name) && !LINUX_NAME_RE.test(name))) {
    return {
      status: "non_linux",
      osFamily: "mobile",
      supported: false,
      label: name || id,
      reason: "移动端设备只需第一层在线观测，不提供 SSH 自动识别入口。",
    };
  }
  if ((id && MACOS_OS_IDS.has(id)) || MACOS_NAME_RE.test(name)) {
    return {
      status: "multi_os_supported",
      osFamily: "macos",
      supported: true,
      label: name || "macOS",
      reason: null,
    };
  }
  if ((id && WINDOWS_OS_IDS.has(id)) || WINDOWS_NAME_RE.test(name)) {
    return {
      status: "multi_os_supported",
      osFamily: "windows",
      supported: true,
      label: name || "Windows OpenSSH",
      reason: null,
    };
  }
  if (id && NON_LINUX_OS_IDS.has(id)) {
    return {
      status: "non_linux",
      osFamily: "other",
      supported: false,
      label: name || id,
      reason: "当前系统暂不支持 SSH 只读自动探测。",
    };
  }
  if (id && LINUX_OS_IDS.has(id)) {
    return { status: "linux_confirmed", osFamily: "linux", supported: true, label: name || id, reason: null };
  }
  if (LINUX_NAME_RE.test(name) || /^linux\b/i.test(kernel)) {
    return { status: "linux_confirmed", osFamily: "linux", supported: true, label: name || "Linux", reason: null };
  }
  return {
    status: "unknown",
    osFamily: "unknown",
    supported: true,
    label: name || "系统未知",
    reason: "支持通过跨平台 SSH（Linux / macOS / Windows OpenSSH）只读探测自动识别系统、硬件型号与运行服务。",
  };
}

export function normalizeAutoPollSeconds(raw) {
  const n = Number(raw);
  if (!Number.isFinite(n) || n <= 0) return 0;
  const rounded = Math.round(n);
  if (rounded < 60) return 60;
  if (rounded > 3600) return 3600;
  return rounded;
}

function parseIpv4Octets(text) {
  const parts = text.split(".");
  if (parts.length !== 4) return null;
  const nums = [];
  for (const p of parts) {
    if (!/^(0|[1-9][0-9]{0,2})$/.test(p)) return null;
    const n = Number(p);
    if (n < 0 || n > 255) return null;
    nums.push(n);
  }
  return nums;
}

function parseIpv6Full(text) {
  let clean = text;
  if (clean.startsWith("[") && clean.endsWith("]")) clean = clean.slice(1, -1);
  if (!clean.includes(":") || /[^0-9a-fA-F:.]/.test(clean)) return null;

  // Handle trailing IPv4-mapped form ::ffff:a.b.c.d
  const lastColon = clean.lastIndexOf(":");
  const tail = clean.slice(lastColon + 1);
  let v4Tail = null;
  if (tail.includes(".")) {
    v4Tail = parseIpv4Octets(tail);
    if (!v4Tail) return null;
    const hi = ((v4Tail[0] << 8) | v4Tail[1]).toString(16);
    const lo = ((v4Tail[2] << 8) | v4Tail[3]).toString(16);
    clean = `${clean.slice(0, lastColon)}:${hi}:${lo}`;
  }

  const dblParts = clean.split("::");
  if (dblParts.length > 2) return null;
  const left = dblParts[0] ? dblParts[0].split(":") : [];
  const right = dblParts.length === 2 && dblParts[1] ? dblParts[1].split(":") : [];
  if (dblParts.length === 1 && left.length !== 8) return null;
  if (dblParts.length === 2 && left.length + right.length >= 8) return null;
  const missing = dblParts.length === 2 ? 8 - left.length - right.length : 0;
  const groups = [...left, ...Array(missing).fill("0"), ...right];
  if (groups.length !== 8) return null;
  const words = [];
  for (const g of groups) {
    if (!/^[0-9a-fA-F]{1,4}$/.test(g)) return null;
    words.push(parseInt(g, 16));
  }
  // Unwrap IPv4-mapped IPv6 ::ffff:0:0/96
  const isMapped = words[0] === 0 && words[1] === 0 && words[2] === 0 && words[3] === 0 && words[4] === 0 && words[5] === 0xffff;
  if (isMapped) {
    return {
      version: 4,
      octets: [(words[6] >> 8) & 0xff, words[6] & 0xff, (words[7] >> 8) & 0xff, words[7] & 0xff],
      normalized: `${(words[6] >> 8) & 0xff}.${words[6] & 0xff}.${(words[7] >> 8) & 0xff}.${words[7] & 0xff}`,
    };
  }
  return { version: 6, words, normalized: text.replace(/^\[|\]$/g, "").toLowerCase() };
}

/**
 * 校验私有单播 IP 字面量（与后端 lan/ssh_policy.py 对齐）：
 * 拒绝域名、空白、区域索引、回环、链路本地、元数据、组播、保留、广播与公网地址。
 */
export function validatePrivateTargetIp(rawHost) {
  if (typeof rawHost !== "string" || !rawHost) {
    return { ok: false, error: "请选择设备已绑定的私有 IP 地址。" };
  }
  if (/\s/.test(rawHost)) {
    return { ok: false, error: "地址不得包含空白字符。" };
  }
  if (rawHost.includes("%")) {
    return { ok: false, error: "地址不允许包含接口区域索引（%）。" };
  }

  let parsed = null;
  const v4 = parseIpv4Octets(rawHost);
  if (v4) {
    parsed = { version: 4, octets: v4, normalized: v4.join(".") };
  } else {
    parsed = parseIpv6Full(rawHost);
  }
  if (!parsed) {
    return { ok: false, error: "仅允许私有 IP 字面量，禁止域名解析。" };
  }

  if (parsed.version === 4) {
    const [a, b, c, d] = parsed.octets;
    if (a === 127) return { ok: false, error: "禁止连接回环地址（127.0.0.0/8）。" };
    if (a === 0) return { ok: false, error: "禁止连接未指定地址（0.0.0.0/8）。" };
    if (a === 169 && b === 254) return { ok: false, error: "禁止连接链路本地或云元数据地址（169.254.0.0/16）。" };
    if (a === 100 && b === 100 && c === 100 && d === 200) return { ok: false, error: "禁止连接云元数据地址（100.100.100.200）。" };
    if (a >= 224) return { ok: false, error: "禁止连接组播、保留或广播地址。" };
    const isRfc1918 = a === 10 || (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168);
    if (!isRfc1918) {
      return { ok: false, error: "地址不在授权私有网段（RFC 1918）内。" };
    }
    return { ok: true, normalized: parsed.normalized, version: 4 };
  }

  const w = parsed.words;
  const allZero = w.every((x) => x === 0);
  if (allZero) return { ok: false, error: "禁止连接未指定地址（::）。" };
  if (w.slice(0, 7).every((x) => x === 0) && w[7] === 1) {
    return { ok: false, error: "禁止连接 IPv6 回环地址（::1）。" };
  }
  if ((w[0] & 0xffc0) === 0xfe80) return { ok: false, error: "禁止连接 IPv6 链路本地地址（fe80::/10）。" };
  if ((w[0] & 0xff00) === 0xff00) return { ok: false, error: "禁止连接 IPv6 组播地址（ff00::/8）。" };
  if ((w[0] & 0xfe00) !== 0xfc00) {
    return { ok: false, error: "IPv6 地址不在授权私有网段（fc00::/7）内。" };
  }
  return { ok: true, normalized: parsed.normalized, version: 6 };
}

export function getEligibleBoundAddresses(device) {
  const rawList = Array.isArray(device?.addresses) ? device.addresses : [];
  const seen = new Set();
  const eligible = [];
  const rejected = [];
  for (const raw of rawList) {
    if (typeof raw !== "string") continue;
    const res = validatePrivateTargetIp(raw);
    if (res.ok) {
      if (!seen.has(res.normalized)) {
        seen.add(res.normalized);
        eligible.push(res.normalized);
      }
    } else {
      rejected.push({ address: raw, reason: res.error });
    }
  }
  return { eligible, rejected };
}

export function validatePort(rawPort) {
  const str = typeof rawPort === "number" ? String(rawPort) : typeof rawPort === "string" ? rawPort.trim() : "";
  if (!/^[1-9][0-9]{0,4}$/.test(str)) {
    return { ok: false, error: "SSH 端口必须是 1–65535 的整数。" };
  }
  const num = Number(str);
  if (!Number.isInteger(num) || num < 1 || num > 65535) {
    return { ok: false, error: "SSH 端口必须在 1–65535 之间。" };
  }
  return { ok: true, value: num };
}

export function validateUsername(rawUser) {
  if (typeof rawUser !== "string") return { ok: false, error: "请输入 SSH 用户名。" };
  const text = rawUser.trim();
  if (!SSH_USERNAME_PATTERN.test(text)) {
    return { ok: false, error: "用户名仅允许字母/下划线开头，含字母、数字、点、连字符或下划线（1–32 位）。" };
  }
  return { ok: true, value: text };
}

export function validateFingerprint(rawFp) {
  if (typeof rawFp !== "string" || !rawFp.trim()) {
    return { ok: false, error: "必须填写经独立渠道核对的 OpenSSH SHA-256 指纹，禁止静默信任未知主机。" };
  }
  const text = rawFp.trim();
  if (!SSH_FINGERPRINT_PATTERN.test(text)) {
    return { ok: false, error: "指纹格式须为 SHA256:<43位无填充Base64>（不支持 MD5 或通配符）。" };
  }
  return { ok: true, value: text };
}

export function validateHostKeyType(rawType) {
  if (rawType === null || rawType === undefined || rawType === "") {
    return { ok: true, value: null };
  }
  if (typeof rawType !== "string" || !SSH_HOST_KEY_TYPES.includes(rawType.trim())) {
    return { ok: false, error: "不支持的主机密钥算法类型。" };
  }
  return { ok: true, value: rawType.trim() };
}

export function validatePrivateKeyText(rawText) {
  if (typeof rawText !== "string" || !rawText.trim()) {
    return { ok: false, error: "请粘贴 PEM/OpenSSH 私钥文本或选择本地私钥文件。" };
  }
  if (rawText.includes("\0")) {
    return { ok: false, error: "私钥内容包含非法控制字符。" };
  }
  if (rawText.length > MAX_PRIVATE_KEY_BYTES) {
    return { ok: false, error: `私钥内容超过大小上限（${MAX_PRIVATE_KEY_BYTES} 字节）。` };
  }
  const trimmed = rawText.trim();
  if (!PRIVATE_KEY_BEGIN_RE.test(trimmed) || !PRIVATE_KEY_END_RE.test(trimmed)) {
    return { ok: false, error: "仅接受内存 PEM/OpenSSH 私钥文本，不接受本机文件路径或非法格式。" };
  }
  return { ok: true, value: `${trimmed}\n`, byteLength: trimmed.length };
}

/**
 * 构建非敏感 SSH 绑定元数据载荷：PUT /api/devices/{id}/ssh-binding
 * 严禁包含密码、私钥、口令、命令行或未绑定主机。
 */
export function buildSshBindingPayload({
  device,
  host,
  port,
  username,
  expectedFingerprint,
  expectedHostKeyType = null,
  fingerprintVerified = false,
  linuxVerified = false,
  autoPollSeconds = 0,
  bindingVersion = null,
}) {
  if (!device || typeof device.id !== "string" || !device.id) {
    return { ok: false, error: "缺少已选设备信息。" };
  }
  if (typeof device.revision !== "number" || !Number.isInteger(device.revision) || device.revision < 1) {
    return { ok: false, error: "缺少有效的设备 revision，请刷新后重试。" };
  }
  const { eligible } = getEligibleBoundAddresses(device);
  const hostCheck = validatePrivateTargetIp(host);
  if (!hostCheck.ok) return { ok: false, error: hostCheck.error };
  if (!eligible.includes(hostCheck.normalized)) {
    return { ok: false, error: "所选地址不在当前设备已绑定的私有地址列表中，已拒绝。" };
  }
  const portCheck = validatePort(port);
  if (!portCheck.ok) return { ok: false, error: portCheck.error };
  const userCheck = validateUsername(username);
  if (!userCheck.ok) return { ok: false, error: userCheck.error };
  const fpCheck = validateFingerprint(expectedFingerprint);
  if (!fpCheck.ok) return { ok: false, error: fpCheck.error };
  const ktCheck = validateHostKeyType(expectedHostKeyType);
  if (!ktCheck.ok) return { ok: false, error: ktCheck.error };
  if (!fingerprintVerified) {
    return { ok: false, error: "请先勾选确认已通过独立渠道核对该 SSH 主机指纹。" };
  }
  const pollRaw = Number(autoPollSeconds ?? 0);
  if (!Number.isFinite(pollRaw) || (pollRaw !== 0 && (pollRaw < 60 || pollRaw > 3600))) {
    return { ok: false, error: "定时巡检间隔须为 0（关闭）或 60–3600 秒。" };
  }
  const payload = {
    revision: device.revision,
    host: hostCheck.normalized,
    port: portCheck.value,
    username: userCheck.value,
    expectedFingerprint: fpCheck.value,
    fingerprintVerified: true,
    linuxVerified: Boolean(linuxVerified),
    autoPollSeconds: Math.round(pollRaw),
  };
  if (Number.isInteger(bindingVersion) && bindingVersion >= 1) {
    payload.bindingVersion = bindingVersion;
  }
  if (ktCheck.value) payload.expectedHostKeyType = ktCheck.value;
  return { ok: true, payload };
}

/**
 * 构建单次只读采集载荷：POST /api/devices/{id}/collect/linux-ssh
 * 严格互斥（password 与 private_key 二选一），不含任何命令/代理/路径参数。
 */
export function buildCollectPayload({
  device,
  host,
  port,
  username,
  expectedFingerprint,
  expectedHostKeyType = null,
  fingerprintVerified = false,
  includeContainers = false,
  authMethod,
  password = "",
  privateKey = "",
  passphrase = "",
}) {
  const bindRes = buildSshBindingPayload({
    device,
    host,
    port,
    username,
    expectedFingerprint,
    expectedHostKeyType,
    fingerprintVerified,
  });
  if (!bindRes.ok) return bindRes;

  let auth;
  if (authMethod === "password") {
    if (typeof password !== "string" || !password) {
      return { ok: false, error: "请输入本次 SSH 登录密码。" };
    }
    if (password.length > MAX_SECRET_LEN || password.includes("\0")) {
      return { ok: false, error: "密码长度超限或包含非法字符。" };
    }
    auth = { method: "password", password };
  } else if (authMethod === "private_key") {
    const keyRes = validatePrivateKeyText(privateKey);
    if (!keyRes.ok) return { ok: false, error: keyRes.error };
    if (typeof passphrase === "string" && passphrase.length > 0) {
      if (passphrase.length > MAX_SECRET_LEN || passphrase.includes("\0")) {
        return { ok: false, error: "私钥口令长度超限或包含非法字符。" };
      }
      auth = { method: "private_key", privateKey: keyRes.value, passphrase };
    } else {
      auth = { method: "private_key", privateKey: keyRes.value };
    }
  } else {
    return { ok: false, error: "请选择密码或私钥其中一种鉴权方式。" };
  }

  const payload = {
    deviceId: device.id,
    revision: bindRes.payload.revision,
    host: bindRes.payload.host,
    port: bindRes.payload.port,
    username: bindRes.payload.username,
    expectedFingerprint: bindRes.payload.expectedFingerprint,
    includeContainers: Boolean(includeContainers),
    auth,
  };
  if (bindRes.payload.expectedHostKeyType) {
    payload.expectedHostKeyType = bindRes.payload.expectedHostKeyType;
  }
  return { ok: true, payload };
}

/**
 * 将后端采集响应或异常归一化为面板状态机（覆盖成功/未采集/部分/拒绝/指纹变更/连接或认证失败/需重试/服务更新）。
 * 不回显任何敏感信息。
 */
export function classifyCollectOutcome(result, error = null, { secrets = [] } = {}) {
  if (error) {
    const status = Number(error?.status || 0);
    const code = typeof error?.code === "string" ? error.code : "";
    const msg = redactMessage(error?.message || error?.error || "", secrets);
    const details = error?.details && typeof error.details === "object" ? error.details : null;

    if (error?.name === "AbortError") {
      return {
        kind: "aborted",
        tone: "muted",
        title: "已取消本次采集",
        message: "请求已中止，临时凭据已清空。",
        retryable: true,
        needsAuth: false,
      };
    }

    // 区分面板管理令牌 401 与目标主机 SSH 认证失败 401
    if (status === 401 && code !== "auth_failed" && code !== "invalid_credential") {
      return {
        kind: "auth_required",
        tone: "err",
        title: "面板管理令牌无效或已过期",
        message: msg || "请重新输入管理令牌后再执行登记或采集（临时 SSH 凭据已清空）。",
        retryable: false,
        needsAuth: true,
      };
    }

    if (code === "host_key_mismatch" || code === "host_key_type_mismatch" || code === "host_key_unknown" || code === "host_key_reconfirm_required") {
      const obsFp = typeof details?.observedFingerprint === "string" ? details.observedFingerprint : null;
      const obsType = typeof details?.observedHostKeyType === "string" ? details.observedHostKeyType : null;
      return {
        kind: "host_key_changed",
        tone: "warn",
        title: code === "host_key_type_mismatch"
          ? "主机密钥算法不一致"
          : code === "host_key_reconfirm_required"
            ? "主机指纹待重新核对"
            : "主机指纹变更（已中止连接）",
        message: msg || "未发送密码或私钥。请通过独立渠道核对新指纹，确认后再重新保存绑定。",
        observedFingerprint: obsFp && SSH_FINGERPRINT_PATTERN.test(obsFp) ? obsFp : null,
        observedHostKeyType: obsType && SSH_HOST_KEY_TYPES.includes(obsType) ? obsType : null,
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "auth_failed" || code === "invalid_credential") {
      return {
        kind: "auth_failed",
        tone: "err",
        title: "认证失败（用户名或凭据不符）",
        message: msg || "目标主机拒绝了本次用户名、密码或私钥（未自动尝试其他凭据）。请核对后重试。",
        retryable: true,
        needsAuth: false,
      };
    }

    if (code === "address_reuse_conflict") {
      return {
        kind: "retry_needed",
        tone: "warn",
        title: "地址复用冲突，已拒绝采集",
        message: msg || "该 IP 同时出现在其他设备中，请先在设备管理或发现队列核实归属后再采集。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "revision_conflict" || code === "binding_version_conflict" || code === "binding_changed" || status === 409) {
      return {
        kind: "retry_needed",
        tone: "warn",
        title: "设备或绑定已变更，需刷新重试",
        message: msg || "记录已被其他操作更新（409），请刷新详情后重新确认再试。",
        retryable: true,
        needsAuth: false,
      };
    }

    if (code === "concurrency_limited" || status === 429) {
      return {
        kind: "retry_needed",
        tone: "warn",
        title: "采集并发受限",
        message: msg || "当前正在执行另一项 SSH 采集，请稍候再试。",
        retryable: true,
        needsAuth: false,
      };
    }

    if (code === "ssh_binding_not_found") {
      return {
        kind: "retry_needed",
        tone: "warn",
        title: "尚未保存主机指纹绑定",
        message: msg || "请先完成第 1、2 步保存绑定后再执行采集。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "insecure_transport" || code === "invalid_host_header") {
      return {
        kind: "rejected",
        tone: "err",
        title: "来源不安全，已拒绝凭据操作",
        message: msg || "请改用本机回环、私有内网 IP（RFC 1918 / IPv6 ULA）或外部 HTTPS 反向代理访问后再执行 SSH 绑定与采集。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "ssh_collect_disabled") {
      return {
        kind: "rejected",
        tone: "warn",
        title: "SSH 采集未启用",
        message: msg || "服务端尚未启用第二层 SSH 采集（LAN_SSH_ENABLED=1）。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "dependency_missing") {
      return {
        kind: "rejected",
        tone: "err",
        title: "服务端缺少 SSH 依赖",
        message: msg || "服务端未安装 AsyncSSH 依赖，无法发起采集。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "target_not_allowed" || code === "target_not_bound" || status === 403 || code === "unsupported_os" || code === "linux_verification_required") {
      return {
        kind: "rejected",
        tone: "err",
        title: code === "unsupported_os"
          ? "目标系统非 Linux"
          : code === "linux_verification_required"
            ? "需先核实为 Linux"
            : "请求被安全策略拒绝",
        message: msg || "目标地址未绑定、权限不足或策略不允许访问。",
        retryable: false,
        needsAuth: false,
      };
    }

    if (code === "timeout" || status === 504 || code === "connect_failed" || code === "protocol_error" || status === 502 || status === 0) {
      return {
        kind: "connection_failed",
        tone: "err",
        title: code === "timeout" || status === 504 ? "网络较慢或采集超时" : "连接失败",
        message: msg || "无法连接到目标主机的 SSH 服务，请检查网络、端口或防火墙后重试。",
        retryable: true,
        needsAuth: false,
      };
    }

    return {
      kind: "rejected",
      tone: "err",
      title: status === 503 ? "采集依赖未就绪" : "采集未能完成",
      message: msg || "服务端拒绝或未能完成本次只读采集请求。",
      retryable: status >= 500,
      needsAuth: false,
    };
  }

  // Successful response envelope: { collection: {...}, import: { status, applied, warnings, conflicts, ... } }
  const col = result?.collection && typeof result.collection === "object" ? result.collection : {};
  const imp = result?.import && typeof result.import === "object" ? result.import : {};
  const svcCount = typeof col.serviceCount === "number" ? col.serviceCount : null;
  const sysStatus = typeof col.systemServicesStatus === "string" ? col.systemServicesStatus : "unknown";
  const ctrStatus = typeof col.containerServicesStatus === "string" ? col.containerServicesStatus : "unknown";
  const complete = Boolean(col.servicesComplete);
  const impStatus = typeof imp.status === "string" ? imp.status : null;
  const limitations = Array.isArray(col.limitations) ? col.limitations.map((m) => redactMessage(m, secrets)).filter(Boolean) : [];
  const warnings = Array.isArray(col.warnings) ? col.warnings.map((m) => redactMessage(m, secrets)).filter(Boolean) : [];
  const impWarnings = Array.isArray(imp.warnings) ? imp.warnings.map((m) => redactMessage(m, secrets)).filter(Boolean) : [];

  const serviceSummaryParts = [];
  if (svcCount !== null) {
    if (sysStatus === "unavailable" && svcCount === 0) {
      serviceSummaryParts.push("系统服务未采集/不可用（未误标为 0 项）");
    } else if (complete) {
      serviceSummaryParts.push(`已完整采集 ${svcCount} 项服务（仅同步本来源，保留手工与其他来源）`);
    } else {
      serviceSummaryParts.push(`已部分采集 ${svcCount} 项服务（只增改不删除旧服务，保留手工与其他来源）`);
    }
  }
  if (ctrStatus === "permission_denied") {
    serviceSummaryParts.push("容器服务无权限读取（已标为不可用，未创建假服务）");
  } else if (ctrStatus === "unavailable") {
    serviceSummaryParts.push("容器服务不可用（未创建假服务）");
  }
  if (impStatus === "duplicate") {
    serviceSummaryParts.push("报告与现有观测完全重复，未重复写入");
  } else if (impStatus === "stale_ignored") {
    serviceSummaryParts.push("观测时间早于现有快照，未覆盖新数据");
  } else if (impStatus === "conflict") {
    serviceSummaryParts.push("报告存在冲突，已保留原有已确认数据");
  } else if (impStatus === "applied") {
    serviceSummaryParts.push("已更新至设备只读报告与变更历史");
  }

  const allNotes = [...new Set([...limitations, ...warnings, ...impWarnings])];

  if (impStatus === "conflict") {
    return {
      kind: "conflict",
      tone: "warn",
      title: "采集完成，但存在报告冲突",
      message: serviceSummaryParts.join("；") || "已保留现有已确认快照，请人工核对。",
      notes: allNotes,
      retryable: false,
      needsAuth: false,
    };
  }
  if (sysStatus === "unavailable" && !complete && (svcCount === null || svcCount === 0)) {
    return {
      kind: "uncollected",
      tone: "warn",
      title: "系统信息已更新，服务未采集",
      message: serviceSummaryParts.join("；") || "目标主机无可用服务管理器或权限受限，未误标为已采集 0 项。",
      notes: allNotes,
      retryable: true,
      needsAuth: false,
    };
  }
  if (!complete || sysStatus === "partial" || ctrStatus === "permission_denied" || ctrStatus === "partial" || ctrStatus === "unavailable") {
    return {
      kind: "partial",
      tone: "warn",
      title: "只读采集部分完成",
      message: serviceSummaryParts.join("；") || "部分信息受权限或管理器限制，未删除既有服务。",
      notes: allNotes,
      retryable: true,
      needsAuth: false,
    };
  }
  if (complete && svcCount === 0 && sysStatus !== "unavailable") {
    return {
      kind: "success",
      tone: "ok",
      title: "采集完成 · 0 项服务",
      message: serviceSummaryParts.join("；") || "已确认采集成功，当前主机无检出目标服务（不等于失败）。",
      notes: allNotes,
      retryable: false,
      needsAuth: false,
    };
  }
  return {
    kind: "success",
    tone: "ok",
    title: impStatus === "duplicate" ? "采集完成（无新变化）" : "单次只读采集成功",
    message: serviceSummaryParts.join("；") || "已更新 Linux 系统信息与服务清单。",
    notes: allNotes,
    retryable: false,
    needsAuth: false,
  };
}

function makeEl(doc, tag, attrs = null, children = []) {
  const node = doc.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined || v === false) continue;
      if (k === "class") node.className = v;
      else if (k === "text") node.textContent = String(v);
      else if (k === "dataset" && typeof v === "object") {
        for (const [dk, dv] of Object.entries(v)) {
          if (dv !== null && dv !== undefined) node.dataset[dk] = String(dv);
        }
      } else if (k.startsWith("on") && typeof v === "function") {
        node.addEventListener(k.slice(2).toLowerCase(), v);
      } else if (k === "value" && (tag === "input" || tag === "textarea" || tag === "select")) {
        node.value = String(v);
      } else if (k === "checked" && tag === "input") {
        node.checked = Boolean(v);
      } else if (k === "disabled") {
        node.disabled = Boolean(v);
        if (v) node.setAttribute("disabled", "");
      } else if (v === true) {
        node.setAttribute(k, "");
      } else {
        node.setAttribute(k, String(v));
      }
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === null || child === undefined || child === false) continue;
    node.append(typeof child === "string" ? doc.createTextNode(child) : child);
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

/**
 * 创建单设备 Linux SSH 只读采集表单控制器。
 * 所有敏感凭据仅存在于闭包局部变量中，绝不挂载到对象属性、DOM dataset 或浏览器存储。
 */
export function createLinuxSshController({
  container,
  device,
  canWrite = false,
  isLive = false,
  sshEnabled = true,
  initialFeedback = null,
  onFeedbackChange = null,
  location = globalThis.location,
  windowRef = globalThis.window,
  documentRef = globalThis.document,
  onSaveBinding = null,
  onDeleteBinding = null,
  onCollect = null,
  onAuthRequired = null,
  onResult = null,
  onStateChange = null,
} = {}) {
  if (!container) throw new Error("createLinuxSshController 需要挂载容器 container");
  const doc = documentRef || container.ownerDocument;
  const boundDeviceId = String(device?.id || "");
  const initialBinding = device?.sshBinding && typeof device.sshBinding === "object" ? device.sshBinding : {};
  const eligibility = classifyDeviceOsEligibility(device);
  const transport = isTrustedTransport(location);
  const { eligible: eligibleHosts, rejected: rejectedHosts } = getEligibleBoundAddresses(device);

  // 非敏感表单状态
  let currentDevice = device;
  let linuxVerified = eligibility.supported !== false || Boolean(initialBinding.linuxVerified);
  let autoPollSeconds = normalizeAutoPollSeconds(initialBinding.autoPollSeconds);
  let selectedHost = eligibleHosts.includes(initialBinding.host)
    ? initialBinding.host
    : (eligibleHosts[0] || "");
  let portText = initialBinding.port ? String(initialBinding.port) : "22";
  let usernameText = typeof initialBinding.username === "string" ? initialBinding.username : "";
  let fingerprintText = typeof initialBinding.expectedFingerprint === "string" ? initialBinding.expectedFingerprint : "";
  let hostKeyTypeText = typeof initialBinding.expectedHostKeyType === "string" ? initialBinding.expectedHostKeyType : "";
  let fingerprintVerified = Boolean(initialBinding.expectedFingerprint && SSH_FINGERPRINT_PATTERN.test(initialBinding.expectedFingerprint));
  let includeContainers = false;
  let authMethod = "password"; // "password" | "private_key"
  let keyInputMode = "paste";  // "paste" | "file"
  let busyAction = null;       // null | "save" | "delete" | "collect"
  let outcome = initialFeedback?.outcome || null;          // normalized outcome from classifyCollectOutcome
  let formError = null;
  let bindingSavedNote = initialFeedback?.bindingSavedNote || null;
  let destroyed = false;
  let requestSeq = 0;
  let activeAbortCtrl = null;
  let confirmObservedChecked = false;
  // 服务端已登记且处于 active 状态的绑定才允许发送一次性凭据。
  let activeBinding = initialBinding.expectedFingerprint ? { ...initialBinding } : null;
  let editingBinding = !activeBinding || activeBinding.status !== "active";
  let confirmUnbind = false;
  let advancedOpen = Boolean(hostKeyTypeText);

  function maskFp(fp) {
    if (typeof fp !== "string" || fp.length < 20) return fp || "未知";
    return `${fp.slice(0, 14)}…${fp.slice(-6)}`;
  }

  function focusKeyTarget(key) {
    if (destroyed || !container) return;
    const node = container.querySelector(`[data-focus-key="${key}"]`);
    if (node && typeof node.focus === "function" && !node.disabled) {
      node.focus({ preventScroll: true });
    }
  }

  function notifyFeedback() {
    if (typeof onFeedbackChange === "function") {
      onFeedbackChange({ bindingSavedNote, outcome });
    }
  }

  // 敏感内存凭据（绝不挂到返回对象、window、storage 或日志）
  let secretPassword = "";
  let secretPrivateKey = "";
  let secretPassphrase = "";
  let loadedKeyBytes = 0;

  // 敏感 DOM 引用，方便立即覆写清零
  let passwordInputEl = null;
  let keyTextareaEl = null;
  let keyFileInputEl = null;
  let passphraseInputEl = null;
  let fpVerifyCheckboxEl = null;

  function wipeDomSecrets() {
    if (passwordInputEl) passwordInputEl.value = "";
    if (keyTextareaEl) keyTextareaEl.value = "";
    if (keyFileInputEl) keyFileInputEl.value = "";
    if (passphraseInputEl) passphraseInputEl.value = "";
  }

  function clearSecrets({ rerender = false } = {}) {
    secretPassword = "";
    secretPrivateKey = "";
    secretPassphrase = "";
    loadedKeyBytes = 0;
    wipeDomSecrets();
    if (rerender && !destroyed) render();
  }

  function currentSecretList() {
    return [secretPassword, secretPrivateKey, secretPassphrase].filter((s) => s && s.length >= 3);
  }

  function syncParentBadge() {
    if (destroyed || !container || typeof container.closest !== "function") return;
    if (!isLive || !sshEnabled || eligibility.status === "non_linux") return;
    const sec = container.closest("#dd-sec-ssh");
    const badge = sec?.querySelector?.(".drawer-section-head > .badge");
    if (!badge) return;
    if (activeBinding?.status === "needs_reconfirm") {
      badge.textContent = "指纹待重确认";
      badge.className = "badge is-warn";
    } else if (activeBinding?.status === "active") {
      badge.textContent = "已绑定";
      badge.className = "badge is-ok";
    } else if (eligibility.status === "unknown") {
      badge.textContent = "待核实系统";
      badge.className = "badge";
    } else {
      badge.textContent = "待绑定指纹";
      badge.className = "badge";
    }
  }

  function emitState() {
    syncParentBadge();
    if (typeof onStateChange !== "function") return;
    // 严格仅向外抛出非敏感状态快照
    onStateChange({
      deviceId: boundDeviceId,
      eligibility: eligibility.status,
      transportTrusted: transport.trusted,
      host: selectedHost || null,
      port: portText,
      username: usernameText,
      hasFingerprint: Boolean(fingerprintText.trim()),
      fingerprintVerified,
      authMethod,
      keyInputMode,
      hasSecretInMemory: Boolean(secretPassword || secretPrivateKey || secretPassphrase),
      busyAction,
      outcomeKind: outcome?.kind || null,
      formError,
    });
  }

  function abortActive() {
    if (activeAbortCtrl) {
      try {
        activeAbortCtrl.abort();
      } catch {
        // ignore abort errors
      }
      activeAbortCtrl = null;
    }
  }

  function onPageExit() {
    abortActive();
    clearSecrets({ rerender: false });
  }

  if (windowRef && typeof windowRef.addEventListener === "function") {
    windowRef.addEventListener("pagehide", onPageExit);
    windowRef.addEventListener("beforeunload", onPageExit);
  }

  async function handleFileSelected(ev) {
    const input = ev.target;
    const file = input?.files?.[0] || null;
    // 读取前即清除旧内存密钥与错误
    secretPrivateKey = "";
    loadedKeyBytes = 0;
    formError = null;
    if (!file) {
      render();
      return;
    }
    if (file.size > MAX_PRIVATE_KEY_BYTES) {
      input.value = "";
      formError = `私钥文件超过大小上限（${MAX_PRIVATE_KEY_BYTES} 字节），已拒绝读取。`;
      render();
      return;
    }
    const seqAtStart = requestSeq;
    try {
      const content = typeof file.text === "function"
        ? await file.text()
        : await new Promise((resolve, reject) => {
            if (typeof FileReader !== "function") {
              reject(new Error("当前环境不支持读取本地文件"));
              return;
            }
            const reader = new FileReader();
            reader.onload = () => resolve(String(reader.result || ""));
            reader.onerror = () => reject(new Error("读取本地文件失败"));
            reader.readAsText(file);
          });
      // 立即清空 file input，避免引用驻留
      input.value = "";
      if (destroyed || seqAtStart !== requestSeq || authMethod !== "private_key" || keyInputMode !== "file") {
        return;
      }
      const check = validatePrivateKeyText(content);
      if (!check.ok) {
        formError = check.error;
        render();
        return;
      }
      secretPrivateKey = check.value;
      loadedKeyBytes = check.byteLength;
      outcome = null;
      render();
    } catch {
      input.value = "";
      if (!destroyed) {
        formError = "无法读取所选私钥文件，请核对文件权限或改为粘贴模式。";
        render();
      }
    }
  }

  async function handleSaveBinding() {
    if (destroyed || busyAction !== null) return;
    formError = null;
    bindingSavedNote = null;
    outcome = null;

    if (!isLive || !canWrite) {
      formError = "当前模式为只读，未启用 SSH 绑定登记。";
      render();
      return;
    }
    if (!transport.trusted) {
      formError = transport.reason;
      render();
      return;
    }
    if (!linuxVerified) {
      formError = "请先勾选确认此设备运行 Linux 系统。";
      render();
      return;
    }
    if (typeof onSaveBinding !== "function") {
      formError = "尚未接入 SSH 绑定保存回调（PUT /api/devices/{id}/ssh-binding）。";
      render();
      return;
    }

    const built = buildSshBindingPayload({
      device: currentDevice,
      host: selectedHost,
      port: portText,
      username: usernameText,
      expectedFingerprint: fingerprintText,
      expectedHostKeyType: hostKeyTypeText || null,
      fingerprintVerified,
      linuxVerified,
      autoPollSeconds,
      bindingVersion: activeBinding?.bindingVersion || currentDevice?.sshBinding?.bindingVersion || null,
    });
    if (!built.ok) {
      formError = built.error;
      render();
      return;
    }

    const mySeq = ++requestSeq;
    const myDeviceId = boundDeviceId;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    activeAbortCtrl = ctrl;
    busyAction = "save";
    render();

    try {
      const resp = await onSaveBinding(myDeviceId, built.payload, { signal: ctrl?.signal });
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      if (resp?.binding && typeof resp.binding === "object") {
        activeBinding = { ...resp.binding };
        currentDevice = { ...currentDevice, sshBinding: activeBinding };
        selectedHost = activeBinding.host || selectedHost;
        portText = String(activeBinding.port || portText);
        usernameText = activeBinding.username || usernameText;
        fingerprintText = activeBinding.expectedFingerprint || fingerprintText;
        hostKeyTypeText = activeBinding.expectedHostKeyType || "";
        fingerprintVerified = true;
        editingBinding = false;
        confirmUnbind = false;
      } else if (resp?.device && resp.device.id === myDeviceId) {
        currentDevice = resp.device;
        if (resp.device.sshBinding) {
          activeBinding = { ...resp.device.sshBinding };
          editingBinding = activeBinding.status !== "active";
        }
      } else if (typeof resp?.deviceRevision === "number") {
        currentDevice = { ...currentDevice, revision: resp.deviceRevision };
      }
      bindingSavedNote = `已保存目标 ${built.payload.host}:${built.payload.port}，现在可直接进入第 3 步采集。`;
      notifyFeedback();
      if (typeof onResult === "function") {
        onResult(myDeviceId, { kind: "binding_saved" }, resp);
      }
    } catch (err) {
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      const mapped = classifyCollectOutcome(null, err, { secrets: currentSecretList() });
      if (mapped.needsAuth) {
        clearSecrets({ rerender: false });
        if (typeof onAuthRequired === "function") {
          onAuthRequired({ deviceId: myDeviceId, message: mapped.message, code: err?.code || "unauthorized" });
        }
      }
      outcome = mapped;
    } finally {
      if (mySeq === requestSeq && !destroyed) {
        activeAbortCtrl = null;
        busyAction = null;
        render();
      }
    }
  }

  async function handleDeleteBinding() {
    if (destroyed || busyAction !== null || !activeBinding) return;
    if (typeof onDeleteBinding !== "function") return;
    formError = null;
    bindingSavedNote = null;
    outcome = null;
    clearSecrets({ rerender: false });

    const mySeq = ++requestSeq;
    const myDeviceId = boundDeviceId;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    activeAbortCtrl = ctrl;
    busyAction = "delete";
    render();
    try {
      await onDeleteBinding(myDeviceId, activeBinding.bindingVersion || null, { signal: ctrl?.signal });
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      activeBinding = null;
      fingerprintVerified = false;
      editingBinding = true;
      confirmUnbind = false;
      currentDevice = { ...currentDevice, sshBinding: null };
      bindingSavedNote = "已解除该设备的 SSH 绑定与指纹（原有报告与服务清单已保留）。";
      notifyFeedback();
      if (typeof onResult === "function") {
        onResult(myDeviceId, { kind: "binding_deleted" }, null);
      }
    } catch (err) {
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      const mapped = classifyCollectOutcome(null, err, { secrets: [] });
      outcome = mapped;
      if (mapped.needsAuth && typeof onAuthRequired === "function") {
        onAuthRequired({ deviceId: myDeviceId, message: mapped.message, code: err?.code || "unauthorized" });
      }
    } finally {
      if (mySeq === requestSeq && !destroyed) {
        activeAbortCtrl = null;
        busyAction = null;
        render();
      }
    }
  }

  async function handleCollect() {
    if (destroyed || busyAction !== null) return;
    formError = null;
    bindingSavedNote = null;
    outcome = null;

    if (!isLive || !canWrite) {
      formError = "当前模式为只读，未启用 SSH 采集操作。";
      render();
      return;
    }
    if (!transport.trusted) {
      clearSecrets({ rerender: false });
      formError = transport.reason;
      render();
      return;
    }
    if (!linuxVerified) {
      formError = "请先勾选确认此设备运行 Linux 系统。";
      render();
      return;
    }
    if (!activeBinding || activeBinding.status !== "active") {
      clearSecrets({ rerender: false });
      formError = activeBinding?.status === "needs_reconfirm"
        ? "检测到 SSH 主机指纹异动，请先重新核对并登记新指纹后再发送凭据。"
        : "请先完成步骤 1：登记并确认 SSH 主机指纹，再发送一次性凭据。";
      render();
      return;
    }
    if (typeof onCollect !== "function") {
      clearSecrets({ rerender: false });
      formError = "尚未接入 SSH 采集回调（POST /api/devices/{id}/collect/ssh），凭据已清空。";
      render();
      return;
    }

    const built = buildCollectPayload({
      device: currentDevice,
      host: selectedHost,
      port: portText,
      username: usernameText,
      expectedFingerprint: fingerprintText,
      expectedHostKeyType: hostKeyTypeText || null,
      fingerprintVerified,
      includeContainers,
      authMethod,
      password: secretPassword,
      privateKey: secretPrivateKey,
      passphrase: secretPassphrase,
    });
    if (!built.ok) {
      formError = built.error;
      render();
      return;
    }

    const usedSecrets = currentSecretList();
    // 即将发出请求前先从控件和闭包中清除引用，降低内存滞留窗口
    const payloadToSend = built.payload;
    clearSecrets({ rerender: false });

    const mySeq = ++requestSeq;
    const myDeviceId = boundDeviceId;
    const ctrl = typeof AbortController === "function" ? new AbortController() : null;
    activeAbortCtrl = ctrl;
    busyAction = "collect";
    render();

    try {
      const resp = await onCollect(myDeviceId, payloadToSend, { signal: ctrl?.signal });
      // 无论是否过期，立即擦除发送对象上的凭据引用
      if (payloadToSend?.auth) {
        delete payloadToSend.auth.password;
        delete payloadToSend.auth.privateKey;
        delete payloadToSend.auth.passphrase;
      }
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      if (resp?.import?.device && resp.import.device.id === myDeviceId) {
        currentDevice = resp.dockerImport?.device || resp.import.device;
      }
      if (activeBinding) {
        activeBinding = {
          ...activeBinding,
          lastCollectAt: resp?.collection?.observedAt || activeBinding.lastCollectAt,
          lastCollectStatus: resp?.collection?.servicesComplete ? "complete" : "partial",
        };
      }
      outcome = classifyCollectOutcome(resp, null, { secrets: usedSecrets });
      confirmObservedChecked = false;
      notifyFeedback();
      if (typeof onResult === "function") {
        onResult(myDeviceId, outcome, resp);
      }
    } catch (err) {
      if (payloadToSend?.auth) {
        delete payloadToSend.auth.password;
        delete payloadToSend.auth.privateKey;
        delete payloadToSend.auth.passphrase;
      }
      if (destroyed || mySeq !== requestSeq || myDeviceId !== boundDeviceId) return;
      const mapped = classifyCollectOutcome(null, err, { secrets: usedSecrets });
      if (mapped.kind === "host_key_changed" && activeBinding) {
        activeBinding = { ...activeBinding, status: "needs_reconfirm" };
        editingBinding = true;
      }
      outcome = mapped;
      confirmObservedChecked = false;
      if (mapped.needsAuth && typeof onAuthRequired === "function") {
        onAuthRequired({ deviceId: myDeviceId, message: mapped.message, code: err?.code || "unauthorized" });
      }
    } finally {
      if (payloadToSend?.auth) {
        delete payloadToSend.auth.password;
        delete payloadToSend.auth.privateKey;
        delete payloadToSend.auth.passphrase;
      }
      clearSecrets({ rerender: false });
      if (mySeq === requestSeq && !destroyed) {
        activeAbortCtrl = null;
        busyAction = null;
        render();
      }
    }
  }

  function renderStatusBox() {
    if (!outcome) return null;
    const toneCls = outcome.tone === "ok" ? "is-ok" : outcome.tone === "warn" ? "is-warn" : outcome.tone === "err" ? "is-err" : "";
    const box = makeEl(doc, "div", { class: `lssh-status-box ${toneCls}`, role: outcome.tone === "err" ? "alert" : "status" }, [
      makeEl(doc, "div", { class: "lssh-status-head" }, [
        makeEl(doc, "span", { text: outcome.title }),
        outcome.retryable ? makeEl(doc, "span", { class: "badge is-warn", text: "可重试" }) : null,
      ]),
      makeEl(doc, "div", { text: outcome.message }),
    ]);
    if (Array.isArray(outcome.notes) && outcome.notes.length > 0) {
      box.append(
        makeEl(doc, "ul", { class: "lssh-meta-list" }, outcome.notes.map((n) => makeEl(doc, "li", { text: n }))),
      );
    }

    const actionRow = [];
    if (["success", "partial", "uncollected"].includes(outcome.kind)) {
      actionRow.push(
        makeEl(doc, "button", {
          type: "button",
          class: "lssh-btn-ghost",
          text: "查看服务清单 ↑",
          onClick: () => {
            const sec = doc.getElementById("dd-sec-services");
            if (sec && typeof sec.scrollIntoView === "function") {
              sec.scrollIntoView({ behavior: "smooth", block: "start" });
            }
          },
        }),
      );
    }
    if (outcome.kind === "auth_failed" || outcome.kind === "connection_failed") {
      actionRow.push(
        makeEl(doc, "button", {
          type: "button",
          class: "lssh-btn-ghost",
          text: outcome.kind === "auth_failed" ? "重新核对凭据" : "重试连接",
          onClick: () => {
            focusKeyTarget(authMethod === "password" ? "password" : "key-input");
          },
        }),
      );
    }
    if (actionRow.length > 0) {
      box.append(makeEl(doc, "div", { class: "lssh-actions" }, actionRow));
    }

    if (outcome.kind === "host_key_changed" && outcome.observedFingerprint) {
      box.append(
        makeEl(doc, "div", { class: "lssh-fp-box" }, [
          makeEl(doc, "div", { class: "lssh-hint", text: "远端上报新指纹（未信任，请先通过独立渠道核对）：" }),
          makeEl(doc, "div", { class: "lssh-fp-val", text: `${outcome.observedFingerprint}${outcome.observedHostKeyType ? ` (${outcome.observedHostKeyType})` : ""}` }),
          makeEl(doc, "label", { class: "lssh-check" }, [
            makeEl(doc, "input", {
              type: "checkbox",
              checked: confirmObservedChecked,
              onChange: (ev) => {
                confirmObservedChecked = Boolean(ev.target.checked);
                render();
              },
            }),
            makeEl(doc, "span", { text: "我已通过独立渠道确认上述新指纹属于该设备" }),
          ]),
          makeEl(doc, "div", { class: "lssh-actions" }, [
            makeEl(doc, "button", {
              type: "button",
              class: "lssh-btn-ghost",
              disabled: !confirmObservedChecked,
              text: "填入第 2 步并去保存",
              onClick: () => {
                fingerprintText = outcome.observedFingerprint;
                if (outcome.observedHostKeyType) hostKeyTypeText = outcome.observedHostKeyType;
                fingerprintVerified = true;
                editingBinding = true;
                confirmObservedChecked = false;
                outcome = null;
                render();
                focusKeyTarget("save-binding");
              },
            }),
          ]),
        ]),
      );
    }
    return box;
  }

  function render() {
    if (destroyed) return;
    // Preserve focus key across non-destructive rerenders (never store/restore secret values)
    const activeEl = doc.activeElement;
    const restoreFocusKey = activeEl && container.contains(activeEl)
      ? activeEl.getAttribute?.("data-focus-key")
      : null;

    wipeDomSecrets();
    passwordInputEl = null;
    keyTextareaEl = null;
    keyFileInputEl = null;
    passphraseInputEl = null;
    fpVerifyCheckboxEl = null;
    clearNode(container);

    const idPrefix = `lssh-${boundDeviceId.replace(/[^a-zA-Z0-9_-]/g, "") || "dev"}`;
    const root = makeEl(doc, "div", { class: "lssh-root", dataset: { lsshDeviceId: boundDeviceId } });

    // 1. 已知移动设备等不适用 SSH 探测的系统：极简一行提示，不渲染任何表单
    if (eligibility.status === "non_linux") {
      root.append(
        makeEl(doc, "div", { class: "dd-nonlinux-row" }, [
          makeEl(doc, "span", { text: `跨平台 SSH 自动识别：不适用（当前识别为 ${eligibility.label}）` }),
          makeEl(doc, "span", { class: "badge", text: "无需 SSH" }),
        ]),
      );
      container.append(root);
      emitState();
      return;
    }

    // 2. 演示模式、无写权限或服务端未启用 SSH 采集
    if (!isLive || !canWrite || !sshEnabled) {
      root.append(
        makeEl(doc, "div", {
          class: "passive-note",
          text: !isLive
            ? "演示模式为只读，不会发起真实 SSH 连接。"
            : !canWrite
              ? "当前为只读模式，解锁管理权限后可使用 SSH 按需采集。"
              : "服务端尚未启用第二层 SSH 采集（LAN_SSH_ENABLED=1）。",
        }),
      );
      if (isLive && activeBinding) {
        root.append(
          makeEl(doc, "div", {
            class: "lssh-hint mono",
            text: `已登记目标：${activeBinding.host}:${activeBinding.port} · ${activeBinding.username}（${activeBinding.status === "active" ? "已绑定" : "待重确认"}）`,
          }),
        );
      }
      container.append(root);
      emitState();
      return;
    }

    // 3. 传输安全校验
    if (!transport.trusted) {
      root.append(
        makeEl(doc, "div", { class: "lssh-status-box is-err", role: "alert" }, [
          makeEl(doc, "div", { class: "lssh-status-head", text: "来源不安全，已阻止凭据输入" }),
          makeEl(doc, "div", { text: transport.reason }),
        ]),
      );
      container.append(root);
      emitState();
      return;
    }

    // 4. 精简顶部安全胶囊（不在同一页面重复大段安全说明）
    root.append(
      makeEl(doc, "div", { class: "lssh-top-bar" }, [
        makeEl(doc, "span", { class: "lssh-readonly-pill", text: "只读 · 凭据仅内存 · 不保存" }),
        activeBinding?.lastCollectAt
          ? makeEl(doc, "span", { class: "lssh-hint mono", text: `上次：${activeBinding.lastCollectAt}` })
          : null,
      ]),
    );

    if (bindingSavedNote) {
      root.append(makeEl(doc, "div", { class: "lssh-status-box is-ok", role: "status", text: bindingSavedNote }));
    }
    if (formError) {
      root.append(makeEl(doc, "div", { class: "lssh-status-box is-err", role: "alert", text: formError }));
    }
    const statusBox = renderStatusBox();
    if (statusBox) root.append(statusBox);

    // 5. 未知系统提示（支持跨平台自动识别，无需阻断操作）
    if (eligibility.status === "unknown") {
      root.append(
        makeEl(doc, "div", { class: "lssh-panel is-auto-identify" }, [
          makeEl(doc, "div", { class: "lssh-hint", text: "自动支持 Linux、macOS 与 Windows OpenSSH 只读探测，成功后将自动写入系统版本、硬件型号与运行服务。" }),
        ]),
      );
    }

    // 6. 无可用私有绑定地址
    if (eligibleHosts.length === 0) {
      root.append(
        makeEl(doc, "div", { class: "lssh-status-box is-warn", role: "status" }, [
          makeEl(doc, "div", { class: "lssh-status-head", text: "无可用的私有 IP 地址" }),
          makeEl(doc, "div", { text: "请先在「编辑设备」中登记 RFC1918 或 fc00::/7 私有 IP（不接受域名或公网地址）。" }),
        ]),
      );
      if (rejectedHosts.length > 0) {
        root.append(
          makeEl(doc, "div", {
            class: "lssh-hint",
            text: `已忽略：${rejectedHosts.map((r) => r.address).join("、")}`,
          }),
        );
      }
      container.append(root);
      emitState();
      return;
    }

    const unlocked = linuxVerified && busyAction === null;
    const bindingActive = Boolean(activeBinding && activeBinding.status === "active");
    const bindingNeedsReconfirm = Boolean(activeBinding && activeBinding.status === "needs_reconfirm");
    const showBindingEditor = editingBinding || !bindingActive;
    const collectUnlocked = unlocked && bindingActive && !showBindingEditor;

    // 顺序步骤指示器
    const step1Cls = !linuxVerified ? "" : (!showBindingEditor ? "is-done" : "is-active");
    const step2Cls = bindingActive && !showBindingEditor
      ? "is-done"
      : bindingNeedsReconfirm
        ? "is-warn"
        : (showBindingEditor && linuxVerified ? "is-active" : "");
    const step3Cls = collectUnlocked ? "is-active" : "";

    root.append(
      makeEl(doc, "ol", { class: "lssh-stepper", "aria-label": "SSH 采集步骤" }, [
        makeEl(doc, "li", { class: `lssh-step ${step1Cls}` }, [
          makeEl(doc, "span", { class: "lssh-step-num", text: step1Cls === "is-done" ? "✓" : "1" }),
          makeEl(doc, "span", { class: "lssh-step-text", text: "确认主机与 IP" }),
        ]),
        makeEl(doc, "li", { class: `lssh-step ${step2Cls}` }, [
          makeEl(doc, "span", { class: "lssh-step-num", text: step2Cls === "is-done" ? "✓" : "2" }),
          makeEl(doc, "span", { class: "lssh-step-text", text: "核对指纹" }),
        ]),
        makeEl(doc, "li", { class: `lssh-step ${step3Cls}` }, [
          makeEl(doc, "span", { class: "lssh-step-num", text: "3" }),
          makeEl(doc, "span", { class: "lssh-step-text", text: "一次采集" }),
        ]),
      ]),
    );

    const form = makeEl(doc, "form", {
      class: "lssh-form",
      autocomplete: "off",
      onSubmit: (ev) => {
        ev.preventDefault();
        handleCollect();
      },
    });

    if (bindingActive && !showBindingEditor) {
      // 已绑定直达采集：将第 1、2 步收成一行摘要卡
      form.append(
        makeEl(doc, "div", { class: "lssh-bound-card" }, [
          makeEl(doc, "div", { class: "lssh-bound-main" }, [
            makeEl(doc, "div", { class: "lssh-bound-target" }, [
              makeEl(doc, "div", { class: "lssh-bound-addr", text: `${activeBinding.host}:${activeBinding.port} · ${activeBinding.username}` }),
              makeEl(doc, "div", { class: "lssh-bound-fp", text: `指纹 ${maskFp(activeBinding.expectedFingerprint)}${activeBinding.expectedHostKeyType ? ` · ${activeBinding.expectedHostKeyType}` : ""}${Number(activeBinding.autoPollSeconds) > 0 ? ` · 每 ${Math.round(Number(activeBinding.autoPollSeconds) / 60)} 分钟巡检` : ""}` }),
            ]),
            makeEl(doc, "span", { class: "badge is-ok", text: "已绑定" }),
          ]),
          makeEl(doc, "div", { class: "lssh-actions" }, [
            makeEl(doc, "button", {
              type: "button",
              class: "lssh-btn-ghost",
              disabled: busyAction !== null,
              text: "修改主机/指纹",
              onClick: () => {
                editingBinding = true;
                confirmUnbind = false;
                clearSecrets({ rerender: true });
              },
            }),
            typeof onDeleteBinding === "function" && !confirmUnbind
              ? makeEl(doc, "button", {
                  type: "button",
                  class: "lssh-btn-ghost is-danger",
                  disabled: busyAction !== null,
                  text: "解绑",
                  onClick: () => {
                    confirmUnbind = true;
                    render();
                  },
                })
              : null,
            confirmUnbind
              ? makeEl(doc, "span", { class: "lssh-inline-confirm" }, [
                  makeEl(doc, "span", { text: "确认解除绑定？" }),
                  makeEl(doc, "button", {
                    type: "button",
                    class: "lssh-btn-ghost is-danger",
                    disabled: busyAction !== null,
                    text: busyAction === "delete" ? "解绑中…" : "确认解绑",
                    onClick: () => handleDeleteBinding(),
                  }),
                  makeEl(doc, "button", {
                    type: "button",
                    class: "lssh-btn-ghost",
                    disabled: busyAction !== null,
                    text: "取消",
                    onClick: () => {
                      confirmUnbind = false;
                      render();
                    },
                  }),
                ])
              : null,
          ]),
        ]),
      );
    } else {
      // 未绑定 / 指纹变更 / 主动编辑：清晰的 1 -> 2 顺序面板
      const advDetails = makeEl(doc, "details", {
        class: "lssh-advanced",
        open: advancedOpen ? true : undefined,
      }, [
        makeEl(doc, "summary", { text: "高级选项（公钥算法锁定）" }),
        makeEl(doc, "div", { class: "lssh-advanced-body" }, [
          makeEl(doc, "div", { class: "lssh-field" }, [
            makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-keytype`, text: "公钥算法（可选）" }),
            makeEl(
              doc,
              "select",
              {
                id: `${idPrefix}-keytype`,
                class: "lssh-select mono",
                disabled: !unlocked,
                dataset: { focusKey: "keytype" },
                onChange: (ev) => { hostKeyTypeText = ev.target.value; },
              },
              [
                makeEl(doc, "option", { value: "", text: "不限（仍校验 SHA-256 指纹）", selected: !hostKeyTypeText }),
                ...SSH_HOST_KEY_TYPES.map((t) =>
                  makeEl(doc, "option", { value: t, text: t, selected: hostKeyTypeText === t }),
                ),
              ],
            ),
          ]),
        ]),
      ]);
      advDetails.addEventListener("toggle", () => { advancedOpen = advDetails.open; });

      form.append(
        makeEl(doc, "div", { class: "lssh-panel" }, [
          makeEl(doc, "div", { class: "lssh-panel-head" }, [
            makeEl(doc, "h5", { class: "lssh-panel-title", text: "1. 确认目标主机与真实 IP" }),
            makeEl(doc, "span", { class: "lssh-hint", text: currentDevice?.name || boundDeviceId }),
          ]),
          makeEl(doc, "div", { class: "lssh-grid-2" }, [
            makeEl(doc, "div", { class: "lssh-field" }, [
              makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-host`, text: "已绑定私有 IP" }),
              makeEl(
                doc,
                "select",
                {
                  id: `${idPrefix}-host`,
                  class: "lssh-select mono",
                  disabled: !unlocked,
                  dataset: { focusKey: "host" },
                  onChange: (ev) => {
                    const next = ev.target.value;
                    if (next !== selectedHost) {
                      selectedHost = next;
                      clearSecrets({ rerender: false });
                      outcome = null;
                      render();
                    }
                  },
                },
                eligibleHosts.map((addr) =>
                  makeEl(doc, "option", { value: addr, text: addr, selected: addr === selectedHost }),
                ),
              ),
            ]),
            makeEl(doc, "div", { class: "lssh-field" }, [
              makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-port`, text: "SSH 端口" }),
              makeEl(doc, "input", {
                id: `${idPrefix}-port`,
                class: "lssh-input mono",
                type: "text",
                inputmode: "numeric",
                autocomplete: "off",
                value: portText,
                disabled: !unlocked,
                dataset: { focusKey: "port" },
                onInput: (ev) => { portText = ev.target.value; },
              }),
            ]),
            makeEl(doc, "div", { class: "lssh-field is-full" }, [
              makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-user`, text: "SSH 只读用户名" }),
              makeEl(doc, "input", {
                id: `${idPrefix}-user`,
                class: "lssh-input mono",
                type: "text",
                autocomplete: "off",
                spellcheck: "false",
                autocapitalize: "off",
                placeholder: "例如 readonly_user",
                value: usernameText,
                disabled: !unlocked,
                dataset: { focusKey: "username" },
                onInput: (ev) => { usernameText = ev.target.value; },
              }),
            ]),
          ]),
          rejectedHosts.length > 0
            ? makeEl(doc, "div", { class: "lssh-hint", text: `已排除非私有/无效地址：${rejectedHosts.map((r) => r.address).join("、")}` })
            : null,
          advDetails,
        ]),
      );

      form.append(
        makeEl(doc, "div", { class: "lssh-panel" }, [
          makeEl(doc, "div", { class: "lssh-panel-head" }, [
            makeEl(doc, "h5", { class: "lssh-panel-title", text: "2. 独立核对并保存主机指纹" }),
            bindingNeedsReconfirm ? makeEl(doc, "span", { class: "badge is-warn", text: "指纹已变更" }) : null,
          ]),
          makeEl(doc, "div", { class: "lssh-field" }, [
            makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-fp`, text: "SSH 主机 SHA-256 指纹 *" }),
            makeEl(doc, "input", {
              id: `${idPrefix}-fp`,
              class: "lssh-input mono",
              type: "text",
              autocomplete: "off",
              spellcheck: "false",
              autocapitalize: "off",
              placeholder: "SHA256:xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx",
              value: fingerprintText,
              disabled: !unlocked,
              dataset: { focusKey: "fingerprint" },
              onInput: (ev) => {
                const next = ev.target.value;
                if (next.trim() !== fingerprintText.trim() && fingerprintVerified) {
                  fingerprintVerified = false;
                  if (fpVerifyCheckboxEl) fpVerifyCheckboxEl.checked = false;
                }
                fingerprintText = next;
              },
            }),
          ]),
          makeEl(doc, "label", { class: "lssh-check" }, [
            (fpVerifyCheckboxEl = makeEl(doc, "input", {
              type: "checkbox",
              checked: fingerprintVerified,
              disabled: !unlocked,
              dataset: { focusKey: "fp-verify" },
              onChange: (ev) => { fingerprintVerified = Boolean(ev.target.checked); },
            })),
            makeEl(doc, "span", { text: "我已通过独立渠道核对该指纹" }),
          ]),
          makeEl(doc, "label", { class: "lssh-check lssh-autopoll-check" }, [
            makeEl(doc, "input", {
              type: "checkbox",
              checked: autoPollSeconds > 0,
              disabled: !unlocked,
              dataset: { focusKey: "auto-poll" },
              onChange: (ev) => {
                autoPollSeconds = ev.target.checked ? 300 : 0;
              },
            }),
            makeEl(doc, "span", { text: "后台定时巡检（每 5 分钟自动更新在线状态）" }),
          ]),
          makeEl(doc, "div", { class: "lssh-actions" }, [
            makeEl(doc, "button", {
              type: "button",
              class: "btn-primary is-sm",
              disabled: !unlocked,
              dataset: { focusKey: "save-binding" },
              text: busyAction === "save" ? "保存中…" : "保存绑定并继续 →",
              onClick: () => handleSaveBinding(),
            }),
            bindingActive
              ? makeEl(doc, "button", {
                  type: "button",
                  class: "lssh-btn-ghost",
                  disabled: busyAction !== null,
                  text: "取消修改",
                  onClick: () => {
                    editingBinding = false;
                    formError = null;
                    render();
                  },
                })
              : null,
          ]),
        ]),
      );
    }

    // 第 3 步：一次采集（密码/私钥二选一）
    const authPanel = makeEl(doc, "div", { class: `lssh-panel${collectUnlocked ? "" : " is-locked"}` }, [
      makeEl(doc, "div", { class: "lssh-panel-head" }, [
        makeEl(doc, "h5", { class: "lssh-panel-title", text: "3. 自动识别硬件、系统与服务（密码 / 私钥）" }),
        collectUnlocked
          ? makeEl(doc, "div", { class: "lssh-seg", role: "tablist", "aria-label": "SSH 鉴权方式" }, [
              makeEl(doc, "button", {
                type: "button",
                role: "tab",
                class: `lssh-seg-btn${authMethod === "password" ? " is-active" : ""}`,
                "aria-selected": authMethod === "password" ? "true" : "false",
                disabled: !collectUnlocked,
                text: "密码",
                onClick: () => {
                  if (authMethod !== "password") {
                    authMethod = "password";
                    clearSecrets({ rerender: true });
                  }
                },
              }),
              makeEl(doc, "button", {
                type: "button",
                role: "tab",
                class: `lssh-seg-btn${authMethod === "private_key" ? " is-active" : ""}`,
                "aria-selected": authMethod === "private_key" ? "true" : "false",
                disabled: !collectUnlocked,
                text: "私钥",
                onClick: () => {
                  if (authMethod !== "private_key") {
                    authMethod = "private_key";
                    clearSecrets({ rerender: true });
                  }
                },
              }),
            ])
          : makeEl(doc, "span", { class: "badge", text: "完成前 2 步后解锁" }),
      ]),
    ]);

    if (!collectUnlocked) {
      authPanel.append(
        makeEl(doc, "div", {
          class: "lssh-hint",
          text: bindingNeedsReconfirm
            ? "主机指纹已变更，请先在第 2 步核对并重新保存绑定。"
            : "保存主机指纹绑定后，即可输入一次性密码或私钥开始采集。",
        }),
      );
      form.append(authPanel);
    } else {
      if (authMethod === "password") {
        passwordInputEl = makeEl(doc, "input", {
          id: `${idPrefix}-password`,
          class: "lssh-input",
          type: "password",
          autocomplete: "new-password",
          spellcheck: "false",
          autocapitalize: "off",
          disabled: !collectUnlocked,
          placeholder: "仅本次使用，完成后立即清空",
          dataset: { sensitive: "true", focusKey: "password" },
          onInput: (ev) => { secretPassword = ev.target.value; },
        });
        authPanel.append(
          makeEl(doc, "div", { class: "lssh-field" }, [
            makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-password`, text: "SSH 登录密码" }),
            passwordInputEl,
          ]),
        );
      } else {
        authPanel.append(
          makeEl(doc, "div", { class: "lssh-seg", role: "tablist", "aria-label": "私钥来源" }, [
            makeEl(doc, "button", {
              type: "button",
              role: "tab",
              class: `lssh-seg-btn${keyInputMode === "paste" ? " is-active" : ""}`,
              "aria-selected": keyInputMode === "paste" ? "true" : "false",
              disabled: !collectUnlocked,
              text: "粘贴私钥",
              onClick: () => {
                if (keyInputMode !== "paste") {
                  keyInputMode = "paste";
                  secretPrivateKey = "";
                  loadedKeyBytes = 0;
                  wipeDomSecrets();
                  render();
                }
              },
            }),
            makeEl(doc, "button", {
              type: "button",
              role: "tab",
              class: `lssh-seg-btn${keyInputMode === "file" ? " is-active" : ""}`,
              "aria-selected": keyInputMode === "file" ? "true" : "false",
              disabled: !collectUnlocked,
              text: "本地文件",
              onClick: () => {
                if (keyInputMode !== "file") {
                  keyInputMode = "file";
                  secretPrivateKey = "";
                  loadedKeyBytes = 0;
                  wipeDomSecrets();
                  render();
                }
              },
            }),
          ]),
        );

        if (keyInputMode === "paste") {
          keyTextareaEl = makeEl(doc, "textarea", {
            id: `${idPrefix}-key-paste`,
            class: "lssh-textarea mono lssh-key-mask",
            autocomplete: "off",
            spellcheck: "false",
            autocapitalize: "off",
            autocorrect: "off",
            disabled: !collectUnlocked,
            placeholder: "-----BEGIN OPENSSH PRIVATE KEY----- ...",
            dataset: { sensitive: "true", focusKey: "key-input" },
            onInput: (ev) => {
              secretPrivateKey = ev.target.value;
              loadedKeyBytes = ev.target.value.length;
            },
          });
          authPanel.append(
            makeEl(doc, "div", { class: "lssh-field" }, [
              makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-key-paste`, text: "粘贴私钥（Ed25519 / RSA / ECDSA）" }),
              keyTextareaEl,
            ]),
          );
        } else {
          keyFileInputEl = makeEl(doc, "input", {
            id: `${idPrefix}-key-file`,
            class: "lssh-input",
            type: "file",
            accept: ".pem,.key,.txt,text/plain",
            disabled: !collectUnlocked,
            dataset: { sensitive: "true", focusKey: "key-input" },
            onChange: (ev) => handleFileSelected(ev),
          });
          authPanel.append(
            makeEl(doc, "div", { class: "lssh-field" }, [
              makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-key-file`, text: "选择本地私钥文件（仅内存读取，不回显）" }),
              makeEl(doc, "div", { class: "lssh-file-row" }, [
                keyFileInputEl,
                loadedKeyBytes > 0
                  ? makeEl(doc, "span", { class: "lssh-file-status", text: `已载入内存（${loadedKeyBytes} 字节）` })
                  : null,
              ]),
            ]),
          );
        }

        passphraseInputEl = makeEl(doc, "input", {
          id: `${idPrefix}-passphrase`,
          class: "lssh-input",
          type: "password",
          autocomplete: "new-password",
          spellcheck: "false",
          autocapitalize: "off",
          disabled: !collectUnlocked,
          placeholder: "未加密可留空",
          dataset: { sensitive: "true", focusKey: "passphrase" },
          onInput: (ev) => { secretPassphrase = ev.target.value; },
        });
        authPanel.append(
          makeEl(doc, "div", { class: "lssh-field" }, [
            makeEl(doc, "label", { class: "lssh-label", for: `${idPrefix}-passphrase`, text: "加密私钥口令（可选）" }),
            passphraseInputEl,
          ]),
        );
      }

      authPanel.append(
        makeEl(doc, "label", { class: "lssh-check" }, [
          makeEl(doc, "input", {
            type: "checkbox",
            checked: includeContainers,
            disabled: !collectUnlocked,
            onChange: (ev) => { includeContainers = Boolean(ev.target.checked); },
          }),
          makeEl(doc, "span", { text: "同时采集 Docker 容器列表（无权限时独立标为不可用）" }),
        ]),
      );

      authPanel.append(
        makeEl(doc, "div", { class: "lssh-actions" }, [
          makeEl(doc, "button", {
            type: "submit",
            class: "btn-primary is-sm",
            disabled: !collectUnlocked,
            text: busyAction === "collect" ? "只读采集中…" : "开始单次只读采集",
          }),
          busyAction !== null
            ? makeEl(doc, "button", {
                type: "button",
                class: "lssh-btn-ghost",
                text: "取消请求",
                onClick: () => {
                  requestSeq += 1;
                  abortActive();
                  clearSecrets({ rerender: false });
                  busyAction = null;
                  outcome = classifyCollectOutcome(null, { name: "AbortError" });
                  render();
                },
              })
            : null,
          makeEl(doc, "button", {
            type: "button",
            class: "lssh-btn-ghost",
            disabled: busyAction !== null,
            text: "清空凭据",
            onClick: () => {
              formError = null;
              clearSecrets({ rerender: true });
            },
          }),
        ]),
      );
      form.append(authPanel);
    }

    root.append(form);
    container.append(root);
    emitState();
    if (restoreFocusKey) focusKeyTarget(restoreFocusKey);
  }

  render();

  return {
    clearSecrets: () => clearSecrets({ rerender: true }),
    hasPendingInput: () => !destroyed && Boolean(busyAction !== null || secretPassword || secretPrivateKey || secretPassphrase),
    updateDevice(nextDevice) {
      if (destroyed) return;
      if (!nextDevice || String(nextDevice.id || "") !== boundDeviceId) {
        // 切换设备时必须销毁旧实例并清空凭据，防止串台
        this.destroy();
        return;
      }
      currentDevice = nextDevice;
      activeBinding = nextDevice.sshBinding ? { ...nextDevice.sshBinding } : activeBinding;
      render();
    },
    destroy() {
      if (destroyed) return;
      destroyed = true;
      requestSeq += 1;
      abortActive();
      clearSecrets({ rerender: false });
      if (windowRef && typeof windowRef.removeEventListener === "function") {
        windowRef.removeEventListener("pagehide", onPageExit);
        windowRef.removeEventListener("beforeunload", onPageExit);
      }
      clearNode(container);
    },
  };
}

/**
 * 适配 web/js/detail.js 既有第二层挂载点协议（window.LAN_LAYER2_HOOKS）。
 * 不在模块导入时自动注册，由宿主在下一阶段显式调用挂载。
 */
export function createLayer2Hook({ onSaveBinding, onDeleteBinding, onCollect, onAuthRequired, onResult, location, windowRef, documentRef } = {}) {
  let activeCtrl = null;
  let activeDeviceId = null;
  let savedFeedback = null; // 仅缓存当前同一设备的非敏感状态横幅，退出/切设备/destroy 立即清空
  return {
    id: "linux-ssh",
    render({ container, device, canWrite, isLive, sshEnabled = false }) {
      const nextDeviceId = String(device?.id || "");
      const sameDevice = activeDeviceId === nextDeviceId;
      const carryFeedback = sameDevice ? savedFeedback : null;
      if (activeCtrl) {
        activeCtrl.destroy();
        activeCtrl = null;
      }
      if (!sameDevice) {
        savedFeedback = null;
      }
      activeDeviceId = nextDeviceId;
      activeCtrl = createLinuxSshController({
        container,
        device,
        canWrite,
        isLive,
        sshEnabled,
        initialFeedback: carryFeedback,
        onFeedbackChange: (fb) => {
          if (activeDeviceId === nextDeviceId) savedFeedback = fb;
        },
        location,
        windowRef,
        documentRef,
        onSaveBinding,
        onDeleteBinding,
        onCollect,
        onAuthRequired,
        onResult,
      });
      return activeCtrl;
    },
    hasPendingInput() {
      return Boolean(activeCtrl?.hasPendingInput?.());
    },
    destroy() {
      activeDeviceId = null;
      savedFeedback = null;
      if (activeCtrl) {
        activeCtrl.destroy();
        activeCtrl = null;
      }
    },
  };
}
