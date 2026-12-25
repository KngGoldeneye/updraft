; One click: installs for the current user only, so no administrator rights are needed.
Target amd64-unicode
!include "MUI2.nsh"
!include "x64.nsh"
!include "WinVer.nsh"
Name "Updraft"
OutFile "${OUT}"
Icon "${ICON}"
UninstallIcon "${ICON}"
RequestExecutionLevel user
!ifdef FAST      ; for trying things out: much quicker to build, much larger
  SetCompressor zlib
!else
  SetCompressor /SOLID lzma
!endif
InstallDir "$LOCALAPPDATA\Updraft\app"
AutoCloseWindow true
ShowInstDetails nevershow
BrandingText "Updraft 0.5.0"
VIProductVersion "0.5.0.0"
VIAddVersionKey ProductName "Updraft"
VIAddVersionKey FileDescription "Updraft installer"
VIAddVersionKey FileVersion "0.5.0"
VIAddVersionKey LegalCopyright "MIT License"
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\Updraft"
!define RUN '"$INSTDIR\python\pythonw.exe" -m updraft.launch'
!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!macro CheckClosed UN
Function ${UN}CheckClosed
  retry:
  IfFileExists "$INSTDIR\python\pythonw.exe" 0 ok
  ClearErrors
  FileOpen $0 "$INSTDIR\python\pythonw.exe" a      ; fails while the program is running
  IfErrors 0 closed
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Updraft is open. Please quit it, then choose Retry." /SD IDCANCEL IDRETRY retry
  SetErrorLevel 1
  Quit
  closed:
  FileClose $0
  ok:
FunctionEnd
!macroend
!insertmacro CheckClosed ""
!insertmacro CheckClosed "un."

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
  ${OrIfNot} ${AtLeastBuild} 17763
    MessageBox MB_ICONSTOP "Updraft needs 64-bit Windows 10 (version 1809) or later." /SD IDOK
    SetErrorLevel 1
    Quit
  ${EndIf}
  StrCpy $INSTDIR "$LOCALAPPDATA\Updraft\app"      ; fixed, so that uninstalling can never remove anything else
  Call CheckClosed
FunctionEnd

Section
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\engine"
  RMDir /r "$INSTDIR\engine-safe"
  Delete "$LOCALAPPDATA\Updraft\use-safe-engine"
  SetOutPath "$INSTDIR"
  File /r "${APP}/*"
  SetOutPath "$INSTDIR\python"      ; the working folder of the shortcuts
  CreateShortcut "$DESKTOP\Updraft.lnk" "$INSTDIR\python\pythonw.exe" "-m updraft.launch" "$INSTDIR\updraft.ico"
  CreateDirectory "$SMPROGRAMS\Updraft"
  CreateShortcut "$SMPROGRAMS\Updraft\Updraft.lnk" "$INSTDIR\python\pythonw.exe" "-m updraft.launch" "$INSTDIR\updraft.ico"
  Delete "$SMPROGRAMS\Updraft\Updraft with voice.lnk"      ; from 0.2: voice is now a button in the bar
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  WriteRegStr HKCU "${KEY}" "DisplayName" "Updraft"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "0.5.0"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\updraft.ico"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
  IfSilent +2
  Exec '${RUN}'
SectionEnd

Function un.onInit
  Call un.CheckClosed
FunctionEnd

Section "Uninstall"
  Delete "$DESKTOP\Updraft.lnk"
  RMDir /r "$SMPROGRAMS\Updraft"
  RMDir /r "$LOCALAPPDATA\Updraft\app"
  RMDir /r "$LOCALAPPDATA\Updraft\models"
  Delete "$LOCALAPPDATA\Updraft\*.log"
  Delete "$LOCALAPPDATA\Updraft\use-safe-engine"
  Delete "$LOCALAPPDATA\Updraft\settings.json"
  Delete "$LOCALAPPDATA\Updraft\groq.key"
  Delete "$LOCALAPPDATA\Updraft\running.lock"
  RMDir "$LOCALAPPDATA\Updraft"
  DeleteRegKey HKCU "${KEY}"
SectionEnd
