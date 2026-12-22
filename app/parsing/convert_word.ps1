param([Parameter(Mandatory=$true)][string]$Source, [Parameter(Mandatory=$true)][string]$Destination)
$ErrorActionPreference = 'Stop'
$word = $null
$doc = $null
$ownsWord = $false
$previousAutomationSecurity = $null
$securityChanged = $false
$existingOfficeIds = @((Get-Process -Name WINWORD,wps -ErrorAction SilentlyContinue).Id)
try {
    # A COM ProgID can attach to an existing WPS singleton. Identify the
    # application's process before changing UI settings or calling Quit.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class DocConversionWindow {
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);
}
'@
    $word = New-Object -ComObject Word.Application
    [uint32]$officeProcessId = 0
    try {
        [void][DocConversionWindow]::GetWindowThreadProcessId([IntPtr]([long]$word.Hwnd), [ref]$officeProcessId)
        $ownsWord = ($officeProcessId -ne 0 -and $existingOfficeIds -notcontains $officeProcessId)
    } catch { $ownsWord = $false }
    if ($word.Documents.Count -ne 0) { throw 'DOC_COM_INSTANCE_HAS_OPEN_DOCUMENTS' }
    if (-not $ownsWord -and $word.Visible) { throw 'DOC_COM_INSTANCE_IS_VISIBLE' }
    if ($ownsWord) {
        $word.Visible = $false
        $word.DisplayAlerts = 0
    }
    # WPS may not expose an HWND. An already hidden empty instance can still
    # convert our copy, but its global settings and lifetime remain untouched.
    $previousAutomationSecurity = $word.AutomationSecurity
    $word.AutomationSecurity = 3
    $securityChanged = $true
    $doc = $word.Documents.Open($Source, $false, $true)
    $doc.SaveAs2($Destination, 16)
    Write-Output 'CONVERTED'
} catch {
    # Avoid native stack traces, private file paths, and locale-dependent bytes.
    [Console]::Error.WriteLine('DOC_CONVERSION_FAILED')
    exit 1
} finally {
    if ($doc) { try { $doc.Close(0) } catch {}; [void][Runtime.InteropServices.Marshal]::ReleaseComObject($doc) }
    if ($word) {
        if ($securityChanged) { try { $word.AutomationSecurity = $previousAutomationSecurity } catch {} }
        if ($ownsWord) { try { if ($word.Documents.Count -eq 0) { $word.Quit() } } catch {} }
        [void][Runtime.InteropServices.Marshal]::ReleaseComObject($word)
    }
}
