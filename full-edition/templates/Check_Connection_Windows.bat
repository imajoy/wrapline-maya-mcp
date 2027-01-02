@echo off
title Wrapline MCP - connection check
echo.
echo   Checking this computer, please wait (about 20 seconds)...
echo.
set "WL_SELF=%~f0"
if not defined WLPS set "WLPS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"
if not exist "%WLPS%" set "WLPS=powershell"
"%WLPS%" -NoProfile -ExecutionPolicy Bypass -Command "$s=[IO.File]::ReadAllText($env:WL_SELF); $i=$s.IndexOf('#PS'+'START'); Invoke-Expression $s.Substring($i)"
echo.
pause
exit /b
#PSSTART
$ErrorActionPreference = 'SilentlyContinue'
$out = New-Object System.Collections.ArrayList
$fixes = New-Object System.Collections.ArrayList
function Line([string]$t, [string]$c = 'White') { Write-Host $t -ForegroundColor $c; [void]$out.Add($t) }
function Ok([string]$t) { Line ('  [OK]       ' + $t) 'Green' }
function Info([string]$t) { Line ('  [info]     ' + $t) 'Gray' }
function Bad([string]$t, [string]$fix) { Line ('  [PROBLEM]  ' + $t) 'Red'; [void]$fixes.Add($fix) }
function Head([string]$t) { Line '' ; Line $t 'Cyan' }

Line 'Wrapline MCP for Maya - connection check' 'Cyan'
Line ('Date: ' + (Get-Date -Format 'yyyy-MM-dd HH:mm'))
Line ('Windows: ' + [Environment]::OSVersion.VersionString + ', computer: ' + $env:COMPUTERNAME)
Line 'Send this file to Wrapline support. It contains no passwords and no scene or project data.' 'Gray'

# 1. the tool folder
Head '1. The Wrapline tool on this computer'
$dir = Join-Path $env:LOCALAPPDATA 'Wrapline\MayaMCP'
$server = Join-Path $dir 'server\index.js'
$nodeExe = Join-Path $dir 'node\node.exe'
$serverVer = $null
if (Test-Path $server) {
    $m = [regex]::Match([IO.File]::ReadAllText($server), 'version: "(\d+\.\d+\.\d+)" \}')
    if ($m.Success) { $serverVer = $m.Groups[1].Value }
    Ok ('Tool folder found, chat side version: ' + $(if ($serverVer) { $serverVer } else { 'unknown' }))
} else {
    Bad 'The Wrapline tool folder is missing on THIS computer.' 'Run 1_START_HERE_Windows.bat from the downloaded Wrapline folder on this computer (an install on another computer does not count).'
}
if (-not (Test-Path $nodeExe)) {
    $f = Get-Command node
    if ($f) { $nodeExe = $f.Source; Info 'Using the Node.js that is already installed.' } else { $nodeExe = $null }
}
if ($nodeExe) { Ok ('Node.js found (' + (& $nodeExe --version) + ')') } elseif (Test-Path $server) { Bad 'The small helper program (node.exe) is missing.' 'Run 1_START_HERE_Windows.bat again and choose Repair.' }

