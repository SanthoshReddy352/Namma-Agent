# Phase 26.5: hosts the UI Automation worker (uia_native.cs). Started by core/uia_native.py as
#   powershell -NoProfile -NonInteractive -ExecutionPolicy Bypass -File uia_host.ps1 <path to uia_native.cs>
# It compiles the worker, prints one "ready" JSON line, then answers one JSON line per request.
# Phase 26.6: the same host runs Doom's watch on the user (user_watch.cs, Entry NammaWatch.Watcher).
param([Parameter(Mandatory = $true)][string]$Source, [string]$Entry = 'NammaUia.Worker')
$ErrorActionPreference = 'Stop'
try {
  Add-Type -Path $Source -ReferencedAssemblies 'System.Web.Extensions'
} catch {
  $msg = ([string]$_).Replace('\', '\\').Replace('"', "'") -replace '[\r\n]+', ' '
  [Console]::Out.WriteLine('{"ok":false,"fatal":true,"error":"' + $msg.Substring(0, [Math]::Min(300, $msg.Length)) + '"}')
  exit 1
}
([type]$Entry)::Serve()
