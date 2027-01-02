// Strict local asset whitelist — never construct asset URLs directly from untrusted server strings.

const PHOTO_WHITELIST = Object.freeze({
  "mac-mini-m4": { sm: "assets/photos/mac-mini-m4.webp", lg: "assets/photos-lg/mac-mini-m4.webp", label: "Mac mini M4" },
  "mac-mini-2018": { sm: "assets/photos/mac-mini-2018.webp", lg: "assets/photos-lg/mac-mini-2018.webp", label: "Mac mini 2018" },
  "iphone-15-pro": { sm: "assets/photos/iphone-15-pro.webp", lg: "assets/photos-lg/iphone-15-pro.webp", label: "iPhone 15 Pro" },
  "galaxy-s24-ultra": { sm: "assets/photos/galaxy-s24-ultra.webp", lg: "assets/photos-lg/galaxy-s24-ultra.webp", label: "Galaxy S24 Ultra" },
  "nighthawk-ac1900": { sm: "assets/photos/nighthawk-ac1900.webp", lg: "assets/photos-lg/nighthawk-ac1900.webp", label: "NETGEAR Nighthawk AC1900" },
  "thinkpad-t460": { sm: "assets/photos/thinkpad-t460.webp", lg: "assets/photos-lg/thinkpad-t460.webp", label: "Lenovo ThinkPad T460" },
  "focus-g": { sm: "assets/photos/focus-g.webp", lg: "assets/photos-lg/focus-g.webp", label: "Fractal Design Focus G" },
  "qnap-ts-251": { sm: "assets/photos/qnap-ts-251.webp", lg: "assets/photos-lg/qnap-ts-251.webp", label: "QNAP TS-251+" },
  "unifi-ac": { sm: "assets/photos/unifi-ac.webp", lg: "assets/photos-lg/unifi-ac.webp", label: "Ubiquiti UniFi AC" },
  "gs105": { sm: "assets/photos/gs105.webp", lg: "assets/photos-lg/gs105.webp", label: "NETGEAR GS105" },
  "homepod-mini": { sm: "assets/photos/homepod-mini.webp", lg: "assets/photos-lg/homepod-mini.webp", label: "HomePod mini" },
  "tapo-c100": { sm: "assets/photos/tapo-c100.webp", lg: "assets/photos-lg/tapo-c100.webp", label: "TP-Link Tapo C100" },
  "eero-6": { sm: "assets/photos/eero-6.webp", lg: "assets/photos-lg/eero-6.webp", label: "eero 6+" },
  "macbook-pro-16": { sm: "assets/photos/macbook-pro-16.webp", lg: "assets/photos-lg/macbook-pro-16.webp", label: "MacBook Pro 16\"" },
  "synology-ds223j": { sm: "assets/photos/synology-ds223j.webp", lg: "assets/photos-lg/synology-ds223j.webp", label: "Synology DS223j" },
  "ipad-pro-11": { sm: "assets/photos/ipad-pro-11.webp", lg: "assets/photos-lg/ipad-pro-11.webp", label: "iPad Pro 11\"" },
  "apple-tv-4k": { sm: "assets/photos/apple-tv-4k.webp", lg: "assets/photos-lg/apple-tv-4k.webp", label: "Apple TV 4K" },
  "archer-be800": { sm: "assets/photos/archer-be800.webp", lg: "assets/photos-lg/archer-be800.webp", label: "TP-Link Archer BE800" },
  "brother-hl3150cdn": { sm: "assets/photos/brother-hl3150cdn.webp", lg: "assets/photos-lg/brother-hl3150cdn.webp", label: "Brother HL-3150CDN" },
  "lg-oled-tv": { sm: "assets/photos/lg-oled-tv.webp", lg: "assets/photos-lg/lg-oled-tv.webp", label: "LG OLED TV" },
});

