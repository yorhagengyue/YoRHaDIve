// spacedive as a program of its own on a Mac: Python runs inside this process, so that what the person allows in the
// system settings is allowed to "spacedive" and not to a terminal. The code stays outside of the bundle. A new version of
// it leaves this file, and with it what was allowed, as they are. Arguments are not passed on.
// With STANDALONE (package.py) all is inside of the bundle and found from where that lies: it may be moved and renamed.
#include <CoreFoundation/CoreFoundation.h>
#include <dlfcn.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef MODULE
#define MODULE "spacedive"
#endif

#ifdef STANDALONE
#define WRONG "启动失败。程序不完整，请重新下载 spacedive，原有设置会保留。"
#else
#define WRONG "启动失败。程序的文件夹被移走或不完整，请重新生成 spacedive，原有设置会保留。"
#endif

static int fail(void) {
    CFUserNotificationDisplayAlert(0, kCFUserNotificationStopAlertLevel, NULL, NULL, NULL, CFSTR("spacedive"),
                                   CFSTR(WRONG), NULL, NULL, NULL, NULL);
    return 1;
}

int main(void) {
    char raw[4096], self[4096];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, self)) return fail();
#ifdef STANDALONE
    char *end = strstr(self, "/Contents/Library/LoginItems/");      // the desktop switch is a program inside of it
    if (!end) end = strstr(self, "/Contents/MacOS/");
    if (!end) return fail();
    *end = 0;
    char root[4200], library[4300], python_[4300], path[4300];
    snprintf(root, sizeof root, "%s/Contents/Resources/app", self);
    snprintf(library, sizeof library, "%s/Contents/Resources/python/lib/libpython3.12.dylib", self);
    snprintf(python_, sizeof python_, "%s/.venv/bin/python", root);
    snprintf(path, sizeof path, "%s/Contents/Resources/codex:/usr/bin:/bin:/usr/sbin:/sbin", self);      // our own Codex comes first
#else
    char *end = strstr(self, "/spacedive.app/");
    if (!end) return fail();
    end[strlen("/spacedive.app")] = 0;
    char *root = ROOT, *library = LIBPYTHON, *python_ = ROOT "/.venv/bin/python";
#endif
    extern char **environ;                                // nothing of a developer's environment decides what runs here
    for (char **e = environ; *e;) {
        char name[256];
        size_t n = strcspn(*e, "=");
        if (n < sizeof name && (!strncmp(*e, "PYTHON", 6) || !strncmp(*e, "QT_", 3) || !strncmp(*e, "SPACEDIVE_", 10) || !strncmp(*e, "DYLD_", 5))) {
            memcpy(name, *e, n);
            name[n] = 0;
            unsetenv(name);
            e = environ;
        } else {
            e++;
        }
    }
    setenv("SPACEDIVE_APP", self, 1);
#ifdef STANDALONE
    setenv("PATH", path, 1);
#endif
    if (chdir(root)) return fail();
    void *python = dlopen(library, RTLD_NOW | RTLD_GLOBAL);
    int (*run)(int, char **) = python ? (int (*)(int, char **))dlsym(python, "Py_BytesMain") : NULL;
    if (!run || access(python_, X_OK) || access("spacedive/__main__.py", R_OK)) return fail();
    char *args[] = {python_, "-B", "-E", "-s", "-X", "utf8", "-m", MODULE, NULL, NULL};
    int count = 8;
    if (!strcmp(MODULE, "spacedive")) args[count++] = "--timings";
    return run(count, args);
}
