# LAN Panel 只读主机采集脚本（Windows PowerShell 5.1 / 7+）
# - 仅采集基础只读系统信息、局域网 IPv4 地址和监听 TCP 端口
# - 令牌仅允许通过 -TokenFile 或 $env:LAN_DEVICE_TOKEN 环境变量提供（禁止放在 URL 或命令行参数中）
# - 不会输出令牌内容，也不会执行任何远程命令

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$PanelUrl,

    [Parameter(Mandatory = $true)]
    [string]$DeviceId,

    [string]$TokenFile = "",

    [ValidateRange(1, 2147483647)]
    [int]$Revision = 1,

    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

if ($DeviceId -notmatch '^[a-z0-9][a-z0-9_-]{0,63}$') {
    throw "非法的设备 ID：$DeviceId"
}

$uri = $null
if (-not [System.Uri]::TryCreate($PanelUrl.Trim(), [System.UriKind]::Absolute, [ref]$uri)) {
    throw "PanelUrl 不是合法的 URL"
}
if ($uri.Scheme -notin @("http", "https") -or $uri.UserInfo -or $uri.Query -or $uri.Fragment) {
    throw "PanelUrl 必须是无凭据、无查询串的 http(s)://host[:port] 地址"
}
$targetUrl = ($PanelUrl.Trim().TrimEnd('/')) + "/api/devices/$DeviceId/reports"

function Get-CollectorToken {
    param([string]$Path)
    if ($Path) {
        $token = (Get-Content -LiteralPath $Path -Raw -Encoding UTF8).Trim()
    } else {
        $token = if ($env:LAN_DEVICE_TOKEN) { $env:LAN_DEVICE_TOKEN.Trim() } else { "" }
    }
    if (-not $token) {
        throw "缺少采集令牌：请设置 LAN_DEVICE_TOKEN 环境变量或传入 -TokenFile"
    }
    if ($token -match '[\s\x00-\x1f\x7f]') {
        throw "采集令牌格式非法（包含空白或控制字符）"
    }
    return $token
}

function Get-LanIPv4Addresses {
    $records = @()
    $seen = @{}
    try {
        $ips = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction Stop |
            Where-Object {
                $_.IPAddress -notlike '127.*' -and
                $_.IPAddress -notlike '169.254.*' -and
                $_.IPAddress -ne '0.0.0.0'
            }
        foreach ($ip in $ips) {
            $iface = if ($ip.InterfaceAlias) { [string]$ip.InterfaceAlias } else { "unknown" }
            $key = "$($ip.IPAddress)|$iface"
            if (-not $seen.ContainsKey($key)) {
                $seen[$key] = $true
                $records += @{
                    address = [string]$ip.IPAddress
                    kind = "ipv4"
                    interface = $iface
                }
            }
        }
    } catch {
        # 读取网卡地址失败时保持空列表
    }
    return $records
}

function Get-ListeningServices {
    $services = @()
    $seen = @{}
    try {
        $conns = Get-NetTCPConnection -State Listen -ErrorAction Stop
        foreach ($conn in $conns) {
            $port = [int]$conn.LocalPort
            if ($port -lt 1 -or $port -gt 65535) { continue }
            $procName = "tcp-$port"
            if ($conn.OwningProcess -gt 0) {
                try {
                    $proc = Get-Process -Id $conn.OwningProcess -ErrorAction SilentlyContinue
                    if ($proc -and $proc.ProcessName) {
                        $procName = [string]$proc.ProcessName
                    }
                } catch {}
            }
            $key = "$($procName.ToLowerInvariant())|$port"
            if ($seen.ContainsKey($key)) { continue }
            $seen[$key] = $true
            $localAddr = if ($conn.LocalAddress) { [string]$conn.LocalAddress } else { "*" }
            $services += @{
                name = $procName
                type = "tcp-listen"
                endpoint = "${localAddr}:${port}"
                state = "running"
            }
            if ($services.Count -ge 64) { break }
        }
    } catch {
        # 权限不足或不支持时安全跳过
    }
    return $services
}

