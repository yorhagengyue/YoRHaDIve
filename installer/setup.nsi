Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "Sections.nsh"

!define PRODUCT "YoRHaDIve"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\YoRHaDIve"
!define HOME "https://github.com/yorhagengyue/YoRHaDIve"
!define MUI_ICON "${BUILD}\orb.ico"
!define MUI_UNICON "${BUILD}\orb.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_PAGE_HEADER_TEXT "安装 YoRHaDIve"
!define MUI_PAGE_HEADER_SUBTEXT "内含 Codex、语音模型和运行环境。安装后使用 ChatGPT 登录。"
!define MUI_COMPONENTSPAGE_TEXT_TOP "仅为当前 Windows 用户安装。开机时只显示桌面开关，助手和麦克风保持关闭。"
!define MUI_COMPONENTSPAGE_TEXT_COMPLIST "选择需要的快捷方式，点击「安装」即可。"

Name "YoRHaDIve"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\YoRHaDIve"
BrandingText "YoRHaDIve  ${VERSION}  /  Windows x64"
ShowInstDetails nevershow
AutoCloseWindow true
!ifdef QUICK
    SetCompress off
!else
    SetCompressor zlib
    ReserveFile /plugin "System.dll"
!endif

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "YoRHaDIve"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "YoRHaDIve Windows Setup"
VIAddVersionKey "LegalCopyright" "YoRHaDIve contributors"

!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将关闭并卸载 YoRHaDIve。保留个人设置和 Codex 登录，不会删除录屏。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro CloseApp
    ${If} ${FileExists} "$INSTDIR\YoRHaDIve.exe"
    ${AndIf} ${FileExists} "$INSTDIR\runtime\pythonw.exe"
    ${AndIf} ${FileExists} "$INSTDIR\localdive\shutdown.py"
        DetailPrint "正在关闭助手和桌面组件…"
        ClearErrors
        ExecWait '"$INSTDIR\runtime\pythonw.exe" -B -X utf8 -m localdive.shutdown' $0
        ${If} ${Errors}
        ${OrIf} $0 != 0
            MessageBox MB_ICONSTOP|MB_OK "无法关闭正在运行的程序。请先退出 YoRHaDIve 和桌面组件，再重试。" /SD IDOK
            SetErrorLevel 2
            Abort
        ${EndIf}
    ${EndIf}
!macroend

Section "YoRHaDIve 主程序与本地语音识别" Main
    SectionIn RO
    SetShellVarContext current
    SetRegView 64
    !insertmacro CloseApp
    SetOutPath "$INSTDIR"
    File /r "${BUILD}\payload\*.*"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateDirectory "$SMPROGRAMS\YoRHaDIve"
    CreateShortCut "$SMPROGRAMS\YoRHaDIve\YoRHaDIve.lnk" "$INSTDIR\YoRHaDIve.exe"
    CreateShortCut "$SMPROGRAMS\YoRHaDIve\YoRHaDIve 桌面组件.lnk" "$INSTDIR\YoRHaDIve.exe" "--widget"
    WriteRegStr HKCU "${REGKEY}" "DisplayName" "YoRHaDIve"
    WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${REGKEY}" "Publisher" "yorhagengyue"
    WriteRegStr HKCU "${REGKEY}" "URLInfoAbout" "${HOME}"
    WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\YoRHaDIve.exe"
    WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${REGKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
    WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
    WriteRegDWORD HKCU "${REGKEY}" "EstimatedSize" ${KIB}
SectionEnd

Section "创建桌面快捷方式" Desktop
    CreateShortCut "$DESKTOP\YoRHaDIve.lnk" "$INSTDIR\YoRHaDIve.exe"
SectionEnd

Section "登录 Windows 时显示桌面组件" Widget
    CreateShortCut "$SMSTARTUP\YoRHaDIve Widget.lnk" "$INSTDIR\YoRHaDIve.exe" "--widget"
SectionEnd

Section -Finish
    ${IfNot} ${SectionIsSelected} ${Desktop}
        Delete "$DESKTOP\YoRHaDIve.lnk"
    ${EndIf}
    ${IfNot} ${SectionIsSelected} ${Widget}
        Delete "$SMSTARTUP\YoRHaDIve Widget.lnk"
    ${EndIf}
SectionEnd

Function .onInit
    SetRegView 64
    SetShellVarContext current
    ${IfNot} ${RunningX64}
        MessageBox MB_OK|MB_ICONSTOP "YoRHaDIve 需要 64 位 Windows。" /SD IDOK
        SetErrorLevel 3
        Abort
    ${EndIf}
    ReadRegStr $0 HKCU "${REGKEY}" "InstallLocation"
    ${If} $0 != ""
    ${AndIf} ${FileExists} "$0\Uninstall.exe"
        StrCpy $INSTDIR $0
        ${IfNot} ${FileExists} "$DESKTOP\YoRHaDIve.lnk"
            !insertmacro UnselectSection ${Desktop}
        ${EndIf}
        ${IfNot} ${FileExists} "$SMSTARTUP\YoRHaDIve Widget.lnk"
            !insertmacro UnselectSection ${Widget}
        ${EndIf}
    ${EndIf}
    ${If} ${FileExists} "$INSTDIR\*.*"
    ${AndIfNot} ${FileExists} "$INSTDIR\Uninstall.exe"
        MessageBox MB_OK|MB_ICONSTOP "安装目录中已有其他文件，请先移走这些文件再安装。" /SD IDOK
        SetErrorLevel 4
        Abort
    ${EndIf}
FunctionEnd

Function .onInstSuccess
    IfSilent done
    Exec '"$INSTDIR\YoRHaDIve.exe" --widget'
    Exec '"$INSTDIR\YoRHaDIve.exe"'
    done:
FunctionEnd

Section "Uninstall"
    SetRegView 64
    SetShellVarContext current
    !insertmacro CloseApp
    Delete "$DESKTOP\YoRHaDIve.lnk"
    Delete "$SMSTARTUP\YoRHaDIve Widget.lnk"
    Delete "$SMPROGRAMS\YoRHaDIve\YoRHaDIve.lnk"
    Delete "$SMPROGRAMS\YoRHaDIve\YoRHaDIve 桌面组件.lnk"
    RMDir "$SMPROGRAMS\YoRHaDIve"
    DeleteRegKey HKCU "${REGKEY}"
    !include "${BUILD}\uninstall-files.nsh"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
