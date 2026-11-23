@echo off
rem 14 ช่วงเวลา 6 ชุด + rebuild .qgz
cd /d C:\Users\nutta\Desktop\Qgis\projects\03_bangkok
call scripts\qpy.bat scripts\14_time_periods.py
findstr /C:"14_PERIODS WRITTEN" output\_14.log || goto :fail
call scripts\qpy.bat scripts\build_project.py
findstr /C:"SAVED" output\_build.log || goto :fail
echo CHAIN_DONE> output\_chain.done
exit /b 0
:fail
echo CHAIN_FAILED> output\_chain.done
exit /b 1
