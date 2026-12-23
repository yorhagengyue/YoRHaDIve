Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "Sections.nsh"

!define PRODUCT "spacedive"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\spacedive"
; what it was called up to 1.0.2
!define OLDKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\YoRHaDIve"
!define HOME "https://github.com/yorhagengyue/YoRHaDIve"
!define MUI_ICON "${BUILD}\orb.ico"
!define MUI_UNICON "${BUILD}\orb.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_PAGE_HEADER_TEXT "安装 spacedive"
!define MUI_PAGE_HEADER_SUBTEXT "内含 Codex、语音模型和运行环境。安装后使用 ChatGPT 登录。"
!define MUI_COMPONENTSPAGE_TEXT_TOP "仅为当前 Windows 用户安装。开机时只显示桌面开关，助手和麦克风保持关闭。"
!define MUI_COMPONENTSPAGE_TEXT_COMPLIST "选择需要的快捷方式，点击「安装」即可。"

Var OldStays        ; 1: the old version could not be removed

Name "spacedive"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\spacedive"
BrandingText "spacedive  ${VERSION}  /  Windows x64"
ShowInstDetails nevershow
AutoCloseWindow true
!ifdef QUICK
    SetCompress off
!else
    SetCompressor zlib
    ReserveFile /plugin "System.dll"
!endif

VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "spacedive"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "FileDescription" "spacedive Windows Setup"
VIAddVersionKey "LegalCopyright" "spacedive contributors"

!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将关闭并卸载 spacedive。保留个人设置和 Codex 登录，不会删除录屏。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro CloseApp
    ${If} ${FileExists} "$INSTDIR\spacedive.exe"
    ${AndIf} ${FileExists} "$INSTDIR\runtime\pythonw.exe"
    ${AndIf} ${FileExists} "$INSTDIR\spacedive\shutdown.py"
        DetailPrint "正在关闭助手和桌面组件…"
        ClearErrors
        ExecWait '"$INSTDIR\runtime\pythonw.exe" -B -X utf8 -m spacedive.shutdown' $0
        ${If} ${Errors}
        ${OrIf} $0 != 0
            MessageBox MB_ICONSTOP|MB_OK "无法关闭正在运行的程序。请先退出 spacedive 和桌面组件，再重试。" /SD IDOK
            SetErrorLevel 2
            Abort
        ${EndIf}
    ${EndIf}
!macroend

Section "spacedive 主程序与本地语音识别" Main
    SectionIn RO
    SetShellVarContext current
    SetRegView 64
    !insertmacro CloseApp
    SetOutPath "$INSTDIR"
    File /r "${BUILD}\payload\*.*"
    WriteUninstaller "$INSTDIR\Uninstall.exe"
    CreateDirectory "$SMPROGRAMS\spacedive"
    CreateShortCut "$SMPROGRAMS\spacedive\spacedive.lnk" "$INSTDIR\spacedive.exe"
    CreateShortCut "$SMPROGRAMS\spacedive\spacedive 桌面组件.lnk" "$INSTDIR\spacedive.exe" "--widget"
    WriteRegStr HKCU "${REGKEY}" "DisplayName" "spacedive"
    WriteRegStr HKCU "${REGKEY}" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "${REGKEY}" "Publisher" "yorhagengyue"
    WriteRegStr HKCU "${REGKEY}" "URLInfoAbout" "${HOME}"
    WriteRegStr HKCU "${REGKEY}" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "${REGKEY}" "DisplayIcon" "$INSTDIR\spacedive.exe"
    WriteRegStr HKCU "${REGKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegStr HKCU "${REGKEY}" "QuietUninstallString" '"$INSTDIR\Uninstall.exe" /S'
    WriteRegDWORD HKCU "${REGKEY}" "NoModify" 1
    WriteRegDWORD HKCU "${REGKEY}" "NoRepair" 1
    WriteRegDWORD HKCU "${REGKEY}" "EstimatedSize" ${KIB}
    ; The new one is in place: take the old one away with its own uninstaller, which leaves the settings
    ReadRegStr $1 HKCU "${OLDKEY}" "InstallLocation"
    ${If} $1 != ""
    ${AndIf} ${FileExists} "$1\Uninstall.exe"
        DetailPrint "正在移除旧版 YoRHaDIve…"
        ClearErrors
        ExecWait '"$1\Uninstall.exe" /S _?=$1' $0
        ${If} ${Errors}
        ${OrIf} $0 != 0
            ; It may still be running, and the two do not know of each other: both would listen and both would act
            StrCpy $OldStays 1
            SetErrorLevel 5
            Delete "$SMSTARTUP\YoRHaDIve Widget.lnk"
            MessageBox MB_ICONEXCLAMATION|MB_OK "spacedive 已装好，但旧版 YoRHaDIve 没能移除，所以没有启动 spacedive。请先在 Windows 设置里卸载旧版，再从开始菜单打开 spacedive。" /SD IDOK
        ${Else}
            Delete "$1\Uninstall.exe"
            RMDir "$1"
        ${EndIf}
    ${EndIf}
