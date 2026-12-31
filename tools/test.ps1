$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$out = Join-Path $root 'build\test'
if (Test-Path $out) { Remove-Item -Recurse -Force $out }
New-Item -ItemType Directory -Force -Path $out | Out-Null

$core = @('MiniJson', 'Action', 'ActionParser', 'PromptBuilder', 'AgentClient', 'Fmt', 'RemoteServer', 'CommandRouter', 'SecurityRules', 'VtClient') |
    ForEach-Object { Join-Path $root "app\java\com\phonepilot\agent\$_.java" }
$test = Join-Path $PSScriptRoot 'test\com\phonepilot\agent\TestMain.java'

& javac -encoding UTF-8 -nowarn -d $out @core $test
if ($LASTEXITCODE -ne 0) { throw 'test compile failed' }
& java -cp $out com.phonepilot.agent.TestMain
if ($LASTEXITCODE -ne 0) { throw 'tests failed' }

