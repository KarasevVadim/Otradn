' Skrytyy zapusk promoposta (zadacha OtradnoeNewsReferral).
' Okno cmd ne pokazyvaetsya: stil zapuska 0 = skrytyy.
' Put berem iz raspolozheniya etogo skripta — kirillica v kode ne nuzhna.
Set fso = CreateObject("Scripting.FileSystemObject")
baseDir = fso.GetParentFolderName(fso.GetParentFolderName(WScript.ScriptFullName))  # koren (vbs v launcher)
Set shell = CreateObject("WScript.Shell")
shell.Run "%comspec% /c """ & baseDir & "\.venv\Scripts\python.exe"" """ & baseDir & "\scripts\referral_post.py"" >> """ & baseDir & "\logs\referral.log"" 2>&1", 0, False
