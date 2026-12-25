Set fso = CreateObject("Scripting.FileSystemObject")
scriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
pluginRoot = fso.GetParentFolderName(scriptDir)
petScript = pluginRoot & "\sidecars\pet-companion\pet_app.py"
Set shell = CreateObject("WScript.Shell")
shell.Run "pythonw """ & petScript & """", 0, False
