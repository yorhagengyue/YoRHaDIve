Unicode true
RequestExecutionLevel user
ManifestDPIAware true
!include "MUI2.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

Name "spacedive Agent"
OutFile "${OUT}"
BrandingText "spacedive Agent   ${VERSION}"
SetCompressor lzma
SetCompressorDictSize 32
SetOverwrite on
ShowInstDetails nevershow
ShowUninstDetails nevershow
AutoCloseWindow true
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "spacedive Agent"
VIAddVersionKey "FileDescription" "spacedive Agent Windows x64"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "spacedive"

!define MUI_ICON "${BUILD}\Setup.ico"
!define MUI_UNICON "${BUILD}\Setup.ico"
!define MUI_PAGE_HEADER_TEXT "正在安装 spacedive Agent"
!define MUI_PAGE_HEADER_SUBTEXT "仅安装到当前账户。稍后可以选择要授权的 AI 助手。"
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

Var Scope
Var Menu
Var Root
Var Result

!macro ScopeCheck
    SetShellVarContext current
    SetRegView 64
    ${IfNot} ${RunningX64}
        MessageBox MB_OK|MB_ICONSTOP "需要 Windows x64。" /SD IDOK
        SetErrorLevel 20
        Quit
    ${EndIf}
    ; A test switch without a test home, or a test home without the switch, must
    ; stop before touching any shell locations. The worker also checks every path.
    ReadEnvStr $2 SPACEDIVE_AGENT_SANDBOX
    ${GetParameters} $0
    ClearErrors
    ${GetOptions} $0 "/ISOLATED" $1
    ${If} ${Errors}
        ${If} $2 != ""
            SetErrorLevel 20
            Quit
        ${EndIf}
        StrCpy $Scope "user"
        StrCpy $Root "$LOCALAPPDATA\Programs\spacedive-agent"
        StrCpy $Menu "$SMPROGRAMS"
    ${Else}
        ${If} $2 == ""
        ${OrIfNot} ${FileExists} "$2\.spacedive-agent-test"
            SetErrorLevel 20
            Quit
        ${EndIf}
        StrCpy $Scope "isolated"
        ReadEnvStr $0 LOCALAPPDATA
        StrCpy $Root "$0\Programs\spacedive-agent"
        ReadEnvStr $0 APPDATA
        StrCpy $Menu "$0\Microsoft\Windows\Start Menu\Programs"
    ${EndIf}
!macroend

Function .onInit
    !insertmacro ScopeCheck
    ; Never accept an arbitrary /D= directory. The helper verifies the fixed path.
    StrCpy $INSTDIR "$Root"
FunctionEnd

Function un.onInit
    !insertmacro ScopeCheck
    ${If} $INSTDIR != "$Root"
        SetErrorLevel 20
        Quit
    ${EndIf}
FunctionEnd

!macro FinishOperation
    ${If} $Result != 0
        ${If} $Result == 22
            StrCpy $0 "程序目录或快捷方式正被占用。请退出接入窗口、相关 AI 客户端和打开此目录的终端，稍后重试。"
        ${ElseIf} $Result == 23
            StrCpy $0 "有接入设置被修改或暂时不可用。请在「接入 AI 助手」复查并处理后，再卸载。"
        ${ElseIf} $Result == 21
            StrCpy $0 "安装目录中存在其他文件、链接或已改动的内容。请先核对文件，再重试。"
        ${ElseIf} $Result == 26
            StrCpy $0 "已安装更新版本，请使用相同或更新的安装包。"
        ${ElseIf} $Result == 24
            StrCpy $0 "文件校验或本机服务检查失败。请重新下载安装包后重试。"
        ${ElseIf} $Result == 27
            StrCpy $0 "本次操作已生效。旧版文件仍被占用或已改动，请关闭相关程序后检查安装目录旁的 .agent-previous- 文件夹。"
        ${ElseIf} $Result == 28
            StrCpy $0 "还原未完成。请关闭相关程序，保留安装目录旁的备份文件夹，重新运行安装包并复查接入设置。"
        ${Else}
            StrCpy $0 "操作未完成。请检查当前账户的目录权限和可用空间，再重试。错误代码 $Result。"
        ${EndIf}
        MessageBox MB_OK|MB_ICONSTOP "$0" /SD IDOK
        SetErrorLevel $Result
        Quit
    ${EndIf}
    SetErrorLevel 0
!macroend

!macro RunHelper ACTION
    SetOutPath "$PLUGINSDIR"
    File "${__FILEDIR__}\agent_install.py"
    ClearErrors
    ExecWait '"$PLUGINSDIR\runtime\pythonw.exe" -I -B -X utf8 "$PLUGINSDIR\agent_install.py" ${ACTION} "$Scope" "$Root" "$Menu" "${MANIFEST}"' $Result
    ${If} ${Errors}
        StrCpy $Result 25
    ${EndIf}
    !insertmacro FinishOperation
!macroend

Section "spacedive Agent"
    InitPluginsDir
    SetOutPath "$PLUGINSDIR\runtime"
    File /r "${BUILD}\payload\runtime\*.*"
    SetOutPath "$PLUGINSDIR"
    File "${BUILD}\agent.json"
    SetCompress off
    File "${BUILD}\agent.tar.xz"
    SetCompress auto
    WriteUninstaller "$PLUGINSDIR\Uninstall.exe"
    ; Stage the shortcut privately. The helper publishes it only after checks.
    StrCpy $OUTDIR "$Root"
    ClearErrors
    CreateShortcut "$PLUGINSDIR\Agent.lnk" "$Root\runtime\pythonw.exe" "-I -B -X utf8 -m spacedive.connect_ui" "$Root\Agent.ico" 0 SW_SHOWNORMAL "" "spacedive Agent · 接入 AI 助手"
    ${If} ${Errors}
        StrCpy $Result 25
        !insertmacro FinishOperation
    ${EndIf}
    !insertmacro RunHelper install
    ${IfNot} ${Silent}
    ${AndIf} $Scope == "user"
        SetOutPath "$Root"
        Exec '"$Root\runtime\pythonw.exe" -I -B -X utf8 -m spacedive.connect_ui'
        ${If} ${Errors}
            MessageBox MB_OK|MB_ICONINFORMATION "已安装。请从开始菜单打开 spacedive Agent 选择要授权的助手。"
        ${EndIf}
    ${EndIf}
SectionEnd

Section "Uninstall"
    InitPluginsDir
    SetOutPath "$PLUGINSDIR\runtime"
    ; The temporary copy can delete the installed interpreter after it has exited.
    CopyFiles /SILENT "$Root\runtime\*.*" "$PLUGINSDIR\runtime"
    !insertmacro RunHelper uninstall
SectionEnd
