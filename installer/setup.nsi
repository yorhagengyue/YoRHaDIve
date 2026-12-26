Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "x64.nsh"
!include "Sections.nsh"
!include "WordFunc.nsh"

!define PRODUCT "spacedive"
!define REGKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\spacedive"
; what it was called up to 1.0.2
!define OLDKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\YoRHaDIve"
!define HOME "https://github.com/yorhagengyue/spacedive"
!define MUI_ICON "${BUILD}\orb.ico"
!define MUI_UNICON "${BUILD}\orb.ico"
!define MUI_ABORTWARNING
!define MUI_COMPONENTSPAGE_NODESC
!define MUI_PAGE_HEADER_TEXT "安装 spacedive"
!define MUI_PAGE_HEADER_SUBTEXT "内含 Codex、语音模型和运行环境。安装后使用 ChatGPT 登录。"
!define MUI_COMPONENTSPAGE_TEXT_TOP "仅为当前 Windows 用户安装。开机时只显示桌面开关，助手和麦克风保持关闭。"
!define MUI_COMPONENTSPAGE_TEXT_COMPLIST "可选在安装后打开 AI 接入窗口。只有在窗口中确认才会写入设置。"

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
!define MUI_UNCONFIRMPAGE_TEXT_TOP "将关闭并卸载 spacedive，移除本次安装管理的 AI 接入。保留个人设置、Codex 登录和录屏。"
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

!macro ClaimOperation
    ; Held by this installer process until exit, including shell publication.
    System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Local\spacedive.App.Setup") p .r1 ?e'
    Pop $2
    ${If} $1 = 0
    ${OrIf} $2 = 183
        MessageBox MB_ICONSTOP|MB_OK "另一个 spacedive 安装或卸载操作正在进行。请等它结束后重试。" /SD IDOK
        SetErrorLevel 22
        Abort
    ${EndIf}
!macroend

; Opening an existing executable for write access fails while Windows maps
; its image. OPEN_EXISTING never creates or truncates the file.
!macro CheckExecutable File
    ${If} ${FileExists} "$INSTDIR\${File}"
        System::Call 'kernel32::CreateFileW(w "$INSTDIR\${File}", i 0x40000000, i 7, p 0, i 3, i 0, p 0) p .r1'
        ${If} $1 = -1
            MessageBox MB_ICONSTOP|MB_OK "${File} 仍在使用或无法写入。请先关闭 AI 接入窗口及使用 spacedive 的客户端，再重试。" /SD IDOK
            SetErrorLevel 6
            Abort
        ${EndIf}
        System::Call 'kernel32::CloseHandle(p r1)'
    ${EndIf}
!macroend

!macro CloseApp
    ; A client may keep the Rust server open without starting a Python worker.
    !insertmacro CheckExecutable "spacedive-core.exe"
    !insertmacro CheckExecutable "vcruntime140.dll"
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
    !insertmacro CheckExecutable "runtime\pythonw.exe"
    !insertmacro CheckExecutable "runtime\python.exe"
!macroend

