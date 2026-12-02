# 驱动加载器（SCM 正规路线）
#
# 用法：
#   .\driver_loader.ps1 -Path C:\path\xxx.sys            # 安装并启动
#   .\driver_loader.ps1 -Path C:\path\xxx.sys -Name mydrv
#   .\driver_loader.ps1 -Name mydrv -Unload              # 停止并删除
#   .\driver_loader.ps1 -Name mydrv -Status
#
# 前提：管理员权限；驱动要么有有效签名，要么系统允许（测试签名 / 关闭 DSE）。
# 常见错误码：
#   577  ERROR_INVALID_IMAGE_HASH      驱动签名无效 / DSE 拦截
#   1275 ERROR_DRIVER_BLOCKED          被策略或杀软拦
#   1058 ERROR_SERVICE_DISABLED        服务被禁用
#   5    ERROR_ACCESS_DENIED           不是管理员
#   183  ERROR_ALREADY_EXISTS          服务名已存在

param(
    [string]$Path,
    [string]$Name = "ssjjhelper",
    [switch]$Unload,
    [switch]$Status,
    [string]$Type = "kernel"
)

$ErrorActionPreference = "Stop"

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "需要管理员权限运行"
    }
}

function Show-Status([string]$n) {
    $svc = Get-Service -Name $n -ErrorAction SilentlyContinue
    if (-not $svc) { Write-Host "服务不存在: $n"; return }
    $wmi = Get-CimInstance Win32_SystemDriver -Filter "Name='$n'" -ErrorAction SilentlyContinue
    Write-Host ("服务: {0}  状态: {1}  启动类型: {2}" -f $n, $svc.Status, $svc.StartType)
    if ($wmi) { Write-Host ("路径: {0}" -f $wmi.PathName) }
    $mod = Get-CimInstance Win32_LoadedModule -ErrorAction SilentlyContinue |
           Where-Object { $_.Name -like "*$n*" }
    if ($mod) { Write-Host ("已加载模块: {0} @ 0x{1:X}" -f $mod.Name, $mod.BaseAddress) }
}

Assert-Admin

if ($Status) { Show-Status $Name; exit 0 }

if ($Unload) {
    Write-Host "停止并删除服务 $Name ..."
    sc.exe stop $Name | Out-Null
    Start-Sleep -Milliseconds 500
    sc.exe delete $Name | Out-Null
    Write-Host "完成。"
    exit 0
}

if (-not $Path) { throw "需要 -Path 指向 .sys 文件" }
if (-not (Test-Path $Path)) { throw "文件不存在: $Path" }
$Path = (Resolve-Path $Path).Path
if ([IO.Path]::GetExtension($Path) -ne ".sys") { Write-Warning "扩展名不是 .sys，继续尝试" }

# 先清掉同名残留，避免 183
sc.exe stop $Name 2>$null | Out-Null
sc.exe delete $Name 2>$null | Out-Null
Start-Sleep -Milliseconds 300

Write-Host "创建服务 $Name -> $Path"
$create = sc.exe create $Name type= $Type start= demand error= normal binPath= "`"$Path`""
$create | ForEach-Object { Write-Host $_ }
if ($LASTEXITCODE -ne 0) {
    switch ($LASTEXITCODE) {
        5    { throw "错误 5：拒绝访问，需要管理员" }
        default { throw "sc create 失败，退出码 $LASTEXITCODE" }
    }
}

Write-Host "启动服务 ..."
$start = sc.exe start $Name
$start | ForEach-Object { Write-Host $_ }
$code = $LASTEXITCODE

if ($code -ne 0) {
    $hint = switch ($code) {
        577  { "签名无效 / DSE 拦截（需要有效签名，或测试签名模式，或走手动映射）" }
        1275 { "被策略或安全软件拦截（HVCI / 杀软）" }
        1058 { "服务被禁用（试 sc config $Name start= demand）" }
        2    { "找不到文件或路径不可访问" }
        default { "见上方 sc 输出" }
    }
    Write-Host "[X] 启动失败，退出码 $code ：$hint" -ForegroundColor Red
    Write-Host "    清理：.\driver_loader.ps1 -Name $Name -Unload"
    exit $code
}

Write-Host "[OK] 已加载" -ForegroundColor Green
Show-Status $Name
