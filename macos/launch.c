/* Small Finder entry point. Both slices locate the runtime relative to the app. */
#include <mach-o/dyld.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#if defined(__aarch64__) || defined(__arm64__)
#define MACHINE "arm64"
#elif defined(__x86_64__)
#define MACHINE "x86_64"
#else
#error Unsupported target
#endif

int main(int argc, char **argv) {
    char raw[PATH_MAX], path[PATH_MAX], python[PATH_MAX], boot[PATH_MAX];
    uint32_t len = sizeof(raw);
    if (_NSGetExecutablePath(raw, &len) || !realpath(raw, path)) return 1;
    char *sep = strrchr(path, '/');
    if (!sep) return 1;
    *sep = 0;
    if (snprintf(python, sizeof(python), "%s/../Resources/" MACHINE "/bin/python3.12", path) >= PATH_MAX ||
        snprintf(boot, sizeof(boot), "%s/../Resources/boot.py", path) >= PATH_MAX) return 1;
    char *args[] = {python, "-I", "-S", "-B", "-X", "utf8", boot, NULL, NULL};
    if (argc == 2 && (!strcmp(argv[1], "--demo") || !strcmp(argv[1], "--self-test")))
        args[7] = argv[1];
    execv(python, args);
    execl("/usr/bin/osascript","osascript","-e",
          "display alert \"ChemQueue Open\" message \"Unable to start the bundled Python runtime. Check the app bundle and macOS version.\"", (char *)NULL);
    return 1;
}
