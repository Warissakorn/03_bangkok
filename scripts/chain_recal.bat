@echo off
rem รอบสอบเทียบใหม่หลังแก้บั๊ก k-fit/snap: 11 -> 08 -> 09 -> 12
cd /d C:\Users\nutta\Desktop\Qgis\projects\03_bangkok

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
