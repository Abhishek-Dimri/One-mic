$ErrorActionPreference = "Stop"

$ProjectDir = $PSScriptRoot
$WshShell = New-Object -ComObject WScript.Shell
$DesktopPath = [System.Environment]::GetFolderPath('Desktop')
$ShortcutPath = Join-Path $DesktopPath "OneMic.lnk"

$PythonwCmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
if ($PythonwCmd) {
    $TargetPath = $PythonwCmd.Source
    $Arguments = "`"$ProjectDir\gui.py`""
} else {
    $TargetPath = Join-Path $ProjectDir "OneMic.bat"
    $Arguments = ""
}

$Shortcut = $WshShell.CreateShortcut($ShortcutPath)
$Shortcut.TargetPath = $TargetPath
if ($Arguments) {
    $Shortcut.Arguments = $Arguments
}
$Shortcut.WorkingDirectory = $ProjectDir
$Shortcut.IconLocation = "$ProjectDir\onemic.ico, 0"
$Shortcut.Description = "OneMic Studio - 1-Click Mic & App Audio Sharing"
$Shortcut.Save()

Write-Host "Created Desktop shortcut at: $ShortcutPath"
