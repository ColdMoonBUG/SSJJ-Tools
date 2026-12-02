# 自签并加载 probe.sys（测试用）
#
# 前提：管理员 + Secure Boot 关闭（Secure Boot 开着时 testsigning 无法启用）
# 用法：
#   .\sign_and_load.ps1                 # 自签 + 加载
#   .\sign_and_load.ps1 -Unload         # 停止并删除服务
#   .\sign_and_load.ps1 -EnableTestMode # 只开启测试模式（会提示重启）

param(
    [switch]$Unload,
    [switch]$EnableTestMode,
    [string]$Sys = (Join-Path $PSScriptRoot "probe.sys"),
    [string]$Name = "ssjjprobe",
    [string]$Subject = "CN=SSJJProbe Test"
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "需要管理员权限"
    }
}
Assert-Admin

if ($Unload) {
    sc.exe stop $Name 2>$null | Out-Null
    Start-Sleep -Milliseconds 500
    sc.exe delete $Name 2>$null | Out-Null
    Write-Host "[OK] 已卸载 $Name" -ForegroundColor Green
    exit 0
}

if ($EnableTestMode) {
    bcdedit /set testsigning on
    Write-Host "[!] 已开启测试模式，需要重启后生效。重启后再运行本脚本（不带 -EnableTestMode）。" -ForegroundColor Yellow
    exit 0
}

if (-not (Test-Path $Sys)) { throw "找不到 $Sys（先编译）" }
$Sys = (Resolve-Path $Sys).Path

$signtool = Get-ChildItem 'C:\Program Files (x86)\Windows Kits\10\bin' -Recurse -Filter 'signtool.exe' |
            Where-Object { $_.FullName -match '\\x64\\' } |
            Sort-Object FullName -Descending | Select-Object -First 1
if (-not $signtool) { throw "找不到 signtool.exe（需要 Windows SDK）" }

# 1) 建自签代码签名证书（仅本机受信任根 + 代码签名用途）
$cert = Get-ChildItem Cert:\CurrentUser\My |
        Where-Object { $_.Subject -eq $Subject -and $_.NotAfter -gt (Get-Date) } |
        Select-Object -First 1
if (-not $cert) {
    Write-Host "创建自签证书: $Subject"
    $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $Subject `
              -CertStoreLocation Cert:\CurrentUser\My `
              -KeyUsage DigitalSignature -KeyLength 2048 -KeyAlgorithm RSA `
              -NotAfter (Get-Date).AddYears(3)
    $tmp = Export-Certificate -Cert $cert -FilePath (Join-Path $env:TEMP "ssjjprobe.cer")
    Import-Certificate -FilePath $tmp.FullName -CertStoreLocation Cert:\LocalMachine\Root | Out-Null
    Import-Certificate -FilePath $tmp.FullName -CertStoreLocation Cert:\LocalMachine\TrustedPublisher | Out-Null
    Write-Host "已把证书装进 受信任根 / 受信任发布者"
} else {
    Write-Host "复用已有证书: $($cert.Thumbprint)"
}

# 2) 签名
Write-Host "签名 $Sys ..."
& $signtool.FullName sign /v /fd SHA256 /a /s My /n "$Subject" $Sys
if ($LASTEXITCODE -ne 0) { throw "签名失败" }

# 3) 安装并启动
sc.exe stop $Name 2>$null | Out-Null
sc.exe delete $Name 2>$null | Out-Null
Start-Sleep -Milliseconds 300

Write-Host "创建服务 ..."
sc.exe create $Name type= kernel start= demand error= normal binPath= "`"$Sys`"" | Out-Null
$startOut = sc.exe start $Name 2>&1
$startOut | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) {
    $hint = switch ($LASTEXITCODE) {
        577  { "签名未被接受：确认已重启进了测试模式（bcdedit 里 testsigning 应为 Yes）" }
        1275 { "被安全软件/HVCI 拦" }
        default { "见上方输出" }
    }
    Write-Host "[X] 启动失败，退出码 $LASTEXITCODE : $hint" -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "[OK] probe.sys 已加载" -ForegroundColor Green
sc.exe query $Name | Select-String 'STATE'
Write-Host ""
Write-Host "下一步验证（不需要游戏）：" -ForegroundColor Cyan
Write-Host '  python tools\probe_driver\probe_client.py --name notepad.exe --seconds 30'
Write-Host '  然后另开窗口:  powershell -c "Get-Process notepad | Select-Object -First 1 | ForEach-Object { $_.Handle }"'
