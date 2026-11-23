@echo off
rem รายงาน + ประกอบ .qgz
cd /d C:\Users\nutta\Desktop\Qgis\projects\03_bangkok
call scripts\qpy.bat scripts\13_report_outputs.py
findstr /C:"13_REPORT DONE" output\_13.log || goto :fail
call scripts\qpy.bat scripts\build_project.py
findstr /C:"SAVED" output\_build.log || goto :fail
echo CHAIN_DONE> output\_chain.done
exit /b 0
:fail
echo CHAIN_FAILED> output\_chain.done
exit /b 1
