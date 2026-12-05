# Fill and submit a native Windows file dialog without taking the foreground.
#
# Why: WebView2's <input type=file> opens a real #32770 dialog. UIA ValuePattern
# does not work on its filename field, so every driver falls back to typing with
# SendInput — which needs the dialog in front and steals the user's window for a
# second or two. The dialog is a plain Win32 control though: WM_SETTEXT into its
# Edit, then WM_COMMAND(IDOK). Both are posted, so the window never activates.
#
# Measured 2026-12-05 on zhifan-desktop: filename landed, dialog closed,
# foreground seconds = 0.
#
# Usage: pwsh -NoProfile -File win-dialog-open.ps1 -Path 'D:\temp\material.md'
param([Parameter(Mandatory = $true)][string]$Path)

# The console codepage is GBK on a Chinese Windows; speak UTF-8 so the caller can read it.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -Namespace Win32 -Name Dlg -MemberDefinition @'
[DllImport("user32.dll", CharSet=CharSet.Unicode)]
public static extern IntPtr FindWindowEx(IntPtr parent, IntPtr after, string cls, string title);
[DllImport("user32.dll", CharSet=CharSet.Unicode)]
public static extern IntPtr SendMessage(IntPtr h, uint msg, IntPtr w, string l);
[DllImport("user32.dll")]
public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
[DllImport("user32.dll", CharSet=CharSet.Unicode)]
public static extern int GetClassName(IntPtr h, System.Text.StringBuilder s, int max);
[DllImport("user32.dll", CharSet=CharSet.Unicode)]
public static extern int GetWindowText(IntPtr h, System.Text.StringBuilder s, int max);
public delegate bool EnumProc(System.IntPtr h, System.IntPtr l);
[DllImport("user32.dll")]
public static extern bool EnumWindows(EnumProc cb, System.IntPtr l);
'@

$WM_SETTEXT = 0x000C
$WM_COMMAND = 0x0111
$IDOK = 1

$script:target = [IntPtr]::Zero
$callback = [Win32.Dlg+EnumProc] {
    param($handle, $unused)
    $class = New-Object System.Text.StringBuilder 256
    [void][Win32.Dlg]::GetClassName($handle, $class, 256)
    if ($class.ToString() -ne '#32770') { return $true }
    $title = New-Object System.Text.StringBuilder 256
    [void][Win32.Dlg]::GetWindowText($handle, $title, 256)
    if ($title.ToString() -match '打开|Open') { $script:target = $handle }
    return $true
}
[void][Win32.Dlg]::EnumWindows($callback, [IntPtr]::Zero)

if ($script:target -eq [IntPtr]::Zero) {
    Write-Output 'NO_DIALOG'
    exit 1
}

# The filename field lives under ComboBoxEx32 > ComboBox > Edit in the classic dialog.
$comboEx = [Win32.Dlg]::FindWindowEx($script:target, [IntPtr]::Zero, 'ComboBoxEx32', $null)
$combo = [Win32.Dlg]::FindWindowEx($comboEx, [IntPtr]::Zero, 'ComboBox', $null)
$edit = [Win32.Dlg]::FindWindowEx($combo, [IntPtr]::Zero, 'Edit', $null)
if ($edit -eq [IntPtr]::Zero) {
    Write-Output 'NO_EDIT'
    exit 2
}

[void][Win32.Dlg]::SendMessage($edit, $WM_SETTEXT, [IntPtr]::Zero, $Path)
[void][Win32.Dlg]::PostMessage($script:target, $WM_COMMAND, [IntPtr]$IDOK, [IntPtr]::Zero)
Write-Output 'SUBMITTED'
