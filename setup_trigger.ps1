param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("install", "uninstall")]
    [string]$Action,
    [ValidateSet("full", "lite")]
    [string]$Edition = "full",
    [string]$PywPath = "",
    [string]$LolPath = "",
    [switch]$DryRun,
    [switch]$Pause
)

$ErrorActionPreference = "Stop"

$TaskName = "LolSideIndicatorOnStart"
$AuditGuid = "{0cce922b-69ae-11d9-bed3-505054503030}"
$AppDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$StateFile = Join-Path $AppDir "audit_prev.json"
if ($Edition -eq "lite") {
    $WorkDir = Join-Path $AppDir "lite"
    $ScriptPath = Join-Path $WorkDir "lol_side_lite.pyw"
} else {
    $WorkDir = $AppDir
    $ScriptPath = Join-Path $AppDir "lol_side.pyw"
}
$LolUxPath = ""

if ($LolPath -and (Test-Path -LiteralPath $LolPath)) {
    $LolUxPath = (Get-Item -LiteralPath $LolPath).FullName
}

if (-not $LolUxPath) {
    # 1. Check currently running LeagueClientUx.exe
    try {
        $proc = Get-CimInstance Win32_Process -Filter "Name='LeagueClientUx.exe'" -ErrorAction SilentlyContinue | Select-Object -First 1
        if ($proc -and $proc.ExecutablePath -and (Test-Path -LiteralPath $proc.ExecutablePath)) {
            $LolUxPath = (Get-Item -LiteralPath $proc.ExecutablePath).FullName
        }
    } catch {}
}

if (-not $LolUxPath) {
    # 2. Check Windows Registry (Tencent CN client)
    foreach ($regPath in @(
        "HKCU:\Software\Tencent\LOL",
        "HKLM:\SOFTWARE\WOW6432Node\Tencent\LOL",
        "HKLM:\SOFTWARE\Tencent\LOL"
    )) {
        try {
            $inst = (Get-ItemProperty -Path $regPath -ErrorAction Stop).InstallPath
            if ($inst) {
                $cand = Join-Path $inst "LeagueClient\LeagueClientUx.exe"
                if (Test-Path -LiteralPath $cand) {
                    $LolUxPath = (Get-Item -LiteralPath $cand).FullName
                    break
                }
            }
        } catch {}
    }
}

if (-not $LolUxPath) {
    # 3. Fallback scan of common install paths (CN WeGame & Global Riot Client)
    foreach ($drive in @("C", "D", "E", "F", "G")) {
        foreach ($rel in @(
            "WeGameApps\英雄联盟\LeagueClient\LeagueClientUx.exe",
            "Riot Games\League of Legends\LeagueClientUx.exe"
        )) {
            $cand = "${drive}:\${rel}"
            if (Test-Path -LiteralPath $cand) {
                $LolUxPath = (Get-Item -LiteralPath $cand).FullName
                break
            }
        }
        if ($LolUxPath) { break }
    }
}

if ($Action -eq "install" -and -not $LolUxPath) {
    throw "未自动检测到 LeagueClientUx.exe，请先打开一次英雄联盟客户端后再运行，或通过 -LolPath 指定路径。"
}

function Get-AuditSuccessEnabled {
    $out = (auditpol /get /subcategory:$AuditGuid /r 2>&1) -join "`n"
    if ($LASTEXITCODE -ne 0) {
        return $false
    }
    $lines = $out -split "`r?`n" | Where-Object { $_.Trim() -ne "" }
    if ($lines.Count -lt 2) {
        return $false
    }
    return ($lines[-1] -match "Success|成功")
}

