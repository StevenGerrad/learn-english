' learn-english silent background launcher (pure ASCII for Windows wscript.exe)
Option Explicit

Dim fso, shell, projectRoot, pythonwPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

projectRoot = fso.GetParentFolderName(WScript.ScriptFullName)
pythonwPath = fso.BuildPath(projectRoot, ".venv\Scripts\pythonw.exe")

If Not fso.FileExists(pythonwPath) Then
    MsgBox "Python virtual environment not found:" & vbCrLf & pythonwPath & vbCrLf & vbCrLf & _
           "Please create .venv and install dependencies per README.md first.", _
           vbExclamation, "learn-english"
    WScript.Quit 1
End If

shell.CurrentDirectory = projectRoot
cmd = """" & pythonwPath & """ -m backend.main --app-id learn-english"
shell.Run cmd, 0, False
