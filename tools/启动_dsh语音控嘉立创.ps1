$ErrorActionPreference = 'Stop'
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BridgePy = Join-Path $ScriptDir 'dsh_voice_bridge.py'
py -B -X utf8 $BridgePy --gui @args