const OS_ICON_WHITELIST = Object.freeze({
  "macos": { src: "assets/icons/macos.svg", mono: true, wide: true },
  "windows-10": { src: "assets/icons/windows-10.svg", mono: false, wide: false },
  "windows-11": { src: "assets/icons/windows-11.svg", mono: false, wide: false },
  "linux": { src: "assets/icons/linux.svg", mono: true, wide: false },
  "ubuntu": { src: "assets/icons/ubuntu.svg", mono: true, wide: false },
  "debian": { src: "assets/icons/debian.svg", mono: true, wide: false },
  "fedora": { src: "assets/icons/fedora.svg", mono: true, wide: false },
  "archlinux": { src: "assets/icons/archlinux.svg", mono: true, wide: false },
  "linuxmint": { src: "assets/icons/linuxmint.svg", mono: true, wide: false },
  "alpinelinux": { src: "assets/icons/alpinelinux.svg", mono: true, wide: false },
  "android": { src: "assets/icons/android.svg", mono: true, wide: false },
  "ios": { src: "assets/icons/ios.svg", mono: true, wide: true },
  "openwrt": { src: "assets/icons/openwrt.svg", mono: true, wide: false },
  "truenas": { src: "assets/icons/truenas.svg", mono: true, wide: false },
  "unraid": { src: "assets/icons/unraid.svg", mono: true, wide: false },
  "openmediavault": { src: "assets/icons/openmediavault.svg", mono: true, wide: false },
  // Generic & platform fallbacks from docs/设备素材清单.md
  "server": { src: "assets/icons/server.svg", mono: true, wide: false },
  "hard-drive": { src: "assets/icons/hard-drive.svg", mono: true, wide: false },
  "monitor": { src: "assets/icons/monitor.svg", mono: true, wide: false },
  "proxmox": { src: "assets/icons/proxmox.svg", mono: true, wide: false },
  // Non-logo OS names mapped strictly to neutral generic icons per spec
  "windows-server": { src: "assets/icons/server.svg", mono: true, wide: false },
  "dsm": { src: "assets/icons/hard-drive.svg", mono: true, wide: false },
  "qts": { src: "assets/icons/hard-drive.svg", mono: true, wide: false },
  "quts-hero": { src: "assets/icons/hard-drive.svg", mono: true, wide: false },
});

export function getLocalPhoto(photoKey, size = "sm") {
  if (typeof photoKey !== "string" || !Object.prototype.hasOwnProperty.call(PHOTO_WHITELIST, photoKey)) {
    return null;
  }
  const entry = PHOTO_WHITELIST[photoKey];
  return {
    src: size === "lg" ? entry.lg : entry.sm,
    label: entry.label,
    key: photoKey,
  };
}

export function getLocalOsIcon(osId, confidence) {
  // Per spec: home/confirmed views show brand icon only when confirmed or manual; pending/unknown use neutral monitor icon.
  if (confidence === "pending" || confidence === "unknown") {
    return { ...OS_ICON_WHITELIST.monitor, id: "monitor", neutral: true };
  }
  if (typeof osId === "string" && Object.prototype.hasOwnProperty.call(OS_ICON_WHITELIST, osId)) {
    return { ...OS_ICON_WHITELIST[osId], id: osId, neutral: false };
  }
  return { ...OS_ICON_WHITELIST.monitor, id: "monitor", neutral: true };
}

export function resolveCandidateOsIconId(candidate) {
  if (typeof candidate !== "string") return null;
  const s = candidate.trim().toLowerCase();
  if (!s) return null;
  if (s.includes("ipados") || s.includes("ios") || s.includes("iphone") || s.includes("ipad")) return "ios";
  if (s.includes("macos") || s.includes("mac os") || s.includes("darwin") || s.includes("os x") || s.includes("osx")) return "macos";
  if (s.includes("windows") || s.includes("win11") || s.includes("win10")) return "windows-11";
  if (s.includes("android")) return "android";
  if (s.includes("linux")) return "linux";
  return null;
}

export function getCandidateOsIcon(candidate) {
  const iconId = resolveCandidateOsIconId(candidate);
  if (!iconId || !Object.prototype.hasOwnProperty.call(OS_ICON_WHITELIST, iconId)) return null;
  return { ...OS_ICON_WHITELIST[iconId], id: iconId, neutral: false, candidate: true };
}

export function getRawIconById(iconId) {
  if (typeof iconId === "string" && Object.prototype.hasOwnProperty.call(OS_ICON_WHITELIST, iconId)) {
    return { ...OS_ICON_WHITELIST[iconId], id: iconId };
  }
  return null;
}

export function getPhotoKeys() {
  return Object.keys(PHOTO_WHITELIST);
}
