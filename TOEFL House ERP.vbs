Option Explicit
' Double-click this file to open the Windows GUI without a terminal.
Dim shell, fs, root, gui, command
Set shell = CreateObject("WScript.Shell")
Set fs = CreateObject("Scripting.FileSystemObject")
root = fs.GetParentFolderName(WScript.ScriptFullName)
gui = fs.BuildPath(root, "product\windows\TOEFL House ERP.ps1")
If Not fs.FileExists(gui) Then
    MsgBox "This TOEFL House ERP package is incomplete. Contact support.", vbCritical, "TOEFL House ERP"
    WScript.Quit 1
End If
command = "powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -WindowStyle Hidden -File """ & gui & """"
' Existing desktop links have no arguments. Daily access is their default.
' Setup launches the management script directly, never via the daily path.
If WScript.Arguments.Count = 0 Then
    command = command & " -DailyOpen"
ElseIf WScript.Arguments.Count = 1 Then
    If WScript.Arguments(0) <> "--manage" Then WScript.Quit 2
    command = command & " -Management"
Else
    WScript.Quit 2
End If
shell.Run command, 0, False
