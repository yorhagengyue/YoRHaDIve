// Per-user GUI launcher. No PATH lookup, console, shell, or forwarded user arguments.
//   (nothing)   the assistant
//   --widget    the switch on the desktop
//   --mcp       the hands alone, for Claude and other agents: a server on the standard streams, that ends with whoever started it
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string>

// It speaks through the streams we were given. We stay as long as it does, since our caller only knows of us, and take it along when we are ended.
static int serve(const std::wstring& root) {
#if SPACEDIVE_CORE
    const auto exe = root + L"\\spacedive-core.exe";
    auto cmd = L"\"" + exe + L"\" --mcp";
#else
    const auto exe = root + L"\\runtime\\python.exe";
    auto cmd = L"\"" + exe + L"\" -I -B -X utf8 -m spacedive.mcp";
#endif
    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_SILENT_BREAKAWAY_OK;   // (the programs it opens for the person stay)
    if (job) SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof(limits));
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    for (HANDLE h : {si.hStdInput, si.hStdOutput, si.hStdError})
        if (h && h != INVALID_HANDLE_VALUE) SetHandleInformation(h, HANDLE_FLAG_INHERIT, HANDLE_FLAG_INHERIT);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(exe.c_str(), cmd.data(), nullptr, nullptr, TRUE, CREATE_NO_WINDOW | CREATE_SUSPENDED,
                        nullptr, root.c_str(), &si, &pi)) {
        const char* why = "spacedive could not start its desktop service. Reinstall to restore program files.\n";
        DWORD n = 0;
        WriteFile(si.hStdError, why, static_cast<DWORD>(strlen(why)), &n, nullptr);
        return 1;
    }
    if (job) AssignProcessToJobObject(job, pi.hProcess);
    ResumeThread(pi.hThread);
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(pi.hProcess, &code);
    CloseHandle(pi.hProcess);
    if (job) CloseHandle(job);
    return static_cast<int>(code);
}

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR args, int) {
    wchar_t path[32768];
    DWORD n = GetModuleFileNameW(nullptr, path, ARRAYSIZE(path));
    if (!n || n >= ARRAYSIZE(path)) return 1;
    const std::wstring file(path, n);
    const auto root = file.substr(0, file.find_last_of(L'\\'));
    const auto exe = root + L"\\runtime\\pythonw.exe";
    std::wstring asked(args);                      // (PowerShell puts a blank behind it)
    asked.erase(asked.find_last_not_of(L" \t") + 1);
    SetEnvironmentVariableW(L"QT_PLUGIN_PATH", nullptr);
    SetEnvironmentVariableW(L"QT_QPA_PLATFORM_PLUGIN_PATH", nullptr);
    SetEnvironmentVariableW(L"QT_QPA_PLATFORMTHEME", nullptr);
    SetEnvironmentVariableW(L"QT_STYLE_OVERRIDE", nullptr);
    if (asked == L"--mcp") return serve(root);
    const bool widget = asked == L"--widget";
    auto cmd = L"\"" + exe + L"\" -B -X utf8 -m " +
               (widget ? L"spacedive.widget" : L"spacedive --timings");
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
