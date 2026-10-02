' Launch the TOF-SIMS Studio web UI: starts the local server hidden
' (pythonw, no console window) and opens the default browser. Stop the
' server with the power button in the web UI top bar.
Set shell = CreateObject("WScript.Shell")
Set fso = CreateObject("Scripting.FileSystemObject")
Set processEnvironment = shell.Environment("PROCESS")

projectRoot = fso.GetParentFolderName(WScript.ScriptFullName)
' pythonw = no console window at all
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
processEnvironment("TOF_SIMS_STUDIO_PROJECT_ROOT") = projectRoot

existingPythonPath = processEnvironment("PYTHONPATH")
If Len(existingPythonPath) > 0 Then
    processEnvironment("PYTHONPATH") = projectRoot & ";" & existingPythonPath
Else
    processEnvironment("PYTHONPATH") = projectRoot
End If

' The Python launcher validates server identity, waits for readiness, and opens
' http://127.0.0.1:8765/ exactly once. Startup failures have a diagnostic dialog.
shell.Run """" & pythonExe & """ -m tof_sims_studio.web_launcher --port 8765", 0, False
