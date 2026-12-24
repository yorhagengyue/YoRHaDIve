// Per-user GUI launcher. No PATH lookup, console, shell, or forwarded user arguments.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string>

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR args, int) {
    wchar_t path[32768];
    DWORD n = GetModuleFileNameW(nullptr, path, ARRAYSIZE(path));
    if (!n || n >= ARRAYSIZE(path)) return 1;
    const std::wstring file(path, n);
    const auto root = file.substr(0, file.find_last_of(L'\\'));
    const auto exe = root + L"\\runtime\\pythonw.exe";
    std::wstring asked(args);                      // (PowerShell puts a blank behind it)
    asked.erase(asked.find_last_not_of(L" \t") + 1);
    const bool widget = asked == L"--widget";
    auto cmd = L"\"" + exe + L"\" -B -X utf8 -m " +
               (widget ? L"spacedive.widget" : L"spacedive --timings");
    SetEnvironmentVariableW(L"QT_PLUGIN_PATH", nullptr);
    SetEnvironmentVariableW(L"QT_QPA_PLATFORM_PLUGIN_PATH", nullptr);
    SetEnvironmentVariableW(L"QT_QPA_PLATFORMTHEME", nullptr);
    SetEnvironmentVariableW(L"QT_STYLE_OVERRIDE", nullptr);
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(exe.c_str(), cmd.data(), nullptr, nullptr, FALSE, CREATE_NO_WINDOW,
                        nullptr, root.c_str(), &si, &pi)) {
        MessageBoxW(nullptr, L"启动失败。请重新安装 spacedive，原有设置将保留。",
                    L"spacedive", MB_ICONERROR);
        return 1;
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return 0;
}
