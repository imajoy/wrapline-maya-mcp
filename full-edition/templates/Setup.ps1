# Wrapline MCP for Maya - one-click setup (Windows)
param([switch]$Remove, [switch]$Ask, [switch]$Repair, [switch]$Update, [switch]$KeepDownload, [switch]$LeaveAppsOpen, [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Wrapline\MayaMCP'),
      [string]$DocsDir = [Environment]::GetFolderPath('MyDocuments'), [string]$CodexDir = $(if ($env:CODEX_HOME) { $env:CODEX_HOME } else { Join-Path $env:USERPROFILE '.codex' }))
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$NodeVersion = 'v22.24.0'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$notes = New-Object System.Collections.ArrayList
$todo = New-Object System.Collections.ArrayList
function Say([string]$t, [string]$c = 'White') { Write-Host $t -ForegroundColor $c }
function Spin([scriptblock]$work, [object[]]$workArgs, [string]$label) {
    # runs the work in the background and shows a moving indicator, so it is clear the setup has not stopped
    $job = Start-Job -ScriptBlock $work -ArgumentList $workArgs
    $frames = @('|', '/', '-', '\'); $i = 0; $t0 = Get-Date
    while ($job.State -eq 'Running') {
        $sec = [int]((Get-Date) - $t0).TotalSeconds
        Write-Host ("`r      {0}  {1}  ({2}s)    " -f $frames[$i % 4], $label, $sec) -NoNewline -ForegroundColor Cyan
        $i++; Start-Sleep -Milliseconds 120
    }
    Write-Host ("`r" + (' ' * 70) + "`r") -NoNewline
    $err = $null
    try { Receive-Job $job -ErrorAction Stop | Out-Null } catch { $err = $_ }
    Remove-Job $job -Force
    if ($err) { throw $err }
}
function Pulse([string]$label, [int]$ms = 900) {
    $frames = @('|', '/', '-', '\'); $end = (Get-Date).AddMilliseconds($ms); $i = 0
    while ((Get-Date) -lt $end) { Write-Host ("`r      {0}  {1}    " -f $frames[$i % 4], $label) -NoNewline -ForegroundColor Cyan; $i++; Start-Sleep -Milliseconds 100 }
    Write-Host ("`r" + (' ' * 70) + "`r") -NoNewline
}
function Write-Utf8([string]$path, [string]$text) { [System.IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false))) }
$script:stageNo = 0
$script:stageTotal = 5
function Bar([int]$done, [int]$total) {
    $w = 30; $f = [int][math]::Round($w * $done / [math]::Max($total, 1))
    return ('[' + ('#' * $f) + ('-' * ($w - $f)) + ']  ' + [int](100 * $done / [math]::Max($total, 1)) + '%')
}
function Stage([string]$title) {
    $script:stageNo++
    Say ''
    Say ("[{0}/{1}] {2}" -f $script:stageNo, $script:stageTotal, $title)
    Say ('      ' + (Bar ($script:stageNo - 1) $script:stageTotal)) 'DarkCyan'
}
function Set-Title([string]$t) { try { $Host.UI.RawUI.WindowTitle = $t } catch {} }
function Get-ToolVersion([string]$py) {
    try {
        $m = [regex]::Match([System.IO.File]::ReadAllText($py), 'VERSION\s*=\s*"([0-9][^"]*)"')
        if ($m.Success) { return $m.Groups[1].Value }
    } catch {}
    return ''
}
$MarkA = '# >>> Wrapline MCP for Maya (do not edit) >>>'
$MarkB = '# <<< Wrapline MCP for Maya <<<'

function Maya-Folders {
    $root = Join-Path $DocsDir 'maya'
    if (-not (Test-Path $root)) { return @() }
    @(Get-ChildItem $root -Directory | Where-Object { $_.Name -match '^\d{4}$' -and [int]$_.Name -ge 2022 })
}
function Claude-ConfigDirs([switch]$All) {
    # Finds the folder the Claude app really reads and writes. Every place Claude can keep its data is a candidate;
    # the real one is the one that holds Claude's own files (a profile such as Local State, Network or Cookies).
    $cand = @()
    $a = Join-Path $env:APPDATA 'Claude'
    if (Test-Path $a) { $cand += $a }
    $cd = Join-Path $env:LOCALAPPDATA 'Claude-Data'   # newer Microsoft Store builds
    if (Test-Path $cd) {
        foreach ($p in (Get-ChildItem $cd -Directory -ErrorAction SilentlyContinue)) {
            if ($p.Name -match '^claude' -or (Test-Path (Join-Path $p.FullName 'claude_desktop_config.json')) -or (Test-Path (Join-Path $p.FullName 'Claude Extensions'))) { $cand += $p.FullName }
        }
    }
    $pk = Join-Path $env:LOCALAPPDATA 'Packages'
    if (Test-Path $pk) {
        foreach ($p in (Get-ChildItem $pk -Directory -Filter 'Claude_*' -ErrorAction SilentlyContinue)) {
            $r = Join-Path $p.FullName 'LocalCache\Roaming\Claude'
            if (Test-Path $r) { $cand += $r }
        }
    }
    $cand = @($cand | Select-Object -Unique)
    if ($All) { return $cand }
    $real = @($cand | Where-Object { (Test-Path (Join-Path $_ 'Local State')) -or (Test-Path (Join-Path $_ 'Network')) -or (Test-Path (Join-Path $_ 'Cookies')) -or (Test-Path (Join-Path $_ 'Preferences')) })
    if ($real.Count -gt 0) { return $real }
    return $cand
}
function Get-OpenApps {
    # The desktop apps that hold the old version in memory. Told apart from other programs of the same name by their folder.
    $found = @()
    foreach ($p in (Get-Process -ErrorAction SilentlyContinue)) {
        $n = $p.ProcessName; $app = ''
        if ($n -notmatch '^(maya|claude|chatgpt|codex|cascadeur)$') { continue }
        $path = ''; try { $path = [string]$p.Path } catch {}
        if ($n -eq 'maya') { if (-not ($path -match '\\Maya(\d{4})' -and [int]$Matches[1] -lt 2022)) { $app = 'Maya' } }   # older ones never get the tool, so they stay open
        elseif ($n -eq 'cascadeur') { $app = 'Cascadeur' }
        elseif ($n -eq 'claude') {
            if ($path -match '\\AnthropicClaude\\|\\WindowsApps\\Claude_|\\Programs\\Claude\\|\\AppData\\Local\\Claude\\' -or (-not $path -and $p.MainWindowTitle -match 'Claude')) { $app = 'Claude' }
        }
        elseif ($path -match '\\WindowsApps\\OpenAI|\\Programs\\(ChatGPT|OpenAI)|\\AppData\\Local\\(ChatGPT|OpenAI)\\' -or (-not $path -and $p.MainWindowTitle -match 'ChatGPT|Codex')) { $app = 'ChatGPT' }
        if ($app) { $found += [pscustomobject]@{ App = $app; Id = $p.Id; Path = $path } }
    }
    return $found
}
function Open-Names { return @(Get-OpenApps | ForEach-Object { $_.App } | Select-Object -Unique) }
function Join-Names([string[]]$names) {
    if ($names.Count -lt 2) { return [string]($names -join '') }
    return (($names[0..($names.Count - 2)] -join ', ') + ' and ' + $names[-1])
}
function Wait-Closed([string]$app, [int]$seconds, [string]$label) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        if ((Open-Names) -notcontains $app) { return $true }
        Pulse $label 600
    }
    return ((Open-Names) -notcontains $app)
}
$script:wasOpen = @()
$script:stillOpen = @()
$script:exe = @{}
$script:heldMayas = [ordered]@{}   # every open Maya: its program and the scene it holds
function Title-Scene([string]$title) {
    # Maya writes the open scene in its title bar:  shot.ma* - Autodesk MAYA 2023: D:\work\shot.ma   ---   selected object
    if ($title -match 'Autodesk.*?:\s+((?:[A-Za-z]:|\\\\|//)[^*]*?\.m[ab])(?:\*|\[\*\])?(\s+---.*)?$') { return $Matches[1] }
    return ''
}
function Note-Mayas {
    foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq 'Maya' })) {
        $title = ''; try { $title = [string](Get-Process -Id $x.Id -ErrorAction Stop).MainWindowTitle } catch {}
        $key = [string]$x.Id
        if (-not $script:heldMayas.Contains($key)) { $script:heldMayas[$key] = @{ Path = $x.Path; Scene = '' } }
        if ($title -match 'Autodesk') { $script:heldMayas[$key].Scene = Title-Scene $title }   # read again while it closes: Save As gives a new name
    }
}
function Reopen-Mayas {
    # Each Maya that was closed comes back with the scene it had, one after the other so the computer is not flooded.
    $back = 0
    # settings of this computer that were taken out when the setup was started from inside Maya
    foreach ($where in @('Machine', 'User')) {
        try {
            $set = [Environment]::GetEnvironmentVariables($where)
            foreach ($n in $set.Keys) { if ($n -ne 'Path' -and -not (Test-Path "env:$n")) { [Environment]::SetEnvironmentVariable($n, [string]$set[$n], 'Process') } }
        } catch {}
    }
    foreach ($key in @($script:heldMayas.Keys)) {
        if (@(Get-OpenApps | Where-Object { $_.App -eq 'Maya' -and [string]$_.Id -eq $key }).Count) { continue }   # this one never closed
        $m = $script:heldMayas[$key]
        if (-not $m.Path -or -not (Test-Path -LiteralPath $m.Path)) { continue }
        try {
            $go = @{ FilePath = $m.Path; WorkingDirectory = $env:USERPROFILE; PassThru = $true }
            if ($m.Scene -and (Test-Path -LiteralPath $m.Scene)) { $go.ArgumentList = '-file "' + $m.Scene + '"' }
            $p = Start-Process @go
            $back++
            for ($i = 0; $i -lt 120; $i++) {   # up to about 90 seconds, then the next one
                Pulse "Opening Maya $back of $($script:heldMayas.Count)" 700
                try { $p.Refresh(); if ($p.HasExited -or $p.MainWindowTitle -match 'Autodesk.*:') { break } } catch { break }
            }
        } catch {}
    }
    return $back
}
$script:heldCascs = [ordered]@{}   # every open Cascadeur: its program and the scene in front
function Note-Cascs {
    foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq 'Cascadeur' })) { if (-not $script:heldCascs.Contains([string]$x.Id)) { $script:heldCascs[[string]$x.Id] = @{ Path = $x.Path; Scene = '' } } }
    if ($script:heldCascs.Count -eq 0) { return }
    foreach ($port in 8765..8774) {   # its own script server says which scene is open; without it only the program comes back
        try {
            $line = New-Object Net.Sockets.TcpClient; $go = $line.BeginConnect('127.0.0.1', $port, $null, $null)
            $there = $go.AsyncWaitHandle.WaitOne(300) -and $line.Connected; $line.Close(); if (-not $there) { continue }
            $h = Invoke-RestMethod -UseBasicParsing -TimeoutSec 4 "http://127.0.0.1:$port/health"
            $front = @($h.scenes | Where-Object { $_.current -and $_.path })
            if ($front.Count -and $script:heldCascs.Contains([string]$h.pid)) { $script:heldCascs[[string]$h.pid].Scene = [string]$front[0].path }
        } catch {}
    }
}
function Reopen-Cascs {
    $back = 0
    $opens = ''; try { $opens = [string](Get-ItemProperty -LiteralPath ('Registry::HKEY_CLASSES_ROOT\' + (Get-ItemProperty -LiteralPath 'Registry::HKEY_CLASSES_ROOT\.casc' -ErrorAction Stop).'(default)' + '\shell\open\command') -ErrorAction Stop).'(default)' } catch {}
    foreach ($key in @($script:heldCascs.Keys)) {
        if (@(Get-OpenApps | Where-Object { $_.App -eq 'Cascadeur' -and [string]$_.Id -eq $key }).Count) { continue }   # this one never closed
        $c = $script:heldCascs[$key]
        try {
            if ($c.Scene -and (Test-Path -LiteralPath $c.Scene) -and $opens -match 'cascadeur') { Start-Process -FilePath $c.Scene }   # Windows knows how Cascadeur opens its own files
            elseif ($c.Path -and (Test-Path -LiteralPath $c.Path)) { Start-Process -FilePath $c.Path -WorkingDirectory (Split-Path $c.Path) }
            else { continue }
            $back++; for ($i = 0; $i -lt 6; $i++) { Pulse "Opening Cascadeur $back of $($script:heldCascs.Count)" 700 }
        } catch {}
    }
    return $back
}
function Copy-Proved([string]$from, [string]$to) {
    # copies and then compares: a half written file never stays unnoticed
    for ($i = 0; $i -lt 4; $i++) {
        try {
            Copy-Item -LiteralPath $from -Destination $to -Force -ErrorAction Stop
            if ((Get-FileHash -LiteralPath $from -Algorithm SHA256).Hash -eq (Get-FileHash -LiteralPath $to -Algorithm SHA256).Hash) { return }
        } catch { $why = $_.Exception.Message }
        Start-Sleep -Milliseconds 700
    }
    throw "This file could not be written completely: $to. $why Run this setup again."
}
function Close-Apps {
    # Really closes Maya, Claude and ChatGPT, and says so only after looking again. Maya is only asked, never forced: it may hold unsaved work.
    $open = @(Open-Names)
    $script:wasOpen = $open
    Note-Mayas
    Note-Cascs
    # remember which file to open again: the app itself, never one of its helpers; Microsoft Store apps are opened by their Start menu entry
    $running = @(Get-OpenApps)
    foreach ($app in @('Claude', 'ChatGPT')) {
        $paths = @($running | Where-Object { $_.App -eq $app -and $_.Path } | ForEach-Object { $_.Path })
        if ($paths -match '\\WindowsApps\\') { continue }
        $main = @($paths | Where-Object { (Split-Path $_ -Leaf) -eq "$app.exe" -and $_ -notmatch '\\(bin|resources)\\' })
        if ($main.Count) { $script:exe[$app] = $main[0] }
    }
    if ($open.Count -eq 0) { Say '  Maya, Cascadeur, Claude and ChatGPT are not running. Good.' 'Green'; return }
    Say ''
    Say "  Open right now: $(Join-Names $open)" 'Yellow'
    Say '  They keep the old version until they are closed.' 'DarkGray'
    if ($LeaveAppsOpen) { $script:stillOpen = $open; return }
    Say '  Closing them now. No key is needed.' 'Cyan'
    foreach ($app in @('Claude', 'ChatGPT')) {
        if ($open -notcontains $app) { continue }
        foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq $app })) { try { [void](Get-Process -Id $x.Id -ErrorAction Stop).CloseMainWindow() } catch {} }
        if (-not (Wait-Closed $app 3 "Closing $app")) {
            # the window is gone, but the app lives on beside the clock: end it there too (it has no work to save)
            for ($try = 0; $try -lt 4 -and (Open-Names) -contains $app; $try++) {
                foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq $app })) { try { Stop-Process -Id $x.Id -Force -ErrorAction Stop } catch {} }
                [void](Wait-Closed $app 3 "Closing $app")
            }
        }
    }
    # Maya gets the same message as a click on its own X. With unsaved work it asks to save, and the setup waits for that answer.
    $asked = $false; $end = (Get-Date).AddSeconds($script:mayaWait)
    while ((Open-Names) -contains 'Maya' -and (Get-Date) -lt $end) {
        Note-Mayas
        foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq 'Maya' })) {
            try {
                $m = Get-Process -Id $x.Id -ErrorAction Stop
                # asked again later only if no question of Maya is on the screen: closing that question would cancel it
                if (-not $asked -or $m.MainWindowTitle -match 'Autodesk') { [void]$m.CloseMainWindow() }
            } catch {}
        }
        if (-not $asked) { Say '  Maya is closing. If it asks to save your scene, click Save there. The setup then goes on by itself.' 'Cyan'; $asked = $true }
        $left = [int][math]::Ceiling(($end - (Get-Date)).TotalSeconds)
        $turn = (Get-Date).AddSeconds([math]::Max(1, [math]::Min(60, $left)))
        while ((Get-Date) -lt $turn -and -not (Wait-Closed 'Maya' 1 'Waiting for Maya')) { Note-Mayas }
    }
    # Cascadeur too is only asked, once: with unsaved work it asks to save, and the setup waits for that answer
    if ((Open-Names) -contains 'Cascadeur') {
        Say '  Cascadeur is closing. If it asks to save your scene, answer there. The setup then goes on by itself.' 'Cyan'
        foreach ($x in (Get-OpenApps | Where-Object { $_.App -eq 'Cascadeur' })) { try { [void](Get-Process -Id $x.Id -ErrorAction Stop).CloseMainWindow() } catch {} }
        [void](Wait-Closed 'Cascadeur' $script:mayaWait 'Waiting for Cascadeur')
    }
    # helper programs of this tool that lost their app
    Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force -ErrorAction SilentlyContinue
    $script:stillOpen = @(Open-Names)
    $closed = @($open | Where-Object { $script:stillOpen -notcontains $_ })
    if ($closed.Count) { Say "  Closed: $(Join-Names $closed)" 'Green' }
    if ($script:stillOpen.Count) { Say "  Still open: $(Join-Names $script:stillOpen). Close it yourself and open it again when the setup is finished." 'Yellow' }
}
$script:mayaWait = $(if ($env:WRAPLINE_MAYA_WAIT) { [int]$env:WRAPLINE_MAYA_WAIT } else { 300 })
function Reopen-Apps {
    # Claude and ChatGPT come back by themselves if the setup closed them. Returns the ones that started.
    $back = @()
    foreach ($app in @('Claude', 'ChatGPT')) {
        if ($script:wasOpen -notcontains $app -or $script:stillOpen -contains $app) { continue }
        try {
            $id = ''
            try { $id = [string](Get-StartApps | Where-Object { $_.Name -eq $app -or ($app -eq 'ChatGPT' -and $_.AppID -match '^OpenAI\.Codex_') } | Select-Object -First 1).AppID } catch {}
            if ($script:exe[$app] -and (Test-Path $script:exe[$app])) { Start-Apart $script:exe[$app] }
            elseif ($id) { Start-Process "shell:AppsFolder\$id" }
            else { continue }
            for ($i = 0; $i -lt 12 -and (Open-Names) -notcontains $app; $i++) { Pulse "Opening $app" 700 }
            if ((Open-Names) -contains $app) { $back += $app }
        } catch {}
    }
    return $back
}
function Claude-Installed {
    if (Claude-ConfigDirs) { return $true }
    foreach ($p in @((Join-Path $env:LOCALAPPDATA 'AnthropicClaude'), (Join-Path $env:LOCALAPPDATA 'Programs\Claude'), (Join-Path $env:LOCALAPPDATA 'Claude'))) { if (Test-Path $p) { return $true } }
    return $false
}
function ChatGPT-Installed {
    foreach ($p in @((Join-Path $env:LOCALAPPDATA 'Programs\ChatGPT'), (Join-Path $env:LOCALAPPDATA 'ChatGPT'), (Join-Path $env:LOCALAPPDATA 'OpenAI'), (Join-Path $env:LOCALAPPDATA 'Programs\OpenAI'))) { if (Test-Path $p) { return $true } }
    try { if (Get-AppxPackage -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'ChatGPT|OpenAI\.Codex|OpenAI\.ChatGPT' }) { return $true } } catch {}
    return $false
}
function Set-ClaudeConfig([string]$dir, [string]$node, [string]$server, [bool]$add) {
    $file = Join-Path $dir 'claude_desktop_config.json'
    $obj = $null
    if (Test-Path $file) {
        $raw = [System.IO.File]::ReadAllText($file)
        if ($raw.Trim()) {
            try { $obj = $raw | ConvertFrom-Json } catch { throw "Claude's settings file could not be read, so it was left alone: $file" }
            Copy-Item $file ($file + '.wrapline-backup') -Force
        }
    }
    if (-not $obj) { $obj = [pscustomobject]@{} }
    if (-not $obj.PSObject.Properties['mcpServers']) { $obj | Add-Member -NotePropertyName mcpServers -NotePropertyValue ([pscustomobject]@{}) }
    foreach ($n in @($obj.mcpServers.PSObject.Properties | Where-Object { $_.Name -eq 'wrapline_maya' -or (@($_.Value.args) -join '|') -match 'Wrapline[\\/]+MayaMCP[\\/]' } | ForEach-Object { $_.Name })) { $obj.mcpServers.PSObject.Properties.Remove($n) }
    if ($add) {
        $entry = [pscustomobject]@{ command = $node; args = @($server); env = [pscustomobject]@{ WRAPLINE_CLIENT = 'claude' } }
        $obj.mcpServers | Add-Member -NotePropertyName wrapline_maya -NotePropertyValue $entry
    }
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Write-Utf8 $file (($obj | ConvertTo-Json -Depth 20) + "`r`n")
}
function Set-ClaudeExtension([string]$dir, [string]$mcpb, [string]$node, [bool]$add) {
    # Installs the Wrapline extension the way Claude's own "Install Extension" does: unpack, register, enable.
    $id = 'maya-bridge'
    $extDir = Join-Path $dir "Claude Extensions\$id"
    if (Test-Path $extDir) { Remove-Item $extDir -Recurse -Force }
    $tmp = $null
    if ($add) {
        $tmp = Join-Path $env:TEMP ('wl_' + [guid]::NewGuid().ToString('N'))
        New-Item -ItemType Directory -Force -Path $tmp | Out-Null
        Copy-Item $mcpb (Join-Path $tmp 'x.zip') -Force
        Expand-Archive -Path (Join-Path $tmp 'x.zip') -DestinationPath (Join-Path $tmp 'ex') -Force
        New-Item -ItemType Directory -Force -Path (Split-Path $extDir) | Out-Null
        Copy-Item (Join-Path $tmp 'ex') $extDir -Recurse -Force
    }
    $js = Join-Path $env:TEMP ('wl_reg_' + [guid]::NewGuid().ToString('N') + '.js')
    $code = @'
const fs=require("fs"),path=require("path"),crypto=require("crypto");
const dir=process.env.WL_DIR,id="maya-bridge",mode=process.env.WL_MODE;
const reg=path.join(dir,"extensions-installations.json");
let o={};
if(fs.existsSync(reg)){const raw=fs.readFileSync(reg,"utf8");if(raw.trim()){try{o=JSON.parse(raw)}catch(e){process.exit(3)}fs.copyFileSync(reg,reg+".wrapline-backup")}}
if(!o.extensions||typeof o.extensions!=="object")o.extensions={};
// every copy of this tool, whatever name Claude gave it (installed by hand it gets another one); never one of another maker
const ours=m=>{if(!m||typeof m!=="object")return false;const by=String((m.author&&m.author.name)||m.author||""),t=m.name+" "+(m.display_name||"");return /wrapline|ajoy/i.test(by)&&(m.name==="maya-bridge"||(/maya/i.test(t)&&/mcp|bridge/i.test(t)))};
const all=path.join(dir,"Claude Extensions"),old=new Set([id]);
for(const n of fs.existsSync(all)?fs.readdirSync(all):[]){try{if(ours(JSON.parse(fs.readFileSync(path.join(all,n,"manifest.json"),"utf8"))))old.add(n)}catch(e){}}
for(const n of Object.keys(o.extensions))if(ours(o.extensions[n]&&o.extensions[n].manifest))old.add(n);
for(const n of old){delete o.extensions[n];if(n===id||path.basename(n)!==n||n==="."||n==="..")continue;
  try{fs.rmSync(path.join(all,n),{recursive:true,force:true,maxRetries:4,retryDelay:300})}catch(e){}
  try{fs.unlinkSync(path.join(dir,"Claude Extensions Settings",n+".json"))}catch(e){}
  console.log("      Removed an older copy from Claude.")}
const sf=path.join(dir,"Claude Extensions Settings",id+".json");
if(mode==="add"){
  const manifest=JSON.parse(fs.readFileSync(path.join(dir,"Claude Extensions",id,"manifest.json"),"utf8"));
  const hash=crypto.createHash("sha256").update(fs.readFileSync(process.env.WL_PKG)).digest("hex");
  o.extensions[id]={id:id,version:manifest.version,hash:hash,installedAt:new Date().toISOString(),manifest:manifest,signatureInfo:{status:"unsigned"},source:"local"};
  fs.mkdirSync(path.dirname(sf),{recursive:true});
  fs.writeFileSync(sf,JSON.stringify({isEnabled:true,userConfig:{}},null,2)+"\n");
}else{try{fs.unlinkSync(sf)}catch(e){}}
fs.writeFileSync(reg,JSON.stringify(o,null,2)+"\n");
'@
    [System.IO.File]::WriteAllText($js, $code)
    $env:WL_DIR = $dir; $env:WL_MODE = $(if ($add) { 'add' } else { 'remove' }); $env:WL_PKG = $mcpb
    try {
        & $node $js
        if ($LASTEXITCODE -ne 0) { throw "Claude's extension list could not be updated (code $LASTEXITCODE)." }
    } finally {
        Remove-Item $js -Force -ErrorAction SilentlyContinue
        if ($tmp -and (Test-Path $tmp)) { Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue }
    }
}
function Set-CodexConfig([string]$node, [string]$server, [bool]$add) {
    $cfg = Join-Path $CodexDir 'config.toml'
    $text = ''
    if (Test-Path $cfg) { $text = [System.IO.File]::ReadAllText($cfg) }
    # removing: also the parts ChatGPT added itself, or it stumbles over a tool without a program. Updating: those stay, except an own env part
    $parts = $(if ($add) { '(\.env)?' } else { '(\.[^\]\r\n]+)?' })
    $text = [regex]::Replace($text, '(?ms)^\[mcp_servers\.wrapline_maya' + $parts + '\].*?(?=^\[|\z)', '')
    $q = { param($t) '"' + ([string]$t).Replace('\', '\\') + '"' }   # also right for a user name with an apostrophe
    if ($add) {
        $block = "[mcp_servers.wrapline_maya]`r`ncommand = $(& $q $node)`r`nargs = [$(& $q $server)]`r`nenv = { WRAPLINE_CLIENT = `"chatgpt`" }`r`nstartup_timeout_sec = 30`r`ntool_timeout_sec = 120`r`n"
        $text = $text.Trim() + "`r`n`r`n" + $block
    }
    New-Item -ItemType Directory -Force -Path $CodexDir | Out-Null
    Write-Utf8 $cfg ($text.Trim() + "`r`n")
}
function Set-MayaAutoload([System.IO.DirectoryInfo]$ver, [bool]$add) {
    $scripts = Join-Path $ver.FullName 'scripts'
    $file = Join-Path $scripts 'userSetup.py'
    $text = ''
    if (Test-Path $file) { $text = [System.IO.File]::ReadAllText($file) }
    $text = [regex]::Replace($text, '(?s)' + [regex]::Escape($MarkA) + '.*?' + [regex]::Escape($MarkB) + '\r?\n?', '')
    if ($add) {
        $snippet = $MarkA + "`r`nimport maya.cmds as _c, maya.utils as _u`r`n_u.executeDeferred(lambda: _c.loadPlugin('claude_bridge.py', quiet=True))`r`n" + $MarkB + "`r`n"
        $text = $text.TrimEnd() + "`r`n" + $snippet
    }
    New-Item -ItemType Directory -Force -Path $scripts | Out-Null
    Write-Utf8 $file $text
}

function Set-Cascadeur([string]$what) {
    # 0 = done, 3 = Cascadeur is not here or was never opened, 4 or 5 = its settings were left alone
    $js = Join-Path $here 'cascadeur_setup.js'
    if (-not (Test-Path $js) -or -not (Test-Path $node)) { return 3 }
    & $node $js $what | ForEach-Object { Say $_ 'DarkGray' }
    return $LASTEXITCODE
}
function Set-Antigravity([string]$what) {
    # 0 = done, 3 = Antigravity is not on this computer, 4 or 5 = its list was left alone
    $js = Join-Path $here 'antigravity_setup.js'
    if (-not (Test-Path $js) -or -not (Test-Path $node)) { return 3 }
    & $node $js $what $node $server | ForEach-Object { Say $_ 'DarkGray' }
    return $LASTEXITCODE
}
function Set-DeepSeek([string]$what) {
    # DeepSeek Harness, DeepSeek's own desktop app. Same answers as above. It sees the change by itself, so it is never closed.
    $js = Join-Path $here 'deepseek_setup.js'
    if (-not (Test-Path $js) -or -not (Test-Path $node)) { return 3 }
    & $node $js $what $node $server | ForEach-Object { Say $_ 'DarkGray' }
    return $LASTEXITCODE
}
function Set-OpenCode([string]$what) {
    # OpenCode, desktop app and terminal. Same answers as above. It sees the change by itself, so it is never closed.
    $js = Join-Path $here 'opencode_setup.js'
    if (-not (Test-Path $js) -or -not (Test-Path $node)) { return 3 }
    & $node $js $what $node $server | ForEach-Object { Say $_ 'DarkGray' }
    return $LASTEXITCODE
}
function Set-UninstallPlaces([bool]$add, [string]$bat) {
    # Where everybody looks: Windows Settings > Apps, and a folder in the Start menu. Only for this Windows user, so no administrator is needed.
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\WraplineMCPforMaya'
    $menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Wrapline MCP for Maya'
    if (-not $add) {
        if (Test-Path $key) { Remove-Item $key -Recurse -Force }
        if (Test-Path -LiteralPath $menu) { Remove-Item -LiteralPath $menu -Recurse -Force }
        return
    }
    New-Item -Path $key -Force | Out-Null
    $v = Get-ToolVersion (Join-Path $here 'maya\claude_bridge.py')
    foreach ($p in @(@('DisplayName', 'Wrapline MCP for Maya'), @('DisplayVersion', $v), @('Publisher', 'Wrapline'), @('InstallLocation', $InstallDir), @('UninstallString', ('"' + $bat + '"')), @('URLInfoAbout', 'https://wrapline.in/maya-mcp'), @('HelpLink', 'https://wrapline.in/contact'))) {
        New-ItemProperty -Path $key -Name $p[0] -Value ([string]$p[1]) -PropertyType String -Force | Out-Null
    }
    foreach ($n in 'NoModify', 'NoRepair') { New-ItemProperty -Path $key -Name $n -Value 1 -PropertyType DWord -Force | Out-Null }
    New-Item -ItemType Directory -Force -Path $menu | Out-Null
    $shell = New-Object -ComObject WScript.Shell
    foreach ($l in @(@('Uninstall Wrapline MCP for Maya', $bat, '-Ask'), @('Update or repair Wrapline MCP for Maya', $keepBat, ''))) {
        $s = $shell.CreateShortcut((Join-Path $menu ($l[0] + '.lnk')))
        $s.TargetPath = $l[1]; $s.Arguments = $l[2]; $s.WorkingDirectory = $env:TEMP; $s.Save()
    }
}
function Start-Apart([string]$exe) {
    # Opened through Windows Explorer, like a double-click. Opened straight from here, some apps write their log into this window,
    # keep it open, and close again together with it.
    $name = [IO.Path]::GetFileNameWithoutExtension($exe)
    try { Start-Process -FilePath (Join-Path $env:WINDIR 'explorer.exe') -ArgumentList ('"' + $exe + '"') } catch {}
    for ($i = 0; $i -lt 30; $i++) { if (Get-Process -Name $name -ErrorAction SilentlyContinue) { return }; Start-Sleep -Milliseconds 500 }
    Start-Process -FilePath $exe -WorkingDirectory $env:USERPROFILE
}
function Restart-Antigravity {
    # It is asked to close like with its own X, never forced: it may hold unsaved files or a running job. 'none' = was not open, 'again' = closed and opened, 'open' = it stayed open
    $ps = @(Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^antigravity' })
    if (-not $ps.Count) { return 'none' }
    $main = @($ps | Where-Object { $_.MainWindowHandle -ne 0 })
    $exe = ''; try { $exe = [string]$main[0].Path } catch {}
    if ($LeaveAppsOpen -or -not $main.Count -or -not $exe) { return 'open' }
    foreach ($p in $main) { try { & taskkill.exe /PID $p.Id 2>&1 | Out-Null } catch {} }
    for ($i = 0; $i -lt 30; $i++) {
        if (-not (Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^antigravity' })) { break }
        Pulse 'Closing Antigravity' 500
    }
    if (Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match '^antigravity' }) { return 'open' }
    try { Start-Apart $exe } catch { return 'open' }
    return 'again'
}
function Get-Existing {
    $f = New-Object System.Collections.ArrayList
    if (Test-Path (Join-Path $InstallDir 'server\index.js')) { [void]$f.Add('the tool folder') }
    foreach ($d in (Claude-ConfigDirs)) { if (Test-Path (Join-Path $d 'Claude Extensions\maya-bridge\manifest.json')) { [void]$f.Add('Claude'); break } }
    try {
        $t = Join-Path $CodexDir 'config.toml'
        if ((Test-Path $t) -and ([System.IO.File]::ReadAllText($t) -match 'mcp_servers\.wrapline_maya')) { [void]$f.Add('ChatGPT') }
    } catch {}
    foreach ($v in (Maya-Folders)) { if (Test-Path (Join-Path $v.FullName 'plug-ins\claude_bridge.py')) { [void]$f.Add("Maya $($v.Name)") } }
    return ,$f
}

$logFile = Join-Path $env:TEMP 'Wrapline_setup_log.txt'
try { Start-Transcript -Path $logFile -Force | Out-Null } catch {}
try {
    Say ''
    Say '  Wrapline MCP for Maya - setup' 'Cyan'
    Say '  Unofficial. Not made or endorsed by Autodesk, Anthropic, OpenAI, Google, DeepSeek or OpenCode. Nothing is sent to Wrapline.'
    Say ''
    $server = Join-Path $InstallDir 'server\index.js'
    $node = Join-Path $InstallDir 'node\node.exe'
    $keepDir = Join-Path (Split-Path $InstallDir -Parent) 'Setup'      # small copy of the setup that stays on this computer
    $keepApp = Join-Path $keepDir 'app'
    $keepBat = Join-Path $keepDir 'Update_or_Repair_Wrapline_MCP_for_Maya.bat'
    $cleanupFile = Join-Path $env:TEMP 'Wrapline_cleanup.cmd'        # written at the end of setup, run by the start .bat when it ends
    Remove-Item $cleanupFile -Force -ErrorAction SilentlyContinue
    Set-Title 'Wrapline MCP for Maya - working, please wait...'

    function Invoke-Removal([bool]$ForRepair) {
        $problems = New-Object System.Collections.ArrayList
        function Step([string]$what, [scriptblock]$do) {
            Pulse $what 500
            try { & $do; Say "      Done: $what" 'Green' }
            catch { Say "      Could not finish: $what ($($_.Exception.Message))" 'Yellow'; [void]$problems.Add($what) }
        }
        if (-not $ForRepair) { Step 'Removing it from DeepSeek' { $c = Set-DeepSeek 'remove'; if ($c -eq 4 -or $c -eq 5) { throw 'its settings were left as they are' } }
            Step 'Removing it from OpenCode' { $c = Set-OpenCode 'remove'; if ($c -eq 4 -or $c -eq 5) { throw 'its settings were left as they are' }; Start-Sleep -Milliseconds 1500 } }
        # stop the helper programs that Claude / ChatGPT started from this tool's own folder, so the folder can be deleted
        Step 'Stopping this tool''s own helper program' {
            Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 700
            if (Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) }) { throw 'it is still running' }
        }
        foreach ($d in (Claude-ConfigDirs -All)) {
            Step 'Removing it from Claude (settings file)' { Set-ClaudeConfig $d $node $server $false }
            Step 'Removing it from Claude (extension)' {
                $nodeUse = $node
                if (-not (Test-Path $nodeUse)) { $f = Get-Command node -ErrorAction SilentlyContinue; if ($f) { $nodeUse = $f.Source } }
                if (Test-Path $nodeUse) { Set-ClaudeExtension $d '' $nodeUse $false }
                else {
                    foreach ($e in @(Get-ChildItem (Join-Path $d 'Claude Extensions') -Directory -ErrorAction SilentlyContinue)) {
                        $m = Join-Path $e.FullName 'manifest.json'
                        if ($e.Name -eq 'maya-bridge' -or ((Test-Path $m) -and ([System.IO.File]::ReadAllText($m) -match '"name":\s*"maya-bridge"') -and ([System.IO.File]::ReadAllText($m) -match 'Wrapline'))) { Remove-Item $e.FullName -Recurse -Force }
                    }
                    $e = Join-Path $d 'Claude Extensions Settings\maya-bridge.json'; if (Test-Path $e) { Remove-Item $e -Force }
                }
            }
        }
        Step 'Removing it from ChatGPT' { Set-CodexConfig $node $server $false }
        if (-not $ForRepair) { Step 'Removing it from Windows Settings and the Start menu' { Set-UninstallPlaces $false '' } }
        Step 'Removing it from Antigravity' { $c = Set-Antigravity 'remove'; if ($c -eq 4 -or $c -eq 5) { throw 'its list of servers was left as it is' } }
        foreach ($v in (Maya-Folders)) {
            Step "Removing it from Maya $($v.Name)" {
                Set-MayaAutoload $v $false
                $pl = Join-Path $v.FullName 'plug-ins\claude_bridge.py'
                if (Test-Path $pl) { Remove-Item $pl -Force }
                $pp = Join-Path $v.FullName 'prefs\pluginPrefs.mel'   # Maya's own list of what it loads
                if (Test-Path $pp) {
                    $was = [System.IO.File]::ReadAllText($pp)
                    $now = [regex]::Replace($was, '(?m)^.*claude_bridge.*\r?\n?', '')
                    if ($now -ne $was) { Write-Utf8 $pp $now }
                }
            }
        }
        if (-not $ForRepair) { Step 'Removing it from Cascadeur' { [void](Set-Cascadeur 'remove') } }
        Step 'Deleting the tool folder' {
            if (Test-Path $InstallDir) {
                # when repairing, the private Node.js is kept (it is checked first), so nothing big has to be downloaded again
                $keepNode = $false
                if ($ForRepair -and (Test-Path $node)) { try { & $node --version | Out-Null; $keepNode = ($LASTEXITCODE -eq 0) } catch {} }
                $tries = 0
                while ($true) {
                    try {
                        if ($keepNode) { Get-ChildItem $InstallDir -Force | Where-Object { $_.Name -ne 'node' } | ForEach-Object { Remove-Item $_.FullName -Recurse -Force -ErrorAction Stop } }
                        else { Remove-Item $InstallDir -Recurse -Force -ErrorAction Stop }
                        break
                    }
                    catch { $tries++; if ($tries -ge 4) { throw }; Start-Sleep -Milliseconds 800 }
                }
            }
        }
        # small files the tool keeps in your user folder
        Step 'Deleting its small files' {
            $own = @('.claude_maya_token', '.claude_maya_plans.json', '.claude_maya_turn.json')
            if (-not $ForRepair) { $own += @('.wrapline_pro.json') + @(Get-ChildItem $env:USERPROFILE -Force -File -Filter '.wrapline_wish_*' -ErrorAction SilentlyContinue | ForEach-Object { $_.Name }) }   # a repair keeps the sign-in
            foreach ($n in ($own + @(Get-ChildItem $env:USERPROFILE -Force -File -ErrorAction SilentlyContinue | Where-Object { $_.Name -match '^\.claude_maya_(working(_\d+)?|70\d\d|back_on|seen|updating)\.json$' } | ForEach-Object { $_.Name }))) {
                if ($n -notmatch '^\.(claude_maya_|wrapline_pro|wrapline_wish_)') { continue }
                $f = Join-Path $env:USERPROFILE $n
                if (Test-Path -LiteralPath $f -PathType Leaf) { Remove-Item -LiteralPath $f -Force }
            }
        }
        $rec = Join-Path $env:USERPROFILE 'claude_maya_recovery'
        $kept = $false
        if (Test-Path $rec) {
            if (Get-ChildItem $rec -Recurse -File -ErrorAction SilentlyContinue) { $kept = $true } else { Remove-Item $rec -Recurse -Force -ErrorAction SilentlyContinue }
        }
        if (-not $ForRepair) {
            $un = Join-Path (Split-Path $InstallDir -Parent) 'Uninstall'
            $cmd = "ping -n 5 127.0.0.1 >nul"
            if (Test-Path $un) { $cmd += " & rd /s /q `"$un`"" }
            if (Test-Path $keepDir) { $cmd += " & rd /s /q `"$keepDir`"" }
            if ($cmd -ne 'ping -n 5 127.0.0.1 >nul') { Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $cmd -WindowStyle Hidden -WorkingDirectory $env:TEMP }
        }
        $script:rm = @{ Problems = $problems.Count; Kept = $kept; Rec = $rec }
    }

    if ($Remove -and $Ask) {
        Add-Type -AssemblyName System.Windows.Forms
        $top = New-Object System.Windows.Forms.Form -Property @{ TopMost = $true }
        $yes = [System.Windows.Forms.MessageBox]::Show($top, "Uninstall Wrapline MCP for Maya?`n`nIt is taken out of Maya, Cascadeur, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode. Your scenes and backups stay.", 'Wrapline MCP for Maya', 'YesNo', 'Question')
        $top.Dispose()
        if ($yes -ne 'Yes') { Say '  Nothing was changed.'; return }
    }
    if ($Remove) {
        Say '  Removing. Please keep this window open until it says finished.' 'Cyan'
        Invoke-Removal $false
        Say ''
        if ($script:rm.Problems -eq 0) {
            Say '  Finished. Wrapline MCP for Maya is removed from Maya, Claude, ChatGPT, Antigravity, DeepSeek and OpenCode, including its tool folder and small files.' 'Green'
        } else {
            Say '  Finished, but some parts could not be removed (see the yellow lines above). Close Maya, Claude and ChatGPT completely, then run this again.' 'Yellow'
        }
        Say '  Next: quit Claude completely (right-click its icon near the clock > Quit) and restart Maya, ChatGPT and Antigravity. Your scenes and backups were not touched.'
        if ($script:rm.Kept) { Say "  One folder was kept because it still holds recovery copies of your scenes: $($script:rm.Rec)  Delete it yourself once you do not need them." 'Yellow' }
        Set-Title 'Wrapline MCP for Maya - removed'
        return
    }

    if (-not (Test-Path (Join-Path $here 'server\index.js'))) { throw 'The "app" folder is incomplete. Unzip the whole download first, then run this again.' }

    # Already installed? A different version is put over the old one. The same version again means something did not work: repair.
    $mode = 'install'
    $newVer = Get-ToolVersion (Join-Path $here 'maya\claude_bridge.py')
    $existing = Get-Existing
    if ($Repair) { $mode = 'repair' }
    elseif ($Update) { $mode = 'update' }
    elseif ($existing.Count -gt 0) {
        $oldVer = Get-ToolVersion (Join-Path $InstallDir 'maya\claude_bridge.py')
        Say '  Wrapline MCP for Maya is already installed on this computer.' 'Yellow'
        Say "  Found in: $($existing -join ', ')" 'DarkGray'
        if ($oldVer -or $newVer) { Say ("  Installed version: {0}      This setup: {1}" -f $(if ($oldVer) { $oldVer } else { 'unknown' }), $(if ($newVer) { $newVer } else { 'unknown' })) 'DarkGray' }
        $mode = $(if ($oldVer -and $newVer -and $oldVer -eq $newVer) { 'repair' } else { 'update' })
    }
    $failed = $false
    $script:stageTotal = $(if ($mode -eq 'repair') { 6 } else { 5 })
    Say ''
    if ($mode -eq 'repair') { Say '  Repairing. This takes about two minutes. Please keep this window open until it says finished.' 'Cyan' }
    elseif ($mode -eq 'update') { Say '  Updating. This takes about a minute. Please keep this window open until it says finished.' 'Cyan' }
    else { Say '  This takes about a minute. Please keep this window open until it says finished.' 'Cyan' }
    Say '  A moving line and a progress bar show that it is still working.' 'DarkGray'
    $p1 = Set-DeepSeek 'pause'; $p2 = Set-OpenCode 'pause'
    if ($p1 -eq 0 -or $p2 -eq 0) { Start-Sleep -Milliseconds 2000 }   # an open DeepSeek or OpenCode lets go of the tool's folder
    Close-Apps

    if ($mode -eq 'repair') {
        Stage 'Removing the old install first (Maya, Claude, ChatGPT and the tool folder)'
        Invoke-Removal $true
        if ($script:rm.Problems -gt 0) { Say '      Some old parts could not be removed (yellow lines above). Close Maya, Claude and ChatGPT if you can; the setup carries on and replaces them.' 'Yellow' }
    }

    # Step 1 - the tool's own folder
    Stage 'Putting the tool in its own folder'
    Pulse 'Working'
    New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'server'), (Join-Path $InstallDir 'maya') | Out-Null
    Copy-Proved (Join-Path $here 'server\index.js') $server
    Copy-Proved (Join-Path $here 'maya\claude_bridge.py') (Join-Path $InstallDir 'maya\claude_bridge.py')
    Say "      $InstallDir" 'DarkGray'
    # a copy of the remover that does not depend on this download folder
    try {
        $un = Join-Path (Split-Path $InstallDir -Parent) 'Uninstall'
        New-Item -ItemType Directory -Force -Path $un | Out-Null
        Copy-Item (Join-Path $here 'Setup.ps1') (Join-Path $un 'Setup.ps1') -Force
        Copy-Item (Join-Path $here 'cascadeur_setup.js') (Join-Path $un 'cascadeur_setup.js') -Force -ErrorAction SilentlyContinue
        Copy-Item (Join-Path $here 'antigravity_setup.js') (Join-Path $un 'antigravity_setup.js') -Force -ErrorAction SilentlyContinue
        Copy-Item (Join-Path $here 'deepseek_setup.js') (Join-Path $un 'deepseek_setup.js') -Force -ErrorAction SilentlyContinue
        Copy-Item (Join-Path $here 'opencode_setup.js') (Join-Path $un 'opencode_setup.js') -Force -ErrorAction SilentlyContinue
        Copy-Item (Join-Path $here 'connect_apps.js') (Join-Path $un 'connect_apps.js') -Force -ErrorAction SilentlyContinue   # Maya: Wrapline MCP > Connect a new AI app
        $unBat = "@echo off`r`ntitle Wrapline MCP for Maya - remove`r`n`"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe`" -NoProfile -ExecutionPolicy Bypass -File `"%~dp0Setup.ps1`" -Remove %*`r`necho.`r`npause`r`n"
        [System.IO.File]::WriteAllText((Join-Path $un 'Remove_Wrapline_MCP_for_Maya.bat'), $unBat)
        Set-UninstallPlaces $true (Join-Path $un 'Remove_Wrapline_MCP_for_Maya.bat')
    } catch {}
    # a small copy of the setup that stays on this computer: this download can then be deleted,
    # and the setup (update, repair, or finishing Maya / Claude / ChatGPT later) still runs from here
    $keptOk = $false
    try {
        if ($here.TrimEnd('\') -ne $keepApp.TrimEnd('\')) {
            foreach ($rel in @('Setup.ps1', 'maya-bridge.mcpb', 'install_in_maya.py', 'maya\claude_bridge.py', 'server\index.js', 'cascadeur_setup.js', 'antigravity_setup.js', 'deepseek_setup.js', 'opencode_setup.js', 'connect_apps.js', 'cascadeur\start.py', 'cascadeur\menu.py', 'cascadeur\sign_in.py', 'cascadeur\uninstall.py', 'sign_in.js')) {
                $src = Join-Path $here $rel
                if (Test-Path $src) {
                    $dst = Join-Path $keepApp $rel
                    New-Item -ItemType Directory -Force -Path (Split-Path $dst) | Out-Null
                    Copy-Item $src $dst -Force
                }
            }
        }
        $chk = Join-Path $here 'Check_Connection_Windows.bat'
        if (Test-Path $chk) { Copy-Item $chk (Join-Path $keepDir 'Check_Connection_Windows.bat') -Force }
        $batLines = @('@echo off', 'title Wrapline MCP for Maya - update or repair', 'set "WLPS=%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe"',
            'if not exist "%WLPS%" set "WLPS=powershell"',
            '"%WLPS%" -NoProfile -ExecutionPolicy Bypass -File "%~dp0app\Setup.ps1"', 'if errorlevel 1 goto hold', 'echo This window closes by itself in 5 seconds.', 'ping -n 6 127.0.0.1 >nul', 'exit /b 0', ':hold', 'echo.', 'pause')
        [System.IO.File]::WriteAllText($keepBat, (($batLines -join "`r`n") + "`r`n"))
        $keptOk = (Test-Path (Join-Path $keepApp 'Setup.ps1')) -and (Test-Path (Join-Path $keepApp 'server\index.js')) -and (Test-Path (Join-Path $keepApp 'maya\claude_bridge.py')) -and (Test-Path (Join-Path $keepApp 'maya-bridge.mcpb')) -and (Test-Path $keepBat)
    } catch {}
    if ($keptOk) { Say "      A small copy of the setup is kept in $keepDir" 'DarkGray' }
    $mcpbHint = $(if ($keptOk) { Join-Path $keepApp 'maya-bridge.mcpb' } else { 'app\maya-bridge.mcpb' })

    # Step 2 - Maya
    Stage 'Adding the tool to Maya'
    Pulse 'Working'
    $mayas = Maya-Folders
    if ($mayas.Count -eq 0) {
        $mayaTodo = $todo.Count
        [void]$todo.Add($(if ($keptOk) { "Maya was not found. When you install Maya later: open it once, close it, then double-click  $keepBat" } else { 'Maya was not found. Open Maya once, close it, then run this setup again. (Or drag app\install_in_maya.py into the Maya window.)' }))
        Say '      Maya (2022 or newer) was not found on this computer.' 'Yellow'
    } else {
        foreach ($v in $mayas) {
            $pdir = Join-Path $v.FullName 'plug-ins'
            New-Item -ItemType Directory -Force -Path $pdir | Out-Null
            Copy-Proved (Join-Path $here 'maya\claude_bridge.py') (Join-Path $pdir 'claude_bridge.py')
            Set-MayaAutoload $v $true
            Say "      Maya $($v.Name): ready" 'Green'
        }
        [void]$notes.Add($(if ($script:stillOpen -contains 'Maya') { 'Restart Maya. ' } else { '' }) + 'Maya connects by itself when it opens.')
    }

    # Step 3 - private Node.js (only needed for the settings-file route)
    Stage 'Getting the small helper program the tool runs on'
    if (-not (Test-Path $node)) {
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'x64' }
            $name = "node-$NodeVersion-win-$arch"
            $base = "https://nodejs.org/dist/$NodeVersion"
            Say '      Downloading about 30 MB (one time)...' 'DarkGray'
            $tmp = Join-Path ([System.IO.Path]::GetTempPath()) ('wrapline_' + [guid]::NewGuid().ToString('N'))
            New-Item -ItemType Directory -Force -Path $tmp | Out-Null
            $zip = Join-Path $tmp "$name.zip"
            Spin { param($u, $o) $ProgressPreference = 'SilentlyContinue'; [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $o } @("$base/$name.zip", $zip) 'Downloading, please wait'
            $sums = (Invoke-WebRequest -UseBasicParsing -Uri "$base/SHASUMS256.txt").Content
            $line = ($sums -split "`n" | Where-Object { $_ -match [regex]::Escape("$name.zip") } | Select-Object -First 1)
            if (-not $line) { throw 'Could not read the checksum list.' }
            if ((($line.Trim() -split '\s+')[0].ToLower()) -ne (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()) { throw 'The download did not match its checksum, so it was not used.' }
            Spin { param($z, $d) Expand-Archive -Path $z -DestinationPath $d -Force } @($zip, $tmp) 'Unpacking'
            New-Item -ItemType Directory -Force -Path (Split-Path $node) | Out-Null
            Copy-Item (Join-Path $tmp "$name\node.exe") $node -Force
            Remove-Item $tmp -Recurse -Force
        } catch {
            $found = Get-Command node -ErrorAction SilentlyContinue
            if ($found) { $node = $found.Source; Say '      Download failed; using Node.js already on this computer.' 'Yellow' }
            else { throw "Could not download the helper program: $($_.Exception.Message) Check your internet connection and run this again." }
        }
    }
    Say "      Ready ($(& $node --version))" 'Green'

    # Cascadeur: its own script server starts with it from now on. Needs the helper program from the step before.
    $casc = Set-Cascadeur 'add'
    if ($casc -eq 0) {
        Say '      Cascadeur: ready. It connects by itself each time it opens.' 'Green'
        if ($script:stillOpen -contains 'Cascadeur') { [void]$notes.Add('Restart Cascadeur, so that it connects by itself.') }
    } elseif ($casc -ne 3) {
        [void]$todo.Add('Cascadeur is not connected yet: close Cascadeur, restart the computer, then run this setup again. Everything else is ready.')
    }
    $blender = [bool](Test-Path (Join-Path $env:APPDATA 'Blender Foundation\Blender'))
    if ($mayas.Count -eq 0) {
        if ($casc -eq 0 -or $blender) {
            Say "      Without Maya it works in $(Join-Names @(@('Cascadeur') * [int]($casc -eq 0) + @('Blender') * [int]$blender)). Nothing is missing." 'Green'
            $todo.RemoveAt($mayaTodo)
            [void]$notes.Add($(if ($keptOk) { "If you install Maya later: open it once, close it, then double-click  $keepBat" } else { 'If you install Maya later: open it once, close it, then run this setup again.' }))
        }
    }

    # Step 4 - Claude desktop app
    Stage 'Connecting the Claude desktop app'
    Pulse 'Working'
    if (Claude-ConfigDirs) {
        foreach ($d in (Claude-ConfigDirs)) { Say "      Claude's data folder: $d" 'DarkGray' }
        Say '      Installing the extension. This can take 10 to 20 seconds...' 'DarkGray'
        $mcpb = Join-Path $here 'maya-bridge.mcpb'
        foreach ($d in (Claude-ConfigDirs)) {
            try {
                Set-ClaudeExtension $d $mcpb $node $true
                try { Set-ClaudeConfig $d $node $server $false } catch {}   # no second copy in the settings file
            } catch {
                $failed = $true
                try { Set-ClaudeConfig $d $node $server $true } catch {}
            }
        }
        if ($failed) {
            Say '      Could not install it as a Claude extension, so it was added to Claude another way.' 'Yellow'
            [void]$notes.Add("Claude: if it does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick  $mcpbHint")
        } else {
            Say '      Installed in Claude as an extension.' 'Green'
        }
        foreach ($d in (Claude-ConfigDirs)) {
            $okReg = $false
            try { $okReg = [bool](([IO.File]::ReadAllText((Join-Path $d 'extensions-installations.json')) | ConvertFrom-Json).extensions.'maya-bridge') } catch {}
            $okDir = Test-Path (Join-Path $d 'Claude Extensions\maya-bridge\manifest.json')
            if ($okReg -and $okDir) { Say "      Checked: $d" 'DarkGray' } else { Say "      Not confirmed in: $d" 'Yellow' }
        }
        $extFound = $false
        foreach ($d in (Claude-ConfigDirs)) {
            $ext = Join-Path $d 'Claude Extensions'
            if ((Test-Path $ext) -and (Get-ChildItem $ext -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'maya' -and $_.Name -match 'wrapline' })) { $extFound = $true }
        }
        try { [System.IO.File]::WriteAllText((Join-Path $InstallDir 'claude_path.txt'), ((Claude-ConfigDirs) -join "`r`n") + "`r`n") } catch {}
        if ($script:stillOpen -contains 'Claude') { [void]$notes.Add('Claude: quit Claude completely (right-click its icon near the clock > Quit), then open it again.') }
        if ($extFound -and -not $failed) { [void]$notes.Add('Claude: if the tools show twice, open Claude > Settings > Extensions and remove the older Wrapline / Maya extension.') }
    } elseif (Claude-Installed) {
        Say '      Claude is installed but has never been opened.' 'Yellow'
        [void]$todo.Add('Open the Claude desktop app once, sign in, close it, then run this setup again.')
    } else {
        Say '      The Claude desktop app was not found.' 'Yellow'
        [void]$todo.Add('To use Claude: install the Claude desktop app from https://claude.ai/download, open it once and sign in, then run this setup again.')
    }

    # Step 5 - ChatGPT desktop app
    Stage 'Connecting ChatGPT, Antigravity, DeepSeek and OpenCode'
    Pulse 'Working'
    if ((ChatGPT-Installed) -or (Test-Path $CodexDir)) {
        Set-CodexConfig $node $server $true
        if ((Test-Path (Join-Path $CodexDir 'config.toml')) -and ([IO.File]::ReadAllText((Join-Path $CodexDir 'config.toml')) -match 'mcp_servers\.wrapline_maya')) { Say "      Added to ChatGPT ($CodexDir)." 'Green' }
        else { Say "      Could not confirm it was added in $CodexDir" 'Yellow' }
        if ($script:stillOpen -contains 'ChatGPT') { [void]$notes.Add('ChatGPT: quit it completely and open it again.') }
    } else {
        Say '      The ChatGPT desktop app was not found.' 'Yellow'
        [void]$todo.Add('To use ChatGPT too (handy when one app hits its limit): install the ChatGPT desktop app from https://openai.com/chatgpt/download, open it once and sign in, then run this setup again.')
    }
    # Google Antigravity, for everybody who has it: a third app when the others have reached their limit
    $anti = Set-Antigravity 'add'
    if ($anti -eq 0) {
        Say '      Added to Antigravity.' 'Green'
        $was = Restart-Antigravity
        if ($was -eq 'again') { Say '      Antigravity was closed and opened again.' 'Green' }
        elseif ($was -eq 'open') { [void]$notes.Add('Antigravity: save your work there, close it and open it again.') }
    } elseif ($anti -eq 3) { Say '      Antigravity was not found. It is not needed; if you install it later, run this setup again.' 'DarkGray' }
    else { [void]$todo.Add('Antigravity: its list of MCP servers could not be changed. Close Antigravity, then run this setup again. Everything else is ready.') }
    $deep = Set-DeepSeek 'add'
    if ($deep -eq 0) { Say '      Added to DeepSeek.' 'Green'; [void]$notes.Add('DeepSeek: start a new chat there. Its AI needs a balance in your DeepSeek account. If the tool is not listed, close DeepSeek fully (its icon near the clock > Quit) and open it again.') }
    elseif ($deep -eq 3) { Say '      DeepSeek was not found. It is not needed; if you install it later, run this setup again.' 'DarkGray' }
    else { [void]$todo.Add('DeepSeek: its settings could not be changed. Close DeepSeek, then run this setup again. Everything else is ready.') }
    $code = Set-OpenCode 'add'
    if ($code -eq 0) { Say '      Added to OpenCode.' 'Green'; [void]$notes.Add('OpenCode: start a new chat there. If the tool is not listed, close OpenCode fully and open it again.') }
    elseif ($code -eq 3) { Say '      OpenCode was not found. It is not needed; if you install it later, run this setup again.' 'DarkGray' }
    else { [void]$todo.Add('OpenCode: its settings could not be changed. Close OpenCode, then run this setup again. Everything else is ready.') }

    Say ''
    Say ('      ' + (Bar 1 1)) 'Green'
    Say $(if ($mode -eq 'repair') { '  Repair finished.' } elseif ($mode -eq 'update') { '  Update finished.' } else { '  Setup finished.' }) 'Green'
    $script:reopened = $true
    $back = @(Reopen-Apps)
    $mayasBack = Reopen-Mayas
    if ($mayasBack) { $back = @('Maya') + $back }
    if (Reopen-Cascs) { $back = @('Cascadeur') + $back }
    if ($back.Count) { Say "  Opened again: $(Join-Names $back)" 'Green' }
    $mine = @($script:wasOpen | Where-Object { $script:stillOpen -notcontains $_ -and $back -notcontains $_ })
    if ($mine.Count) { [void]$notes.Add("Open $(Join-Names $mine) again.") }
    Set-Title 'Wrapline MCP for Maya - finished'
    if ($todo.Count) {
        Say ''; Say '  STILL TO DO:' 'Yellow'
        $i = 1; foreach ($t in $todo) { Say "   $i. $t" 'Yellow'; $i++ }
    }
    Say ''; Say '  NEXT:' 'Cyan'
    $i = 1; foreach ($t in $notes) { Say "   $i. $t"; $i++ }
    Say "   $i. In your chat, say:  check $(if ($mayas.Count) { 'Maya' } elseif ($casc -eq 0) { 'Cascadeur' } elseif ($blender) { 'Blender' } else { 'Maya' })"
    Say ''
    Say "  If Claude does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick  $mcpbHint" 'DarkGray'
    if ($keptOk) { Say "  To update or repair it later, double-click:  $keepBat" 'DarkGray' }
    Say '  To uninstall later: Windows Settings > Apps > Wrapline MCP for Maya, or in Maya: Wrapline MCP > Uninstall.' 'DarkGray'

    # Delete the extracted download and the zip by default. Setup keeps its own small copy, so the download is not needed
    # any more, even when Maya, Claude or ChatGPT is still missing (the kept copy finishes that later).
    $runningFromKept = ($here.TrimEnd('\') -eq $keepApp.TrimEnd('\'))
    if (-not $failed -and -not $KeepDownload -and -not $runningFromKept -and ($keptOk -or $todo.Count -eq 0)) {
        $root = (Split-Path $here -Parent).TrimEnd('\')
        $special = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('MyDocuments'), $env:USERPROFILE, (Join-Path $env:USERPROFILE 'Downloads')) | ForEach-Object { $_.TrimEnd('\') }
        # Protection: never delete anything that looks like the owner's own copy. A KEEP_THIS_FOLDER.txt file or a .git folder
        # in this folder or in any folder above it means keep everything.
        $guarded = $false
        $walk = $root
        for ($i = 0; $i -lt 12 -and $walk -and $walk.Length -gt 3; $i++) {
            if ((Test-Path -LiteralPath (Join-Path $walk 'KEEP_THIS_FOLDER.txt')) -or (Test-Path -LiteralPath (Join-Path $walk '.git'))) { $guarded = $true; break }
            $walk = (Split-Path $walk -Parent)
        }
        # Only a normal download is cleaned up: the folder must be inside Downloads, Desktop or the Temp folder.
        $okSpots = @((Join-Path $env:USERPROFILE 'Downloads'), [Environment]::GetFolderPath('Desktop'), $env:TEMP) | Where-Object { $_ } | ForEach-Object { $_.TrimEnd('\') }
        $inSpot = $false
        foreach ($s in $okSpots) { if ($root.StartsWith($s + '\', [StringComparison]::OrdinalIgnoreCase)) { $inSpot = $true } }
        $looksRight = (Test-Path (Join-Path $root '1_START_HERE_Windows.bat')) -and (Test-Path (Join-Path $here 'Setup.ps1')) -and ($root.Length -gt 3) -and ($special -notcontains $root) -and (-not $guarded) -and $inSpot
        if ($looksRight) {
            # Windows "Extract All" puts the files in an extra folder named after the zip. Remove that one too, but only when it holds nothing else.
            $top = $root
            $outer = (Split-Path $root -Parent).TrimEnd('\')
            if ($outer.Length -gt 3 -and ($special -notcontains $outer) -and ((Split-Path $outer -Leaf) -like 'Wrapline_MCP_for_Maya*')) {
                $inside = @(Get-ChildItem $outer -Force -ErrorAction SilentlyContinue)
                if ($inside.Count -eq 1 -and $inside[0].FullName.TrimEnd('\') -eq $root) { $top = $outer }
            }
            # the zip: next to the folder that is deleted, and in Downloads
            $zips = New-Object System.Collections.ArrayList
            foreach ($dir in @((Split-Path $top -Parent), (Join-Path $env:USERPROFILE 'Downloads'))) {
                if ($dir -and (Test-Path $dir)) {
                    foreach ($z in @(Get-ChildItem $dir -File -Filter 'Wrapline_MCP_for_Maya_Windows*.zip' -ErrorAction SilentlyContinue)) { if ($zips -notcontains $z.FullName) { [void]$zips.Add($z.FullName) } }
                }
            }
            Say ''
            if ($todo.Count -eq 0) { Say '  Everything is installed. You do not need the download any more.' 'Cyan' }
            else { Say '  You do not need the download any more: the setup keeps its own small copy,' 'Cyan'; Say "  so you can finish the steps above later by double-clicking  $keepBat" 'Cyan' }
            Say "  Deleting this folder to save space: $top" 'DarkGray'
            foreach ($z in $zips) { Say "  Deleting the zip file: $z" 'DarkGray' }
            Say '  It is removed when this window closes.' 'Green'
            # a hidden helper keeps trying until the folder is free, then it closes itself (it gives up after about 3 minutes)
            $cmd = 'ping -n 3 127.0.0.1 >nul & for /l %i in (1,1,90) do if exist "' + $top + '" (rd /s /q "' + $top + '" 2>nul & ping -n 3 127.0.0.1 >nul)'
            foreach ($z in $zips) { $cmd += ' & del /f /q "' + $z + '" 2>nul' }
            # the helper must start OUTSIDE the folder it deletes: a program whose working folder is the folder keeps it open
            Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $cmd -WindowStyle Hidden -WorkingDirectory $env:TEMP
            # most reliable part: a cleanup script that the start .bat runs at its end,
            # when nothing is using the folder any more
            try {
                $esc = { param($t) ([string]$t).Replace('%', '%%') }
                $t2 = & $esc $top
                $cl = New-Object System.Collections.ArrayList
                foreach ($line in @('@echo off', 'chcp 65001 >nul', 'cd /d "%TEMP%"', 'set "n=0"', ':again',
                        ('if not exist "' + $t2 + '" goto zips'), ('rd /s /q "' + $t2 + '" 2>nul'), ('if not exist "' + $t2 + '" goto zips'),
                        'set /a n+=1', 'if %n% GEQ 40 goto zips', 'ping -n 3 127.0.0.1 >nul', 'goto again', ':zips')) { [void]$cl.Add($line) }
                foreach ($z in $zips) { [void]$cl.Add('del /f /q "' + (& $esc $z) + '" 2>nul') }
                [void]$cl.Add('(goto) 2>nul & del /f /q "%~f0" 2>nul')
                [System.IO.File]::WriteAllText($cleanupFile, (($cl -join "`r`n") + "`r`n"), (New-Object System.Text.UTF8Encoding($false)))
            } catch {}
        }
        elseif (Test-Path (Join-Path $root '1_START_HERE_Windows.bat')) {
            Say ''
            Say '  This folder was left where it is (it is marked to keep, or it is not in Downloads, Desktop or Temp).' 'DarkGray'
            Say "  You can delete it yourself when you do not need it: $root" 'DarkGray'
        }
    }
} catch {
    Say ''
    Say "Something went wrong: $($_.Exception.Message)" 'Red'
    Say "Where it happened: $($_.InvocationInfo.PositionMessage)" 'DarkGray'
    try { if (-not $Remove -and (Test-Path $server)) { [void](Set-DeepSeek 'add'); [void](Set-OpenCode 'add') } } catch {}
    if (-not $script:reopened -and $script:wasOpen.Count) {   # nobody is left without the programs that were open before
        $script:reopened = $true
        try { $back = @(Reopen-Apps); if (Reopen-Mayas) { $back = @('Maya') + $back }; if (Reopen-Cascs) { $back = @('Cascadeur') + $back }; if ($back.Count) { Say "  Opened again: $(Join-Names $back)" 'Green' } } catch {}
    }
    try { Stop-Transcript | Out-Null } catch {}
    try {
        $desk = [Environment]::GetFolderPath('Desktop')
        Copy-Item $logFile (Join-Path $desk 'Wrapline_setup_log.txt') -Force
        Say 'A file called Wrapline_setup_log.txt was saved on your Desktop.' 'Yellow'
        Say 'Send that file (or a photo of this window) to support@wrapline.in and we will help.' 'Red'
    } catch { Say 'Write to support@wrapline.in with this message and we will help.' 'Red' }
    exit 1
}
# 0 = all good, the window may close by itself. 2 = something is still to do, so it stays open to be read.
if ($Remove) { exit 0 }
if ($failed -or ($mayas.Count -eq 0 -and $casc -ne 0 -and -not $blender) -or $script:stillOpen.Count -or -not ((Claude-ConfigDirs) -or (ChatGPT-Installed) -or (Test-Path $CodexDir) -or ($anti -eq 0) -or ($deep -eq 0) -or ($code -eq 0))) { exit 2 }
exit 0