function Build-TaskXml {
    param(
        [string]$UserSid,
        [string]$PywExe,
        [string]$ScriptFile,
        [string]$WorkDir,
        [string]$ProcessPath
    )

    $escapedPath = [System.Security.SecurityElement]::Escape($ProcessPath)
    $subscriptionInner = "<QueryList><Query Id=`"0`" Path=`"Security`"><Select Path=`"Security`">*[System[Provider[@Name='Microsoft-Windows-Security-Auditing'] and EventID=4688]] and *[EventData[Data[@Name='NewProcessName'] and (Data='$escapedPath')]]</Select></Query></QueryList>"
    $subscriptionXml = [System.Security.SecurityElement]::Escape($subscriptionInner)

    $escapedPyw = [System.Security.SecurityElement]::Escape($PywExe)
    $escapedArgs = [System.Security.SecurityElement]::Escape("`"$ScriptFile`" --auto-exit")
    $escapedWorkDir = [System.Security.SecurityElement]::Escape($WorkDir)
    $escapedSid = [System.Security.SecurityElement]::Escape($UserSid)

    return @"
<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Auto-launch LoL Red/Blue Side Indicator when LeagueClientUx.exe starts</Description>
  </RegistrationInfo>
  <Triggers>
    <EventTrigger>
      <Enabled>true</Enabled>
      <Subscription>$subscriptionXml</Subscription>
    </EventTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>$escapedSid</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>HighestAvailable</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>false</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>$escapedPyw</Command>
      <Arguments>$escapedArgs</Arguments>
      <WorkingDirectory>$escapedWorkDir</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"@
}

try {
    if ($Action -eq "install") {
        if (-not $PywPath -or -not (Test-Path -LiteralPath $PywPath)) {
            $pywCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
            if ($pywCmd) {
                $PywPath = $pywCmd.Source
            } else {
                $fallbackPyw = Join-Path $env:LOCALAPPDATA "Programs\Python\Python311\pythonw.exe"
                if (Test-Path -LiteralPath $fallbackPyw) {
                    $PywPath = $fallbackPyw
                } else {
                    throw "未找到 pythonw.exe，请确认已安装 Python 3。"
                }
            }
        }

        if (-not (Test-Path -LiteralPath $ScriptPath)) {
            throw "未找到主脚本: $ScriptPath"
        }

        $userSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        $xmlText = Build-TaskXml -UserSid $userSid -PywExe $PywPath -ScriptFile $ScriptPath -WorkDir $WorkDir -ProcessPath $LolUxPath

        if ($DryRun) {
            [xml]$parsed = $xmlText
            Write-Output "DRYRUN_XML_VALID=True"
            Write-Output "DRYRUN_PYW=$PywPath"
            Write-Output "DRYRUN_TARGET=$LolUxPath"
            Write-Output "DRYRUN_SUB=$($parsed.Task.Triggers.EventTrigger.Subscription)"
            exit 0
        }

        if (-not (Test-Path -LiteralPath $StateFile)) {
            $prevEnabled = Get-AuditSuccessEnabled
            @{ previous_success_enabled = $prevEnabled } | ConvertTo-Json | Set-Content -LiteralPath $StateFile -Encoding UTF8
        }

        Write-Host "[1/2] 开启 Windows 进程创建事件审计..."
        $auditOut = auditpol /set /subcategory:$AuditGuid /success:enable 2>&1
        if ($LASTEXITCODE -ne 0) {
            throw "开启进程创建审计失败: $auditOut"
        }

        Write-Host "[2/2] 注册 Windows 原生事件计划任务 ($TaskName)..."
        $tmpXml = Join-Path $env:TEMP "LolSideIndicatorOnStart.xml"
        try {
            [System.IO.File]::WriteAllText($tmpXml, $xmlText, [System.Text.Encoding]::Unicode)
            $schOut = schtasks /Create /TN $TaskName /XML $tmpXml /F 2>&1
            if ($LASTEXITCODE -ne 0) {
                throw "注册计划任务失败: $schOut"
            }
        } finally {
            Remove-Item -LiteralPath $tmpXml -ErrorAction SilentlyContinue
        }

        Write-Host ""
        Write-Host "安装成功！" -ForegroundColor Green
        Write-Host "监听目标: $LolUxPath"
        Write-Host "现在只要从 WeGame 点启动进入英雄联盟，红蓝方小窗会自动弹出（免 UAC 弹窗），关掉客户端约 6 秒后自动退出。"
    }
    elseif ($Action -eq "uninstall") {
        if ($DryRun) {
            Write-Output "DRYRUN_UNINSTALL_OK=True"
            exit 0
        }

        Write-Host "[1/2] 删除计划任务 ($TaskName)..."
        schtasks /Delete /TN $TaskName /F 2>$null | Out-Null

        Write-Host "[2/2] 还原 Windows 进程创建事件审计设置..."
        $shouldDisable = $true
        if (Test-Path -LiteralPath $StateFile) {
            try {
                $prev = Get-Content -LiteralPath $StateFile -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($prev.previous_success_enabled -eq $true) {
                    $shouldDisable = $false
                }
            } catch {}
            Remove-Item -LiteralPath $StateFile -ErrorAction SilentlyContinue
        }

        if ($shouldDisable) {
            auditpol /set /subcategory:$AuditGuid /success:disable 2>$null | Out-Null
        }

        Write-Host ""
        Write-Host "卸载完成，已恢复原状。" -ForegroundColor Green
    }
} catch {
    Write-Host ""
    Write-Host "执行失败: $_" -ForegroundColor Red
    if ($Pause) {
        Read-Host "按回车键关闭"
    }
    exit 1
}

if ($Pause) {
    Write-Host ""
    Read-Host "按回车键关闭"
}