Section "spacedive 主程序与本地语音识别" Main
    SectionIn RO
    SetShellVarContext current
    SetRegView 64
    !insertmacro ClaimOperation
    ReadRegStr $0 HKCU "${REGKEY}" "DisplayVersion"
    ${If} $0 != ""
        ${VersionCompare} "${VERSION}" "$0" $1
        ${If} $1 = 2
            MessageBox MB_ICONSTOP|MB_OK "已安装更新的 spacedive。请使用相同或更新的安装包。" /SD IDOK
            SetErrorLevel 26
            Abort
        ${EndIf}
    ${EndIf}
    !ifndef HAS_CORE
        ${If} ${FileExists} "$INSTDIR\spacedive-core.exe"
            MessageBox MB_ICONSTOP|MB_OK "本安装包不含 Rust Core。请选择包含该组件的版本，或先卸载旧版。" /SD IDOK
            SetErrorLevel 7
            Abort
        ${EndIf}
    !endif
    ; Extract to private storage before asking the previous App to exit.
    ; No live file is opened for writing by the installer itself.
    InitPluginsDir
    ClearErrors
    SetOutPath "$PLUGINSDIR\payload"
    File /r "${BUILD}\payload\*.*"
    WriteUninstaller "$PLUGINSDIR\payload\Uninstall.exe"
    SetOutPath "$PLUGINSDIR"
    File "${__FILEDIR__}\app_install.py"
    ${If} ${Errors}
        MessageBox MB_ICONSTOP|MB_OK "安装包解压失败。请检查临时目录空间并重新下载安装包。" /SD IDOK
        SetErrorLevel 24
        Abort
    ${EndIf}
    !insertmacro CloseApp
    ClearErrors
    ExecWait '"$PLUGINSDIR\payload\runtime\pythonw.exe" -I -B -X utf8 "$PLUGINSDIR\app_install.py" "$INSTDIR"' $0
    ${If} ${Errors}
        StrCpy $0 25
    ${EndIf}
    ${If} $0 = 27
        MessageBox MB_ICONEXCLAMATION|MB_OK "新版本已装好。旧版备份仍被占用，请关闭相关程序并检查安装目录旁的 .spacedive-previous- 文件夹。" /SD IDOK
    ${ElseIf} $0 != 0
        ${If} $0 = 22
            StrCpy $1 "文件正被占用或不可写。请关闭 spacedive、接入窗口、相关 AI 客户端和终端后重试。"
        ${ElseIf} $0 = 28
            StrCpy $1 "还原未完成。请关闭相关程序并保留安装目录旁的 .spacedive-previous- 备份文件夹，再运行安装包修复。"
        ${Else}
            StrCpy $1 "未完成安装。请检查安装目录、写入权限和磁盘空间后重试。错误代码 $0。"
        ${EndIf}
        MessageBox MB_ICONSTOP|MB_OK "$1" /SD IDOK
        SetErrorLevel $0
        Abort
    ${EndIf}
    SetOutPath "$INSTDIR"
    CreateDirectory "$SMPROGRAMS\spacedive"
    CreateShortCut "$SMPROGRAMS\spacedive\spacedive.lnk" "$INSTDIR\spacedive.exe"
    CreateShortCut "$SMPROGRAMS\spacedive\spacedive 桌面组件.lnk" "$INSTDIR\spacedive.exe" "--widget"
    CreateShortCut "$SMPROGRAMS\spacedive\接入 AI 助手.lnk" "$INSTDIR\runtime\pythonw.exe" "-B -X utf8 -m spacedive.connect_ui" "$INSTDIR\spacedive.exe"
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

Section /o "安装后选择要接入的 AI 助手" Agents
    ; The interactive window is opened after installation. No client configuration is changed here.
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
    ${If} ${SectionIsSelected} ${Agents}
        Exec '"$INSTDIR\runtime\pythonw.exe" -B -X utf8 -m spacedive.connect_ui'
    ${EndIf}
    done:
FunctionEnd

Section "Uninstall"
    SetRegView 64
    SetShellVarContext current
    !insertmacro ClaimOperation
    !insertmacro CloseApp
    ; A conflict in any client must preserve all registrations and the App.
    ClearErrors
    ExecWait '"$INSTDIR\runtime\pythonw.exe" -I -B -X utf8 -m spacedive.connect cleanup --apply' $0
    ${If} ${Errors}
    ${OrIf} $0 != 0
        MessageBox MB_ICONSTOP|MB_OK "接入设置无法安全还原，已停止卸载并保留程序。请退出相关客户端，在「接入 AI 助手」中复查。备份手动改动后，使用原来的配置目录断开并还原，再重试卸载。若程序文件缺失，请先重新安装修复。" /SD IDOK
        SetErrorLevel 23
        Abort
    ${EndIf}
    Delete "$DESKTOP\spacedive.lnk"
    Delete "$SMSTARTUP\spacedive Widget.lnk"
    Delete "$SMPROGRAMS\spacedive\spacedive.lnk"
    Delete "$SMPROGRAMS\spacedive\spacedive 桌面组件.lnk"
    Delete "$SMPROGRAMS\spacedive\接入 AI 助手.lnk"
    RMDir "$SMPROGRAMS\spacedive"
    DeleteRegKey HKCU "${REGKEY}"
    !include "${BUILD}\uninstall-files.nsh"
    Delete "$INSTDIR\Uninstall.exe"
    RMDir "$INSTDIR"
SectionEnd
