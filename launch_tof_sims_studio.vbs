Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set processEnvironment = shell.Environment("PROCESS")

projectRoot = fso.GetParentFolderName(WScript.ScriptFullName)
venvPython = projectRoot & "\.venv\Scripts\pythonw.exe"

If fso.FileExists(venvPython) Then
    pythonExe = venvPython
Else
    MsgBox "TOF-SIMS Studio runtime is missing." & vbCrLf & vbCrLf & _
        "Run this command from the project folder:" & vbCrLf & _
        "powershell -ExecutionPolicy Bypass -File scripts\setup_runtime.ps1", _
        vbCritical, "TOF-SIMS Studio - Runtime Missing"
    WScript.Quit 1
End If

shell.CurrentDirectory = projectRoot
processEnvironment("QT_API") = "pyside6"
processEnvironment("TOF_SIMS_STUDIO_PROJECT_ROOT") = projectRoot

existingPythonPath = processEnvironment("PYTHONPATH")
If Len(existingPythonPath) > 0 Then
    processEnvironment("PYTHONPATH") = projectRoot & ";" & existingPythonPath
Else
    processEnvironment("PYTHONPATH") = projectRoot
End If

shell.Run """" & pythonExe & """ -m tof_sims_studio", 0, False