# 2. ChatGPT
Head '2. ChatGPT'
$codexDir = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' })
$cfg = Join-Path $codexDir 'config.toml'
$gptApp = $false
if (Get-AppxPackage | Where-Object { $_.Name -match 'ChatGPT|OpenAI' }) { $gptApp = $true }
foreach ($p in @('Programs\ChatGPT', 'ChatGPT', 'OpenAI', 'Programs\OpenAI')) { if (Test-Path (Join-Path $env:LOCALAPPDATA $p)) { $gptApp = $true } }
$pkgs = @(Get-AppxPackage | Where-Object { $_.Name -match 'ChatGPT|OpenAI' })
foreach ($p in $pkgs) { Info ('ChatGPT app: ' + $p.Name + ', version ' + $p.Version) }
if ($gptApp) { Ok 'ChatGPT desktop app is installed.' } else { Info 'ChatGPT desktop app not found. Ignore this section if this person only uses Claude.' }
$cfgOk = $false
if (Test-Path $cfg) {
    $t = [IO.File]::ReadAllText($cfg)
    if ($t -match 'mcp_servers\.wrapline_maya') {
        $cfgOk = $true
        Ok 'ChatGPT settings file has the Wrapline entry.'
        $cm = [regex]::Match($t, "(?ms)^\[mcp_servers\.wrapline_maya\].*?command\s*=\s*'([^']+)'")
        if ($cm.Success -and -not (Test-Path $cm.Groups[1].Value)) { Bad 'The ChatGPT entry points to a program that does not exist any more.' 'Run 1_START_HERE_Windows.bat and choose Repair.' }
    }
}
if (-not $cfgOk -and $gptApp) { Bad 'ChatGPT has no Wrapline entry on this computer. This is why it says "No MCP servers configured".' 'Run 1_START_HERE_Windows.bat on THIS computer, then quit ChatGPT completely and open it again.' }
$gp = Get-Process | Where-Object { $_.ProcessName -match 'chatgpt' } | Sort-Object StartTime | Select-Object -First 1
if ($gp) {
    Info ('ChatGPT is running now, opened at ' + $gp.StartTime.ToString('yyyy-MM-dd HH:mm') + '.')
    if ($cfgOk) { Info ('Wrapline was added to ChatGPT at ' + (Get-Item $cfg).LastWriteTime.ToString('yyyy-MM-dd HH:mm') + '.') }
    if ($cfgOk -and $gp.StartTime -lt (Get-Item $cfg).LastWriteTime) { Bad 'ChatGPT was opened BEFORE the setup ran, so it has not loaded the tool yet.' 'Quit ChatGPT completely (also from the icon near the clock) and open it again.' }
} elseif ($gptApp) { Info 'ChatGPT is not running right now.' }

# 3. Claude
Head '3. Claude'
$cands = @()
foreach ($p in @((Join-Path $env:APPDATA 'Claude'))) { if (Test-Path $p) { $cands += $p } }
$cd = Join-Path $env:LOCALAPPDATA 'Claude-Data'
if (Test-Path $cd) { foreach ($x in (Get-ChildItem $cd -Directory)) { $cands += $x.FullName } }
$pk = Join-Path $env:LOCALAPPDATA 'Packages'
if (Test-Path $pk) { foreach ($x in (Get-ChildItem $pk -Directory -Filter 'Claude_*')) { $r = Join-Path $x.FullName 'LocalCache\Roaming\Claude'; if (Test-Path $r) { $cands += $r } } }
$claudeSeen = ($cands.Count -gt 0)
$claudeOk = $false
foreach ($d in $cands) {
    if (Test-Path (Join-Path $d 'Claude Extensions\maya-bridge\manifest.json')) { $claudeOk = $true }
    $cj = Join-Path $d 'claude_desktop_config.json'
    if ((Test-Path $cj) -and ([IO.File]::ReadAllText($cj) -match 'wrapline|maya')) { $claudeOk = $true }
}
if (-not $claudeSeen) { Info 'Claude desktop app not found. Ignore this section if this person only uses ChatGPT.' }
elseif ($claudeOk) { Ok 'Claude has the Wrapline tool.' }
else { Bad 'Claude is installed but has no Wrapline tool.' 'Run 1_START_HERE_Windows.bat on this computer, then quit Claude completely and open it again.' }

