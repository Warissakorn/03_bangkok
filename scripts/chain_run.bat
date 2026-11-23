@echo off
rem chain เฟส D-G: demand -> assignment v1 -> calibrate -> rerun 08/09 -> final
rem ตรวจ success marker ใน log (exit code เชื่อไม่ได้เพราะ teardown segfault)
cd /d C:\Users\nutta\Desktop\Qgis\projects\03_bangkok

call scripts\qpy.bat scripts\06_trip_generation.py
findstr /C:"06_TRIPGEN DONE" output\_06.log || goto :fail
call scripts\qpy.bat scripts\07_od_cost.py
findstr /C:"07_ODCOST DONE" output\_07.log || goto :fail
call scripts\qpy.bat scripts\08_distribution.py
findstr /C:"08_GRAVITY DONE" output\_08.log || goto :fail
call scripts\qpy.bat scripts\09_mode_choice.py
findstr /C:"09_MODECHOICE DONE" output\_09.log || goto :fail
call scripts\qpy.bat scripts\10_assignment.py
findstr /C:"10_ASSIGN v1 WRITTEN" output\_10.log || goto :fail
call scripts\qpy.bat scripts\11_calibrate.py
findstr /C:"11_CALIBRATE WRITTEN" output\_11.log || goto :fail
call scripts\qpy.bat scripts\08_distribution.py
findstr /C:"08_GRAVITY DONE" output\_08.log || goto :fail
call scripts\qpy.bat scripts\09_mode_choice.py
findstr /C:"09_MODECHOICE DONE" output\_09.log || goto :fail
call scripts\qpy.bat scripts\12_final_assignment.py
findstr /C:"10_ASSIGN final WRITTEN" output\_12.log || goto :fail

echo CHAIN_DONE> output\_chain.done
exit /b 0
:fail
echo CHAIN_FAILED> output\_chain.done
exit /b 1
