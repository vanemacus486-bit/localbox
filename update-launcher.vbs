' Bridge updater launcher: runs update.ps1 in a FULLY HIDDEN window (no console flash).
' Forward any arguments (e.g. -Dry) to update.ps1 -- that is what makes it testable
' WITHOUT accidentally running the real crawl (learned the hard way: a bare test run
' of this launcher started a real update).
'
' Why a VBS instead of pwsh -WindowStyle Hidden: when the update is started from the
' browser button, Windows first spawns a console host for the command -- -WindowStyle
' cannot hide that outer shell, so you still see it flash. WScript.Shell.Run(..., 0, ...)
' creates the process with a hidden window from the very start.
'
' update.ps1 shows its own message box on failure (a hidden run must not fail silently).
' Log: douyin_data\update.log
' ASCII ONLY on purpose -- wscript reads .vbs as ANSI (GBK here), so UTF-8 comments
' and messages would turn into garbage.
Option Explicit
Dim sh, fso, base, ps1, args, i, uri, py, srv
Set sh = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
base = fso.GetParentFolderName(WScript.ScriptFullName)
ps1 = base & "\update.ps1"
' --- tiktokbridge:play -- start the on-demand direct-link resolver instead of an update ---
' The page fires this URI right before it plays a video, so the resolver is only alive
' while it is actually being used (it exits by itself after being idle). No new protocol
' key is registered on purpose: same scheme, so the browser does not ask again.
uri = ""
If WScript.Arguments.Count > 0 Then uri = LCase(WScript.Arguments(0))
If Left(uri, 13) = "tiktokbridge:" Then
  If WScript.Arguments.Count <> 1 Then WScript.Quit 2
  Select Case uri
    Case "tiktokbridge:full", "tiktokbridge:play", "tiktokbridge:rebuild", "tiktokbridge:update"
    Case Else
      WScript.Quit 2
  End Select
Else
  For i = 0 To WScript.Arguments.Count - 1
    Select Case LCase(WScript.Arguments(i))
      Case "-dry", "-open", "-full"
      Case Else
        WScript.Quit 2
    End Select
  Next
End If
If uri = "tiktokbridge:full" Then
  ' Full re-scan of favorites (--full --prune): keeps the local library in sync with the
  ' account, so favorites removed on the phone drop out of it too. Likes stay incremental.
  sh.CurrentDirectory = base
  sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & ps1 & """ -Full", 0, False
  WScript.Quit 0
End If
If uri = "tiktokbridge:play" Then
  py = base & "\venv\Scripts\pythonw.exe"
  srv = base & "\play_resolve.py"
  If fso.FileExists(py) And fso.FileExists(srv) Then
    sh.CurrentDirectory = base
    sh.Run """" & py & """ """ & srv & """ --serve", 0, False
  End If
  WScript.Quit 0
End If
' --- tiktokbridge:rebuild -- rewrite Bridge.html only (no crawl) ---
' Fired by the page after "move out" of a wrongly-categorised card: douyin_lib.py re-reads
' douyin_data\exclude.json and drops those ids from the category pool, then bumps stamp.png
' so the open page reloads by itself.
If uri = "tiktokbridge:rebuild" Then
  py = base & "\venv\Scripts\pythonw.exe"
  srv = base & "\douyin_lib.py"
  If fso.FileExists(py) And fso.FileExists(srv) Then
    sh.CurrentDirectory = base
    sh.Run """" & py & """ """ & srv & """", 0, False
  End If
  WScript.Quit 0
End If
If Not fso.FileExists(ps1) Then
  MsgBox "update.ps1 not found next to this script:" & vbCrLf & ps1, 16, "Bridge"
  WScript.Quit 1
End If
args = ""
If uri <> "tiktokbridge:update" Then
  For i = 0 To WScript.Arguments.Count - 1
    args = args & " " & WScript.Arguments(i)
  Next
End If
sh.CurrentDirectory = base
sh.Run "powershell.exe -NoProfile -ExecutionPolicy Bypass -File """ & ps1 & """" & args, 0, False