# 4. Maya
Head '4. Maya and the bridge'
$docs = [Environment]::GetFolderPath('MyDocuments')
$mayaRoot = Join-Path $docs 'maya'
$plug = @()
if (Test-Path $mayaRoot) { foreach ($v in (Get-ChildItem $mayaRoot -Directory)) { $f = Join-Path $v.FullName 'plug-ins\claude_bridge.py'; if (Test-Path $f) { $plug += $f } } }
$mayaVer = $null
if ($plug.Count -gt 0) {
    foreach ($f in $plug) {
        $m = [regex]::Match([IO.File]::ReadAllText($f), 'VERSION = "(\d+\.\d+\.\d+)"')
        if ($m.Success) { $mayaVer = $m.Groups[1].Value }
        Ok ('Maya plug-in installed in "' + (Split-Path (Split-Path $f -Parent) -Parent | Split-Path -Leaf) + '", version ' + $mayaVer)
    }
} else {
    Bad 'The Wrapline plug-in is not installed in Maya on this computer.' 'Run 1_START_HERE_Windows.bat (it installs the Maya part too), or drag install_in_maya.py into the Maya window.'
}
if ($serverVer -and $mayaVer) {
    if ($serverVer -eq $mayaVer) { Ok ('Chat side and Maya side are the same version (' + $serverVer + ').') }
    else { Bad ('Chat side is ' + $serverVer + ' but Maya side is ' + $mayaVer + '. One half is old.') 'Run 1_START_HERE_Windows.bat again, then restart Maya and the chat app.' }
}
$maya = Get-Process | Where-Object { $_.ProcessName -match '^maya$' }
$listening = $false
try { if (Get-NetTCPConnection -LocalPort (7007..7016) -State Listen -ErrorAction SilentlyContinue) { $listening = $true } } catch {}
if (-not $listening) { if ((netstat -ano | Select-String ':70(0[7-9]|1[0-6])\s.*LISTENING')) { $listening = $true } }
if ($maya) { Ok 'Maya is open.' } else { Bad 'Maya is not open.' 'Open Maya.' }
if ($listening) { Ok 'The bridge is ON (it is listening).' }
elseif ($maya) { Bad 'Maya is open but the bridge is OFF.' 'In Maya choose Wrapline MCP > Start bridge (the dot turns green).' }

# Antigravity, only when it is here
$ag = Join-Path $env:USERPROFILE '.gemini\config\mcp_config.json'
$agOld = Join-Path $env:USERPROFILE '.gemini\antigravity'
if ((Test-Path $ag) -or (Test-Path $agOld) -or (Test-Path (Join-Path $env:LOCALAPPDATA 'Programs\Antigravity'))) {
    Head 'Antigravity'
    $agText = ''; foreach ($f in @($ag, (Join-Path $agOld 'mcp_config.json'))) { if (Test-Path $f) { $agText += [IO.File]::ReadAllText($f) } }
    if ($agText -match '"wrapline_maya"') { Ok 'Antigravity has the Wrapline entry.'; Info 'If it does not show: close Antigravity completely and open it again.' }
    else { Bad 'Antigravity is installed but has no Wrapline entry.' 'Run 1_START_HERE_Windows.bat on THIS computer, then close Antigravity and open it again.' }
}

# DeepSeek, only when it is here
$dsHome = $(if ($env:DSH_HOME) { $env:DSH_HOME } else { Join-Path $env:USERPROFILE '.dsh' })
if ((Test-Path $dsHome) -or (Test-Path (Join-Path $env:APPDATA '@deepseek-ai'))) {
    Head 'DeepSeek'
    $ds = Join-Path $dsHome 'cordis.patch.yml'
    if ((Test-Path $ds) -and ([IO.File]::ReadAllText($ds) -match 'wrapline-maya')) { Ok 'DeepSeek has the Wrapline entry.'; Info 'If it does not show: close DeepSeek fully (its icon near the clock > Quit) and open it again.' }
    else { Bad 'DeepSeek is installed but has no Wrapline entry.' 'Run 1_START_HERE_Windows.bat on THIS computer, then start a new chat in DeepSeek.' }
}

