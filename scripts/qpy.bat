@echo off
setlocal
if not defined BMR_QGIS_HOME set "BMR_QGIS_HOME=C:\Program Files\QGIS 3.44.7"
if not exist "%BMR_QGIS_HOME%\bin\o4w_env.bat" (
    echo QGIS runtime not found. Set BMR_QGIS_HOME to the QGIS installation directory.
    exit /b 1
)
call "%BMR_QGIS_HOME%\bin\o4w_env.bat"
path %OSGEO4W_ROOT%\apps\qgis\bin;%PATH%
set QGIS_PREFIX_PATH=%OSGEO4W_ROOT:\=/%/apps/qgis
set QT_PLUGIN_PATH=%OSGEO4W_ROOT%\apps\qgis\qtplugins;%OSGEO4W_ROOT%\apps\qt5\plugins
set PYTHONPATH=%OSGEO4W_ROOT%\apps\qgis\python;%OSGEO4W_ROOT%\apps\qgis\python\plugins;%PYTHONPATH%
set GDAL_DATA=%OSGEO4W_ROOT%\apps\gdal\share\gdal
set PROJ_LIB=%OSGEO4W_ROOT%\share\proj
python %*
