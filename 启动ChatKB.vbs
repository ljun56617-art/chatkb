Set WshShell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
projectDir = fso.GetParentFolderName(WScript.ScriptFullName)
WshShell.Run "cmd /c cd /d """ & projectDir & """ && python -m uvicorn server.main:app --host 127.0.0.1 --port 8765", 0, False
WScript.Sleep 2000
WshShell.Run "http://127.0.0.1:8765"
