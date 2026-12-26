' Auto-start the local model monitor at logon (fully hidden).
' Delete this file to disable.
'
' Why pythonw.exe instead of a .bat:
'   A .bat always spawns a cmd.exe console window - it flashes and can
'   persist in the taskbar. pythonw.exe is the windowless python launcher:
'   no console at all. The monitor creates its own hidden Tk root and the
'   pystray icon, so it does not need a console.
'
'   If pythonw.exe is missing we fall back to python.exe with window
'   style 0 (hidden console).
'
' Where is the app? This file lives in the Startup folder, so its own
' location tells us nothing. deploy.bat writes the app root next to this
' script as app_root.txt -- we read that instead of hardcoding a path,
' so the same script works on any machine and any directory.
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
BS = Chr(92)

' Locate ourselves, then read app_root.txt from the same folder.
here = fso.GetParentFolderName(WScript.ScriptFullName)
appRoot = ""

If fso.FileExists(here & BS & "app_root.txt") Then
  Set f = fso.OpenTextFile(here & BS & "app_root.txt", 1)
  appRoot = Trim(f.ReadLine)
  f.Close
End If

If appRoot = "" Then
  ' Not deployed yet - nothing to start.
  WScript.Quit 0
End If

PYW = appRoot & BS & ".venv" & BS & "Scripts" & BS & "pythonw.exe"
PY  = appRoot & BS & ".venv" & BS & "Scripts" & BS & "python.exe"
MON = appRoot & BS & "src" & BS & "monitor.py"
sh.CurrentDirectory = appRoot

If fso.FileExists(PYW) Then
  sh.Run """" & PYW & """ """ & MON & """", 0, False
ElseIf fso.FileExists(PY) Then
  sh.Run """" & PY & """ """ & MON & """", 0, False
End If