SectionEnd

Section "创建桌面快捷方式" Desktop
    CreateShortCut "$DESKTOP\spacedive.lnk" "$INSTDIR\spacedive.exe"
SectionEnd

Section "登录 Windows 时显示桌面组件" Widget
    CreateShortCut "$SMSTARTUP\spacedive Widget.lnk" "$INSTDIR\spacedive.exe" "--widget"
SectionEnd

Section -Finish
    ${IfNot} ${SectionIsSelected} ${Desktop}
        Delete "$DESKTOP\spacedive.lnk"
    ${EndIf}
    ${IfNot} ${SectionIsSelected} ${Widget}
        Delete "$SMSTARTUP\spacedive Widget.lnk"
    ${EndIf}
SectionEnd

Function .onInit
    SetRegView 64
    SetShellVarContext current
    ${IfNot} ${RunningX64}
        MessageBox MB_OK|MB_ICONSTOP "spacedive 需要 64 位 Windows。" /SD IDOK
        SetErrorLevel 3
        Abort
    ${EndIf}
    ReadRegStr $0 HKCU "${REGKEY}" "InstallLocation"
    ${If} $0 != ""
    ${AndIf} ${FileExists} "$0\Uninstall.exe"
        StrCpy $INSTDIR $0
        ${IfNot} ${FileExists} "$DESKTOP\spacedive.lnk"
            !insertmacro UnselectSection ${Desktop}
        ${EndIf}
        ${IfNot} ${FileExists} "$SMSTARTUP\spacedive Widget.lnk"
            !insertmacro UnselectSection ${Widget}
        ${EndIf}
    ${Else}
        ReadRegStr $0 HKCU "${OLDKEY}" "InstallLocation"
        ; /D= may name the old version's folder. Its uninstaller runs once the new files are in place and would take those away
        ${If} $0 == $INSTDIR
            StrCpy $INSTDIR "$LOCALAPPDATA\Programs\spacedive"
        ${EndIf}
        ${If} $0 != ""
        ${AndIf} ${FileExists} "$0\Uninstall.exe"
            ${IfNot} ${FileExists} "$DESKTOP\YoRHaDIve.lnk"
                !insertmacro UnselectSection ${Desktop}
            ${EndIf}
            ${IfNot} ${FileExists} "$SMSTARTUP\YoRHaDIve Widget.lnk"
                !insertmacro UnselectSection ${Widget}
            ${EndIf}
            ; Switched off in the Windows settings, the shortcut stays and Windows notes it under the shortcut's name: the first
            ; byte is odd then. The new shortcut has another name and would be on again. (NSIS itself cannot read a binary value.)
            System::Alloc 64
            Pop $1
            System::Call 'advapi32::RegGetValueW(p 0x80000001, w "Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder", w "YoRHaDIve Widget.lnk", i 8, p 0, p r1, *i 64) i .r2'
            ${If} $2 == 0
                System::Call '*$1(&i1 .r3)'
                IntOp $3 $3 & 1
                ${If} $3 = 1
                    !insertmacro UnselectSection ${Widget}
                ${EndIf}
            ${EndIf}
            System::Free $1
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
    StrCmp $OldStays 1 done
    Exec '"$INSTDIR\spacedive.exe" --widget'
    Exec '"$INSTDIR\spacedive.exe"'
    done:
FunctionEnd

Section "Uninstall"
    SetRegView 64
    SetShellVarContext current
    !insertmacro CloseApp
    Delete "$DESKTOP\spacedive.lnk"
    Delete "$SMSTARTUP\spacedive Widget.lnk"
    Delete "$SMPROGRAMS\spacedive\spacedive.lnk"
    Delete "$SMPROGRAMS\spacedive\spacedive 桌面组件.lnk"
    RMDir "$SMPROGRAMS\spacedive"
    DeleteRegKey HKCU "${REGKEY}"
    !include "${BUILD}\uninstall-files.nsh"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
