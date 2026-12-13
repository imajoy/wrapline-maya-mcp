# Wrapline MCP for Maya - one-click setup (Windows)
param([switch]$Remove, [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'Wrapline\MayaMCP'),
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
    if ($obj.mcpServers.PSObject.Properties['wrapline_maya']) { $obj.mcpServers.PSObject.Properties.Remove('wrapline_maya') }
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
delete o.extensions[id];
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
    $text = [regex]::Replace($text, '(?ms)^\[mcp_servers\.wrapline_maya\].*?(?=^\[|\z)', '')
    if ($add) {
        $block = "[mcp_servers.wrapline_maya]`r`ncommand = '$node'`r`nargs = ['$server']`r`nenv = { WRAPLINE_CLIENT = `"chatgpt`" }`r`ntool_timeout_sec = 120`r`n"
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

$logFile = Join-Path $env:TEMP 'Wrapline_setup_log.txt'
try { Start-Transcript -Path $logFile -Force | Out-Null } catch {}
try {
    Say ''
    Say '  Wrapline MCP for Maya - setup' 'Cyan'
    Say '  Unofficial. Not made or endorsed by Autodesk, Anthropic or OpenAI. Nothing is sent to Wrapline.'
    Say ''
    $server = Join-Path $InstallDir 'server\index.js'
    $node = Join-Path $InstallDir 'node\node.exe'

    if ($Remove) {
        Say '  Removing. Please keep this window open until it says finished.' 'Cyan'
        $problems = New-Object System.Collections.ArrayList
        function Step([string]$what, [scriptblock]$do) {
            Pulse $what 500
            try { & $do; Say "      Done: $what" 'Green' }
            catch { Say "      Could not finish: $what ($($_.Exception.Message))" 'Yellow'; [void]$problems.Add($what) }
        }
        # stop the helper programs that Claude / ChatGPT started from this tool's own folder, so the folder can be deleted
        Step 'Stopping the tool in the background' {
            Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith($InstallDir, [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force -ErrorAction SilentlyContinue
            Start-Sleep -Milliseconds 700
        }
        foreach ($d in (Claude-ConfigDirs -All)) {
            Step 'Removing it from Claude (settings file)' { Set-ClaudeConfig $d $node $server $false }
            Step 'Removing it from Claude (extension)' {
                $nodeUse = $node
                if (-not (Test-Path $nodeUse)) { $f = Get-Command node -ErrorAction SilentlyContinue; if ($f) { $nodeUse = $f.Source } }
                if (Test-Path $nodeUse) { Set-ClaudeExtension $d '' $nodeUse $false }
                else {
                    $e = Join-Path $d 'Claude Extensions\maya-bridge'; if (Test-Path $e) { Remove-Item $e -Recurse -Force }
                    $e = Join-Path $d 'Claude Extensions Settings\maya-bridge.json'; if (Test-Path $e) { Remove-Item $e -Force }
                }
            }
        }
        Step 'Removing it from ChatGPT' { Set-CodexConfig $node $server $false }
        foreach ($v in (Maya-Folders)) {
            Step "Removing it from Maya $($v.Name)" {
                Set-MayaAutoload $v $false
                $pl = Join-Path $v.FullName 'plug-ins\claude_bridge.py'
                if (Test-Path $pl) { Remove-Item $pl -Force }
            }
        }
        Step 'Deleting the tool folder' {
            if (Test-Path $InstallDir) {
                $tries = 0
                while ($true) {
                    try { Remove-Item $InstallDir -Recurse -Force -ErrorAction Stop; break }
                    catch { $tries++; if ($tries -ge 4) { throw }; Start-Sleep -Milliseconds 800 }
                }
            }
        }
        # small files the tool keeps in your user folder
        Step 'Deleting its small files' {
            foreach ($n in @('.claude_maya_token', '.claude_maya_plans.json', '.claude_maya_working.json')) {
                $f = Join-Path $env:USERPROFILE $n
                if (Test-Path $f) { Remove-Item $f -Force }
            }
        }
        $rec = Join-Path $env:USERPROFILE 'claude_maya_recovery'
        $kept = $false
        if (Test-Path $rec) {
            if (Get-ChildItem $rec -Recurse -File -ErrorAction SilentlyContinue) { $kept = $true } else { Remove-Item $rec -Recurse -Force -ErrorAction SilentlyContinue }
        }
        $un = Join-Path (Split-Path $InstallDir -Parent) 'Uninstall'
        if (Test-Path $un) { Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', "ping -n 5 127.0.0.1 >nul & rd /s /q `"$un`"" -WindowStyle Hidden }
        Say ''
        if ($problems.Count -eq 0) {
            Say '  Finished. Wrapline MCP for Maya is removed from Maya, Claude and ChatGPT, including its tool folder and small files.' 'Green'
        } else {
            Say '  Finished, but some parts could not be removed (see the yellow lines above). Close Maya, Claude and ChatGPT completely, then run this again.' 'Yellow'
        }
        Say '  Next: quit Claude completely (right-click its icon near the clock > Quit) and restart Maya and ChatGPT. Your scenes and backups were not touched.'
        if ($kept) { Say "  One folder was kept because it still holds recovery copies of your scenes: $rec  Delete it yourself once you do not need them." 'Yellow' }
        return
    }

    if (-not (Test-Path (Join-Path $here 'server\index.js'))) { throw 'The "app" folder is incomplete. Unzip the whole download first, then run this again.' }

    # Step 1 - the tool's own folder
    Say '  This takes about a minute. Please keep this window open until it says finished.' 'Cyan'
    Say ''
    Say '[1/5] Putting the tool in its own folder...'
    Pulse 'Working'
    New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'server'), (Join-Path $InstallDir 'maya') | Out-Null
    Copy-Item (Join-Path $here 'server\index.js') $server -Force
    Copy-Item (Join-Path $here 'maya\claude_bridge.py') (Join-Path $InstallDir 'maya\claude_bridge.py') -Force
    Say "      $InstallDir" 'DarkGray'
    # a copy of the remover that does not depend on this download folder
    try {
        $un = Join-Path (Split-Path $InstallDir -Parent) 'Uninstall'
        New-Item -ItemType Directory -Force -Path $un | Out-Null
        Copy-Item (Join-Path $here 'Setup.ps1') (Join-Path $un 'Setup.ps1') -Force
        $unBat = "@echo off`r`ntitle Wrapline MCP for Maya - remove`r`npowershell -NoProfile -ExecutionPolicy Bypass -File `"%~dp0Setup.ps1`" -Remove`r`necho.`r`npause`r`n"
        [System.IO.File]::WriteAllText((Join-Path $un 'Remove_Wrapline_MCP_for_Maya.bat'), $unBat)
    } catch {}

    # Step 2 - Maya
    Say '[2/5] Adding the tool to Maya...'
    Pulse 'Working'
    $mayas = Maya-Folders
    if ($mayas.Count -eq 0) {
        [void]$todo.Add('Maya was not found. Open Maya once, close it, then run this setup again. (Or drag app\install_in_maya.py into the Maya window.)')
        Say '      Maya (2022 or newer) was not found on this computer.' 'Yellow'
    } else {
        foreach ($v in $mayas) {
            $pdir = Join-Path $v.FullName 'plug-ins'
            New-Item -ItemType Directory -Force -Path $pdir | Out-Null
            Copy-Item (Join-Path $here 'maya\claude_bridge.py') (Join-Path $pdir 'claude_bridge.py') -Force
            Set-MayaAutoload $v $true
            Say "      Maya $($v.Name): ready" 'Green'
        }
        [void]$notes.Add('Restart Maya if it is open. A "Claude" menu appears. Click  Claude > Start bridge  each time you open Maya.')
    }

    # Step 3 - private Node.js (only needed for the settings-file route)
    Say '[3/5] Getting the small helper program the tool runs on...'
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

    # Step 4 - Claude desktop app
    Say '[4/5] Connecting the Claude desktop app...'
    Pulse 'Working'
    $extFound = $false
    foreach ($d in (Claude-ConfigDirs)) {
        $ext = Join-Path $d 'Claude Extensions'
        if ((Test-Path $ext) -and (Get-ChildItem $ext -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -match 'maya' -and $_.Name -ne 'maya-bridge' })) { $extFound = $true }
    }
    if (Claude-ConfigDirs) {
        foreach ($d in (Claude-ConfigDirs)) { Say "      Claude's data folder: $d" 'DarkGray' }
        $mcpb = Join-Path $here 'maya-bridge.mcpb'
        $failed = $false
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
            [void]$notes.Add('Claude: if it does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick  app\maya-bridge.mcpb')
        } else {
            Say '      Installed in Claude as an extension.' 'Green'
        }
        foreach ($d in (Claude-ConfigDirs)) {
            $okReg = $false
            try { $okReg = [bool](([IO.File]::ReadAllText((Join-Path $d 'extensions-installations.json')) | ConvertFrom-Json).extensions.'maya-bridge') } catch {}
            $okDir = Test-Path (Join-Path $d 'Claude Extensions\maya-bridge\manifest.json')
            if ($okReg -and $okDir) { Say "      Checked: $d" 'DarkGray' } else { Say "      Not confirmed in: $d" 'Yellow' }
        }
        try { [System.IO.File]::WriteAllText((Join-Path $InstallDir 'claude_path.txt'), ((Claude-ConfigDirs) -join "`r`n") + "`r`n") } catch {}
        [void]$notes.Add('Claude: quit Claude completely (right-click its icon near the clock > Quit), then open it again.')
        if ($extFound -and -not $failed) { [void]$notes.Add('Claude: if the tools show twice, open Claude > Settings > Extensions and remove the older Wrapline / Maya extension.') }
    } elseif (Claude-Installed) {
        Say '      Claude is installed but has never been opened.' 'Yellow'
        [void]$todo.Add('Open the Claude desktop app once, sign in, close it, then run this setup again.')
    } else {
        Say '      The Claude desktop app was not found.' 'Yellow'
        [void]$todo.Add('To use Claude: install the Claude desktop app from https://claude.ai/download, open it once and sign in, then run this setup again.')
    }

    # Step 5 - ChatGPT desktop app
    Say '[5/5] Connecting the ChatGPT desktop app...'
    Pulse 'Working'
    if ((ChatGPT-Installed) -or (Test-Path $CodexDir)) {
        Set-CodexConfig $node $server $true
        if ((Test-Path (Join-Path $CodexDir 'config.toml')) -and ([IO.File]::ReadAllText((Join-Path $CodexDir 'config.toml')) -match 'mcp_servers\.wrapline_maya')) { Say "      Added to ChatGPT ($CodexDir)." 'Green' }
        else { Say "      Could not confirm it was added in $CodexDir" 'Yellow' }
        [void]$notes.Add('ChatGPT: quit it completely and open it again.')
    } else {
        Say '      The ChatGPT desktop app was not found.' 'Yellow'
        [void]$todo.Add('To use ChatGPT too (handy when one app hits its limit): install the ChatGPT desktop app from https://openai.com/chatgpt/download, open it once and sign in, then run this setup again.')
    }

    Say ''
    Say '  Setup finished.' 'Green'
    if ($todo.Count) {
        Say ''; Say '  STILL TO DO:' 'Yellow'
        $i = 1; foreach ($t in $todo) { Say "   $i. $t" 'Yellow'; $i++ }
    }
    Say ''; Say '  NEXT:' 'Cyan'
    $i = 1; foreach ($t in $notes) { Say "   $i. $t"; $i++ }
    Say "   $i. In your chat, say:  check Maya"
    Say ''
    Say '  If Claude does not show the tool, install it by hand: Claude > Settings > Extensions > Advanced settings > Install Extension... > pick  app\maya-bridge.mcpb' 'DarkGray'
    Say "  To remove it later, double-click:  $(Join-Path (Split-Path $InstallDir -Parent) 'Uninstall\Remove_Wrapline_MCP_for_Maya.bat')" 'DarkGray'

    # Offer to delete the extracted download, but only when everything is installed and nothing is left to do.
    if ($todo.Count -eq 0 -and -not $failed) {
        $root = Split-Path $here -Parent
        $zip = Join-Path (Split-Path $root -Parent) 'Wrapline_MCP_for_Maya_Windows.zip'
        $special = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('MyDocuments'), $env:USERPROFILE, (Join-Path $env:USERPROFILE 'Downloads')) | ForEach-Object { $_.TrimEnd('\') }
        $looksRight = (Test-Path (Join-Path $root '1_START_HERE_Windows.bat')) -and (Test-Path (Join-Path $here 'Setup.ps1')) -and ($root.TrimEnd('\').Length -gt 3) -and ($special -notcontains $root.TrimEnd('\'))
        if ($looksRight) {
            Say ''
            Say '  Everything is installed. You do not need this download folder any more.' 'Cyan'
            Say "  Folder: $root" 'DarkGray'
            if (Test-Path $zip) { Say "  Zip file: $zip" 'DarkGray' }
            $ans = Read-Host '  Delete it now to save space? Type Y and press Enter to delete, or just press Enter to keep it'
            if ($ans -match '^[Yy]') {
                $cmd = "ping -n 4 127.0.0.1 >nul & rd /s /q `"$root`""
                if (Test-Path $zip) { $cmd += " & del /f /q `"$zip`"" }
                Start-Process -FilePath 'cmd.exe' -ArgumentList '/c', $cmd -WindowStyle Hidden
                Say '  It will be deleted in a few seconds, after this window closes.' 'Green'
            }
        }
    }
} catch {
    Say ''
    Say "Something went wrong: $($_.Exception.Message)" 'Red'
    Say "Where it happened: $($_.InvocationInfo.PositionMessage)" 'DarkGray'
    try { Stop-Transcript | Out-Null } catch {}
    try {
        $desk = [Environment]::GetFolderPath('Desktop')
        Copy-Item $logFile (Join-Path $desk 'Wrapline_setup_log.txt') -Force
        Say 'A file called Wrapline_setup_log.txt was saved on your Desktop.' 'Yellow'
        Say 'Send that file (or a photo of this window) to support@wrapline.in and we will help.' 'Red'
    } catch { Say 'Write to support@wrapline.in with this message and we will help.' 'Red' }
    exit 1
}