$osCim = Get-CimInstance -ClassName Win32_OperatingSystem
$hwModel = $null
try {
    $csCim = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
    $parts = @()
    if ($csCim.Manufacturer) { $parts += ([string]$csCim.Manufacturer).Trim() }
    if ($csCim.Model) { $parts += ([string]$csCim.Model).Trim() }
    if ($parts.Count -gt 0) {
        $hwModel = ($parts -join " ").Trim()
    }
} catch {}

$osPayload = @{
    Caption = [string]$osCim.Caption
    ProductType = [int]$osCim.ProductType
    Version = [string]$osCim.Version
    BuildNumber = [string]$osCim.BuildNumber
    OSArchitecture = [string]$osCim.OSArchitecture
}

$reportBody = @{
    platform = "windows"
    hostname = [string]$env:COMPUTERNAME
    addresses = @(Get-LanIPv4Addresses)
    os = $osPayload
}
if ($hwModel) {
    $reportBody["hardwareModel"] = $hwModel
}

$services = @(Get-ListeningServices)
if ($services.Count -gt 0) {
    # 不设置 servicesCollected=true，安全合并而不清空手工登记服务
    $reportBody["services"] = $services
}

$payload = @{
    revision = $Revision
    provenance = "collected"
    source = "report-windows.ps1"
    reportedAt = [System.DateTime]::UtcNow.ToString("yyyy-MM-ddTHH:mm:ssZ")
    report = $reportBody
}

if ($DryRun) {
    $payload | ConvertTo-Json -Depth 6
    exit 0
}

$token = Get-CollectorToken -Path $TokenFile

function Invoke-LanReportPost {
    param([string]$Url, [string]$BearerToken, [hashtable]$BodyObj)
    $jsonBody = $BodyObj | ConvertTo-Json -Depth 6 -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($jsonBody)
    $headers = @{
        "Accept" = "application/json"
        "Authorization" = "Bearer $BearerToken"
    }
    try {
        $resp = Invoke-RestMethod -Method Post -Uri $Url -Headers $headers -ContentType "application/json; charset=utf-8" -Body $bytes -MaximumRedirection 0 -TimeoutSec 15
        return @{ ok = $true; status = 200; data = $resp }
    } catch {
        $statusCode = 0
        $errData = $null
        $webResp = $_.Exception.Response
        if ($webResp) {
            try { $statusCode = [int]$webResp.StatusCode } catch {}
            try {
                $stream = $webResp.GetResponseStream()
                if ($stream) {
                    $reader = New-Object System.IO.StreamReader($stream, [System.Text.Encoding]::UTF8)
                    $rawText = $reader.ReadToEnd()
                    $reader.Close()
                    if ($rawText) { $errData = $rawText | ConvertFrom-Json }
                }
            } catch {}
        }
        return @{ ok = $false; status = $statusCode; data = $errData; message = $_.Exception.Message }
    }
}

$result = Invoke-LanReportPost -Url $targetUrl -BearerToken $token -BodyObj $payload
if (-not $result.ok -and $result.status -eq 409 -and $result.data -and $result.data.details -and $result.data.details.currentRevision) {
    $currentRev = [int]$result.data.details.currentRevision
    if ($currentRev -ge 1 -and $currentRev -ne $Revision) {
        $payload["revision"] = $currentRev
        $result = Invoke-LanReportPost -Url $targetUrl -BearerToken $token -BodyObj $payload
    }
}

if ($result.ok) {
    $st = if ($result.data -and $result.data.status) { [string]$result.data.status } else { "ok" }
    Write-Output "上报成功（HTTP $($result.status)，状态：$st）"
    exit 0
}

$msg = if ($result.data -and $result.data.error) { [string]$result.data.error } else { [string]$result.message }
Write-Error "上报失败（HTTP $($result.status)）：$msg"
exit 1
