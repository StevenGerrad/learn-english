' learn-english 双击无黑框后台启动脚本
' 使用说明：直接双击本文件即可启动桌面划词助手，首次会弹出悬浮卡片提示启动成功。
Option Explicit

Dim fso, shell, projectRoot, pythonwPath, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

projectRoot = fso.GetParentFolderName(WScript.ScriptFullName)
pythonwPath = fso.BuildPath(projectRoot, ".venv\Scripts\pythonw.exe")

If Not fso.FileExists(pythonwPath) Then
    MsgBox "未找到虚拟环境解释器：" & vbCrLf & pythonwPath & vbCrLf & vbCrLf & _
           "请先按 README.md 创建 .venv 并安装依赖后再双击启动。", _
           vbExclamation, "learn-english"
    WScript.Quit 1
End If

shell.CurrentDirectory = projectRoot
cmd = """" & pythonwPath & """ -m backend.main"
' 窗口样式 0 表示完全隐藏控制台窗口，False 表示后台异步拉起不阻塞脚本退出
shell.Run cmd, 0, False