# OpenCode, only when it is here
$oc = Join-Path $env:USERPROFILE '.config\opencode'
if ((Test-Path $oc) -or (Test-Path (Join-Path $env:USERPROFILE '.local\share\opencode'))) {
    Head 'OpenCode'
    $ocText = ''; foreach ($f in 'opencode.json', 'opencode.jsonc') { $f = Join-Path $oc $f; if (Test-Path $f) { $ocText += [IO.File]::ReadAllText($f) } }
    if ($ocText -match '"wrapline_maya"') { Ok 'OpenCode has the Wrapline entry.'; Info 'If it does not show: close OpenCode fully and open it again.' }
    else { Bad 'OpenCode is installed but has no Wrapline entry.' 'Run 1_START_HERE_Windows.bat on THIS computer, then start a new chat in OpenCode.' }
}

# 5. end-to-end test, the same way ChatGPT starts the tool
Head '5. Test the whole chain (acts like ChatGPT)'
if ((Test-Path $server) -and $nodeExe) {
    $init = '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05","capabilities":{},"clientInfo":{"name":"codex-mcp-client","version":"1"}}}'
    $call = '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"maya_status","arguments":{}}}'
    $job = Start-Job -ScriptBlock { param($n, $s, $i, $c) Remove-Item Env:WRAPLINE_CLIENT -ErrorAction SilentlyContinue; ($i + "`n" + $c + "`n") | & $n $s 2>&1 } -ArgumentList $nodeExe, $server, $init, $call
    Wait-Job $job -Timeout 20 | Out-Null
    $res = (Receive-Job $job | Out-String)
    Stop-Job $job; Remove-Job $job -Force
    if ($res -match 'bridge_version') { Ok 'The tool answered from Maya. ChatGPT and Claude CAN reach Maya from this computer.' }
    elseif ($res -match 'ECONNREFUSED') { Bad 'The tool works but Maya does not answer.' 'Open Maya and click Wrapline MCP > Start bridge.' }
    elseif ($res -match 'only in the Claude desktop app') { Bad 'The tool refuses ChatGPT here (old version).' 'Download the newest Wrapline release and run 1_START_HERE_Windows.bat again.' }
    elseif ($res.Trim().Length -eq 0) { Bad 'The tool gave no answer within 20 seconds.' 'Run 1_START_HERE_Windows.bat and choose Repair.' }
    else { Bad 'The tool gave an unexpected answer.' 'Send this result file to Wrapline support.'; Info ($res.Substring(0, [Math]::Min(300, $res.Length))) }
} else { Info 'Skipped, because the tool folder or node.exe is missing (see above).' }

# verdict
Head 'RESULT'
if ($fixes.Count -eq 0) {
    Line '  Everything on this computer is correct.' 'Green'
    Line '  If ChatGPT still says "not connected", the reason is in the ChatGPT app, not in Wrapline or Maya:' 'Yellow'
    Line '  1. Use the ChatGPT DESKTOP app on this computer (the website and cloud tasks cannot reach Maya).' 'Yellow'
    Line '  2. In ChatGPT open Settings > Plugins and look for wrapline_maya. If it is missing or off, that account or workspace may not allow local tools.' 'Yellow'
    Line '  3. Start a new chat and say: check Maya. If it still fails, send this file and a picture of that Settings page.' 'Yellow'
} else {
    Line '  Do these, in this order:' 'Yellow'
    $n = 1
    foreach ($x in ($fixes | Select-Object -Unique)) { Line ('  ' + $n + '. ' + $x) 'Yellow'; $n++ }
}
$file = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Wrapline_Check_Result.txt'
try { $out | Out-File -FilePath $file -Encoding utf8 -ErrorAction Stop } catch { $file = Join-Path $env:TEMP 'Wrapline_Check_Result.txt'; $out | Out-File -FilePath $file -Encoding utf8 }
Write-Host ''
Write-Host '  REPORT SAVED. Send this one file to Wrapline support:' -ForegroundColor Green
Write-Host ('  ' + $file) -ForegroundColor Green
Write-Host '  (its folder opens now, with the file selected)' -ForegroundColor Gray
Start-Process explorer.exe ('/select,"' + $file + '"')
