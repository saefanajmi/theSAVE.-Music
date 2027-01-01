@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem ======================================================================
rem  theSAVE. Music : build Windows (portable dan installer)
rem  Publisher : Saef Media Publication
rem
rem  Pemakaian : build_windows.bat [--portable] [--installer] [--both] [--skip-tests] [--clean] [--reuse-build] [--no-pause]
rem              --reuse-build : pakai hasil PyInstaller di folder dist bila sudah ada (lewati langkah 5)
rem
rem  Hasil     : release\theSAVE-Setup-VERSI.exe      untuk Installer
rem              release\theSAVE-Portable-VERSI.zip   untuk Portable
rem              Tanpa pilihan mode, muncul menu.
rem
rem  Syarat    : Python 3.10+ (python.org, centang "Add to PATH"), koneksi internet untuk pip.
rem              Installer butuh Inno Setup 6.7+ (https://jrsoftware.org/isinfo.php); tanpa itu build dianggap gagal.
rem
rem  Tanda tangan kode (opsional, butuh sertifikat code-signing sendiri + signtool dari Windows SDK):
rem              set SIGN_PFX=C:\jalur\sertifikat.pfx
rem              set SIGN_PASSWORD=kata-sandi
rem ======================================================================

set "APP_NAME=theSAVE"
set "SKIP_TESTS=0"
set "MODE="
set "DO_CLEAN=0"
set "REUSE_BUILD=0"
set "PAUSE_AT_END=0"
set "EXIT_CODE=0"
set "ERR_MSG="
echo %cmdcmdline% | findstr /i /c:"%~nx0" >nul 2>nul && set "PAUSE_AT_END=1"

:parse
if "%~1"=="" goto :parsed
if /i "%~1"=="--portable"     set "MODE=1"
if /i "%~1"=="--installer"    set "MODE=2"
if /i "%~1"=="--both"         set "MODE=3"
if /i "%~1"=="--skip-tests"   set "SKIP_TESTS=1"
if /i "%~1"=="--clean"        set "DO_CLEAN=1"
if /i "%~1"=="--reuse-build"  set "REUSE_BUILD=1"
if /i "%~1"=="--no-pause"     set "PAUSE_AT_END=0"
shift
goto :parse
:parsed

title Build theSAVE Music
if defined MODE goto :mode_ok
:menu
echo.
echo  ==================================================
echo    theSAVE. Music - Build Windows
echo  ==================================================
echo    [1] Portable
echo    [2] Installer
echo    [3] Keduanya
echo    [0] Batal
echo.
set "MODE="
set /p "MODE=Pilih mode build: "
if "%MODE%"=="0" goto :cancel
if "%MODE%"=="1" goto :mode_ok
if "%MODE%"=="2" goto :mode_ok
if "%MODE%"=="3" goto :mode_ok
echo Pilihan tidak dikenal. Ketik 1, 2, 3, atau 0.
goto :menu
:mode_ok

rem ---------- 1. Python ----------
set "PY="
py -3 -c "import sys" >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    python -c "import sys" >nul 2>nul
    if not errorlevel 1 set "PY=python"
)
if not defined PY (
    set "ERR_MSG=Python 3 tidak ditemukan. Pasang dari python.org dan centang Add Python to PATH."
    goto :fail
)
%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)"
if errorlevel 1 (
    set "ERR_MSG=Dibutuhkan Python 3.10 atau lebih baru."
    goto :fail
)

rem ---------- 2. Bersihkan (opsional) ----------
if "%DO_CLEAN%"=="1" (
    echo [1/7] Membersihkan build lama...
    if exist build rmdir /s /q build
    if exist dist rmdir /s /q dist
    if exist release rmdir /s /q release
)

rem ---------- 3. Virtualenv + dependensi ----------
echo [2/7] Menyiapkan lingkungan build (.venv-build)...
set "VENV=%CD%\.venv-build"
if not exist "%VENV%\Scripts\python.exe" (
    %PY% -m venv "%VENV%"
    if errorlevel 1 (
        set "ERR_MSG=Gagal membuat virtualenv."
        goto :fail
    )
)
set "VPY=%VENV%\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip >nul 2>nul
"%VPY%" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
    set "ERR_MSG=Gagal memasang dependensi (cek koneksi internet)."
    goto :fail
)
rem winsdk (kontrol media Windows) opsional: kegagalannya tidak menghentikan build.
set "WINSDK_ARGS="
"%VPY%" -m pip install -r requirements-optional.txt >nul 2>nul
"%VPY%" -c "import winsdk" >nul 2>nul && set "WINSDK_ARGS=--collect-all winsdk"
if defined WINSDK_ARGS (
    echo      winsdk terpasang: kontrol media Windows ikut dibundel.
) else (
    echo      winsdk tidak terpasang: kontrol media Windows nonaktif ^(aplikasi tetap jalan^).
)

rem ---------- 4. Uji cepat ----------
if "%SKIP_TESTS%"=="1" goto :tests_done
echo [3/7] Menjalankan uji...
"%VPY%" tests\run_tests.py
if errorlevel 1 (
    echo [PERINGATAN] Ada uji yang gagal; build tetap dilanjutkan. Gunakan --skip-tests untuk melewati uji.
)
:tests_done

rem ---------- 5. Versi, ikon, informasi versi ----------
echo [4/7] Menyiapkan versi dan ikon...
"%VPY%" tools\build_info.py version > "%TEMP%\thesave_ver.txt"
set /p APP_VERSION=<"%TEMP%\thesave_ver.txt"
"%VPY%" tools\build_info.py numeric > "%TEMP%\thesave_vernum.txt"
set /p APP_VER_NUM=<"%TEMP%\thesave_vernum.txt"
if not defined APP_VERSION (
    set "ERR_MSG=Gagal membaca versi aplikasi."
    goto :fail
)
echo      Versi: %APP_VERSION%  ^(%APP_VER_NUM%^)

