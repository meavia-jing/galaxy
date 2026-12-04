' Hidden launcher for the expired-order closer.
' Called once a minute by the Task Scheduler task "ShopCloseExpiredOrders".
' Running "cmd /c ..." directly makes Windows pop a console window every minute,
' so we wrap it with WScript.Shell.Run(cmd, 0, True): 0 = hidden window.
'
' 与 scripts/consume-notifications-hidden.vbs 同一手法，只换成关闭超时订单。
Option Explicit

Dim fso, shell, scriptPath, root, cmd
Set fso = CreateObject("Scripting.FileSystemObject")
Set shell = CreateObject("WScript.Shell")

scriptPath = WScript.ScriptFullName
' This script lives in <root>\scripts\, so two levels up is the project root.
root = fso.GetParentFolderName(fso.GetParentFolderName(scriptPath))

cmd = "cmd /c cd /d """ & root & "\backend""" _
    & " && set PYTHONIOENCODING=utf-8" _
    & " && """ & root & "\.venv\Scripts\python.exe"" manage.py close_expired_orders" _
    & " >> """ & root & "\docs\testing\reports\scheduler-close-expired.log"" 2>&1"

' True = wait for the child to finish so the task records the real run time.
shell.Run cmd, 0, True
