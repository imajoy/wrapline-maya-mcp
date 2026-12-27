$ErrorActionPreference='Stop'; $fail=0
function Check($name,$ok){ if($ok){Write-Host "PASS  $name"}else{Write-Host "FAIL  $name"; $script:fail++} }
$root=(Get-Location).Path; Expand-Archive "$root\full-edition\dist\Wrapline_MCP_for_Maya_Windows.zip" "$root\dl" -Force
$app=(Get-ChildItem "$root\dl" -Directory)[0].FullName; $setup="$app\app\Setup.ps1"; $inst="$env:LOCALAPPDATA\Wrapline\MayaMCP"
Add-Type -Path "$root\qc\Fake.cs" -ReferencedAssemblies System.Windows.Forms,System.Drawing -OutputAssembly "$root\fake.exe" -OutputType WindowsApplication
$C="$env:LOCALAPPDATA\AnthropicClaude\claude.exe"; $G="$env:LOCALAPPDATA\Programs\ChatGPT\ChatGPT.exe"; $M="C:\FakeMaya\bin\maya.exe"; $X="C:\other\claude.exe"; $H="$env:LOCALAPPDATA\OpenAI\Codex\bin\codex.exe"
foreach($p in $H,$C,$G,$M,$X){ New-Item -ItemType Directory -Force (Split-Path $p)|Out-Null; Copy-Item "$root\fake.exe" $p -Force }
New-Item -ItemType Directory -Force "$env:APPDATA\Claude","$([Environment]::GetFolderPath('MyDocuments'))\maya\2023\scripts"|Out-Null; Set-Content "$env:APPDATA\Claude\Local State" '{}'; Set-Content "$env:APPDATA\Claude\claude_desktop_config.json" '{"mcpServers":{"other":{"command":"x"}},"keep":1}'
$env:WRAPLINE_MAYA_WAIT='3'
function Run([string]$lines,[string[]]$more){ [IO.File]::WriteAllText("$root\in.txt",$lines); $o=& cmd /c "powershell -NoProfile -ExecutionPolicy Bypass -File `"$setup`" -KeepDownload $($more -join ' ') < `"$root\in.txt`" 2>&1" | Out-String; $script:code=$LASTEXITCODE; return $o }
function Alive($p){ @(Get-Process | Where-Object { $_.Path -eq $p }) }
function Up(){ foreach($p in $H,$C,$G,$M,$X){ if(-not (Alive $p)){ Start-Process $p } }; Start-Sleep 3 }
function Down(){ foreach($p in $H,$C,$G,$M,$X){ Alive $p | Stop-Process -Force }; Start-Sleep 1 }
function Tail($o){ Write-Host ($o -split "`r?`n" | Where-Object { $_ -match 'Open right|Closed|Still open|Opened|not running|Left open|finished|wrong|Could not|Maya:' } | Out-String) }

Write-Host '--- 1 first install, nothing open'
$o=Run "`n`n`n" @(); Tail $o
Check 'says nothing is running' ($o -match 'are not running'); Check 'setup finished' ($o -match 'Setup finished'); Check 'plug-in in Maya' (Test-Path "$([Environment]::GetFolderPath('MyDocuments'))\maya\2023\plug-ins\claude_bridge.py"); Check 'extension in Claude' (Test-Path "$env:APPDATA\Claude\Claude Extensions\maya-bridge\manifest.json")
$cfg=Get-Content "$env:APPDATA\Claude\claude_desktop_config.json" -Raw|ConvertFrom-Json; Check 'other Claude settings kept' ($cfg.keep -eq 1 -and $cfg.mcpServers.other.command -eq 'x')

Write-Host '--- 2 update, all open, Maya refuses once'
$env:FAKE_MAYA='second'; Up; $old=(Alive $C).Id; $g0=(Alive $G).Id; Check 'stand-ins are running' ((Alive $C) -and (Alive $G) -and (Alive $M))
$o=Run "1`n`n`n`n`n" @(); Tail $o
Check 'names what is open' ($o -match 'Open right now: Maya' -or $o -match 'Open right now: .*Maya'); Check 'Maya closed after second ask' (-not (Alive $M)); Check 'old Claude really ended' (-not (Get-Process -Id $old -ErrorAction SilentlyContinue)); Check 'old ChatGPT really ended' (-not (Get-Process -Id $g0 -ErrorAction SilentlyContinue))
Check 'Claude opened again' ([bool](Alive $C)); Check 'ChatGPT opened again' ([bool](Alive $G)); Check 'says Opened again' ($o -match 'Opened again: Claude and ChatGPT'); Check 'helper closed and not started by itself' (-not (Alive $H)); Check 'other claude.exe untouched' ([bool](Alive $X)); Check 'update finished' ($o -match 'Update finished')

Write-Host '--- 3 repair, Maya never closes'
Down; $env:FAKE_MAYA='never'; Up; $m0=(Alive $M).Id; $c0=(Alive $C).Id
$o=Run "2`n`ns`n`n`n" @(); Tail $o
Check 'Maya NOT forced' ((Alive $M).Id -eq $m0); Check 'says Maya still open' ($o -match 'Still open: Maya'); Check 'Claude ended' (-not (Get-Process -Id $c0 -ErrorAction SilentlyContinue)); Check 'does not claim Maya closed' ($o -notmatch 'Closed: Maya'); Check 'repair finished' ($o -match 'Repair finished')
Check 'plug-in back after repair' (Test-Path "$([Environment]::GetFolderPath('MyDocuments'))\maya\2023\plug-ins\claude_bridge.py")

Write-Host '--- 4 leave them open'
Down; Up; $c0=(Alive $C).Id
$o=Run "1`ns`n`n" @(); Tail $o
Check 'nothing closed after S' (((Alive $C).Id -eq $c0) -and (Alive $M) -and (Alive $G)); Check 'tells to quit Claude' ($o -match 'quit Claude completely')

Write-Host '--- 5 cancel, then through the start file'
Down; $o=Run "3`n" @(); Check 'cancel changes nothing' ($o -match 'Cancelled')
$env:FAKE_MAYA='second'; Up; $c0=(Alive $C).Id; [IO.File]::WriteAllText("$root\in.txt","1`r`n`r`n`r`n`r`n`r`n`r`n")
$o=& cmd /c "`"$app\1_START_HERE_Windows.bat`" < `"$root\in.txt`" 2>&1" | Out-String; Tail $o
Check 'start file: update finished' ($o -match 'Update finished'); Check 'start file: old Claude ended' (-not (Get-Process -Id $c0 -ErrorAction SilentlyContinue)); Down
Write-Host '--- 6 the installed server answers'
$o=& "$inst\node\node.exe" "$root\qc\ask.js" "$inst\server\index.js"; Write-Host $o; Check 'server lists its tools' ($o -match 'tools 37'); Check 'craft page readable' ($o -match 'modeling true')
Write-Host '--- 7 remove'
$o=Run "`n`n`n" @('-Remove','-LeaveAppsOpen'); Tail $o; Check 'plug-in removed' (-not (Test-Path "$([Environment]::GetFolderPath('MyDocuments'))\maya\2023\plug-ins\claude_bridge.py")); Check 'tool folder removed' (-not (Test-Path "$inst\server"))
if($fail){ Write-Host "$fail FAILED"; Write-Host $o; exit 1 } else { Write-Host 'ALL PASSED' }
