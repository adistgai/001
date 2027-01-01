@echo off
REM Skrot do uruchamiania skryptu na Windows.
REM Uzycie:  run.cmd --init-env --provider tigris
REM          run.cmd --set-keys --provider tigris
REM          run.cmd --check --provider tigris
REM          run.cmd --buckets --provider tigris
REM          run.cmd --src dane --group month --gzip --provider tigris --upload --verify

py "%~dp0scripts\pack-and-upload.py" %*