if not exist "assets\theSAVE.ico" (
    "%VPY%" tools\make_icon.py "assets\theSAVE.ico"
    if errorlevel 1 (
        set "ERR_MSG=Gagal membuat ikon. Letakkan ikon Anda sendiri di assets\theSAVE.ico lalu ulangi."
        goto :fail
    )
)
"%VPY%" tools\build_info.py versionfile "build\version_info.txt"
if errorlevel 1 (
    set "ERR_MSG=Gagal membuat berkas informasi versi."
    goto :fail
)

rem ---------- 6. PyInstaller ----------
if "%REUSE_BUILD%"=="1" if exist "dist\%APP_NAME%\%APP_NAME%.exe" (
    echo [5/7] Memakai hasil PyInstaller yang sudah ada ^(--reuse-build^).
    goto :pyi_done
)
echo [5/7] Membangun aplikasi dengan PyInstaller (beberapa menit)...
"%VPY%" -m PyInstaller --noconfirm --clean --windowed --name %APP_NAME% ^
    --icon "%CD%\assets\theSAVE.ico" ^
    --version-file "%CD%\build\version_info.txt" ^
    --collect-submodules thesave ^
    --add-data "%CD%\thesave\release_notes.json;thesave" ^
    %WINSDK_ARGS% ^
    --distpath "%CD%\dist" --workpath "%CD%\build\pyi" --specpath "%CD%\build" ^
    "%CD%\thesave_music.py"
if errorlevel 1 (
    set "ERR_MSG=PyInstaller gagal."
    goto :fail
)
if not exist "dist\%APP_NAME%\%APP_NAME%.exe" (
    set "ERR_MSG=dist\%APP_NAME%\%APP_NAME%.exe tidak ditemukan setelah build."
    goto :fail
)
call :sign "%CD%\dist\%APP_NAME%\%APP_NAME%.exe"
:pyi_done
copy /y LICENSE "dist\%APP_NAME%\" >nul
copy /y THIRD_PARTY_NOTICES.md "dist\%APP_NAME%\" >nul

if not exist release mkdir release

rem ---------- 7a. Portable ----------
if "%MODE%"=="2" goto :portable_done
echo [6/7] Membuat versi portable...
if exist "build\portable" rmdir /s /q "build\portable"
xcopy "dist\%APP_NAME%" "build\portable\%APP_NAME%\" /e /i /q /y >nul
if errorlevel 1 (
    set "ERR_MSG=Gagal menyalin berkas untuk versi portable."
    goto :fail
)
echo portable> "build\portable\%APP_NAME%\portable.flag"
powershell -NoProfile -Command "$ErrorActionPreference='Stop'; Compress-Archive -Path 'build\portable\%APP_NAME%' -DestinationPath 'release\%APP_NAME%-Portable-%APP_VERSION%.zip' -Force"
if errorlevel 1 (
    set "ERR_MSG=Gagal membuat zip portable."
    goto :fail
)
:portable_done
if "%MODE%"=="1" goto :done

rem ---------- 7b. Installer ----------
echo [6/7] Membuat installer (Inno Setup)...
set "ISCC="
if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if exist "%LocalAppData%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LocalAppData%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC where ISCC >nul 2>nul && set "ISCC=ISCC"
if not defined ISCC (
    set "ERR_MSG=Inno Setup 6 tidak ditemukan. Pasang dari https://jrsoftware.org/isinfo.php lalu ulangi."
    goto :fail
)
"%ISCC%" /Qp "/DAppVersion=%APP_VERSION%" "/DAppVersionNumeric=%APP_VER_NUM%" "%CD%\installer\theSAVE.iss"
if errorlevel 1 (
    set "ERR_MSG=Inno Setup gagal mengompilasi installer."
    goto :fail
)
if not exist "release\%APP_NAME%-Setup-%APP_VERSION%.exe" (
    set "ERR_MSG=release\%APP_NAME%-Setup-%APP_VERSION%.exe tidak ditemukan setelah kompilasi installer."
    goto :fail
)
call :sign "%CD%\release\%APP_NAME%-Setup-%APP_VERSION%.exe"

:done
echo.
echo [7/7] Selesai. Hasil di folder release:
if not "%MODE%"=="1" echo      release\%APP_NAME%-Setup-%APP_VERSION%.exe
if not "%MODE%"=="2" echo      release\%APP_NAME%-Portable-%APP_VERSION%.zip
if not defined SIGN_PFX echo.
if not defined SIGN_PFX echo Catatan: berkas belum ditandatangani secara digital ^(Windows SmartScreen bisa menampilkan "Publisher tidak dikenal"^).
goto :finish

:sign
if not defined SIGN_PFX exit /b 0
where signtool >nul 2>nul
if errorlevel 1 (
    echo [PERINGATAN] signtool tidak ditemukan ^(pasang Windows SDK^); penandatanganan dilewati: %~1
    exit /b 0
)
signtool sign /f "%SIGN_PFX%" /p "%SIGN_PASSWORD%" /fd SHA256 /tr http://timestamp.digicert.com /td SHA256 /d "theSAVE" "%~1"
if errorlevel 1 echo [PERINGATAN] Penandatanganan gagal: %~1
exit /b 0

:cancel
echo Build dibatalkan.
goto :finish

:fail
echo.
echo [GAGAL] %ERR_MSG%
set "EXIT_CODE=1"

:finish
echo.
if "%PAUSE_AT_END%"=="1" pause
endlocal & exit /b %EXIT_CODE%
