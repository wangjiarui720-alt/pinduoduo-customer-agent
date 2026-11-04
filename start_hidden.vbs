Set WshShell = CreateObject("WScript.Shell")
Set Fso = CreateObject("Scripting.FileSystemObject")
Root = Fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.CurrentDirectory = Root
WshShell.Environment("PROCESS")("PYTHONUTF8") = "1"
WshShell.Environment("PROCESS")("PDD_TITAN_REGISTER_SHOPS") = "*"
WshShell.Run """" & Root & "\.venv\Scripts\pythonw.exe"" """ & Root & "\app.py""", 0, False
