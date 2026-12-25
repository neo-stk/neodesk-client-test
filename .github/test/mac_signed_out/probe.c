/* What the signed-out session of a managed Mac stands on, asked with the same
 * calls as the app (neodesk-client: platform/macos/as_account.rs).
 *
 *   probe session [pid]          the audit session of this program, or of pid
 *   probe all                    every program: how many answer, and who doesn't
 *   probe enter <uid> <gid> ...  a new audit session, then the account, then ...
 *   probe own ...                starts ... as the app does: it answers for
 *                                itself in the privacy settings
 *   probe same ...               the same without that: this program answers
 *   probe run ...                starts ... and waits, as a shell would
 *   probe allowed                what the privacy settings allow this program
 *   probe responsible <pid>      who answers for pid
 *   probe reach                  what of the screen this program gets at
 *   probe console                who is at the screen, as macOS tells the app
 */
#include <ApplicationServices/ApplicationServices.h>
#include <SystemConfiguration/SystemConfiguration.h>
#include <bsm/audit.h>
#include <dlfcn.h>
#include <errno.h>
#include <grp.h>
#include <libproc.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

static int session_of(pid_t pid, int *session) {
    auditpinfo_addr_t info;
    memset(&info, 0, sizeof info);
    info.ap_pid = pid;
    if (auditon(A_GETPINFO_ADDR, &info, sizeof info) != 0) return errno;
    *session = info.ap_asid;
    return 0;
}

static int own_session(void) {
    auditinfo_addr_t info;
    memset(&info, 0, sizeof info);
    return getaudit_addr(&info, sizeof info) == 0 ? info.ai_asid : -1;
}

static int all(void) {
    static pid_t pids[65536];
    int count = proc_listallpids(pids, sizeof pids), good = 0, gone = 0, odd = 0, own = 0;
    for (int i = 0; i < count; i++) {
        int session = 0, code = session_of(pids[i], &session);
        own |= pids[i] == getpid();
        if (code == 0) good++;
        else if (code == ESRCH) {
            /* Ended meanwhile, or ended long ago and still listed */
            gone++;
            printf("gone: pid %d\n", pids[i]);
        } else {
            char name[256] = "?";
            proc_name(pids[i], name, sizeof name);
            odd++;
            printf("no answer: pid %d %s: %s\n", pids[i], name, strerror(code));
        }
    }
    printf("programs %d, answered %d, gone %d, no answer %d, this one listed %s\n", count, good, gone, odd, own ? "yes" : "no");
    return odd != 0;
}

static int start(char **argv, int own, int setexec) {
    int status = 0;
    pid_t child = fork();
    if (child < 0) return perror("fork"), 3;
    if (child > 0) return waitpid(child, &status, 0) < 0 ? 3 : WEXITSTATUS(status);
    posix_spawnattr_t attr;
    pid_t pid = 0;
    if (!setexec) return execvp(argv[0], argv), perror(argv[0]), 3;
    posix_spawnattr_init(&attr);
    posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETEXEC);
    if (own) {
        int (*disclaim)(posix_spawnattr_t *, int) = dlsym(RTLD_DEFAULT, "responsibility_spawnattrs_setdisclaim");
        if (!disclaim) return fprintf(stderr, "this macOS has no such call\n"), 3;
        int code = disclaim(&attr, 1);
        if (code) return fprintf(stderr, "refused: %s\n", strerror(code)), 3;
    }
    int code = posix_spawnp(&pid, argv[0], NULL, &attr, argv, environ);
    return fprintf(stderr, "%s: %s\n", argv[0], strerror(code)), 3;
}

static int enter(uid_t uid, gid_t gid, char **argv) {
    auditinfo_addr_t info;
    memset(&info, 0, sizeof info);
    info.ai_auid = uid;
    info.ai_termid.at_type = AU_IPv4;
    info.ai_asid = AU_ASSIGN_ASID;
    int before = own_session();
    if (setaudit_addr(&info, sizeof info) != 0) return perror("setaudit_addr"), 3;
    fprintf(stderr, "session %d, before %d\n", own_session(), before);
    if (setgroups(1, &gid) || setgid(gid) || setuid(uid)) return perror("the account"), 3;
    execvp(argv[0], argv);
    return perror(argv[0]), 3;
}

static CGEventRef pass(CGEventTapProxy proxy, CGEventType type, CGEventRef event, void *data) {
    (void)proxy, (void)type, (void)data;
    return event;
}

int main(int argc, char **argv) {
    const char *what = argc > 1 ? argv[1] : "";
    if (!strcmp(what, "session")) {
        int session = argc > 2 ? 0 : own_session();
        int code = argc > 2 ? session_of(atoi(argv[2]), &session) : 0;
        if (code) return printf("%s\n", strerror(code)), 1;
        return printf("%d\n", session), 0;
    }
    if (!strcmp(what, "all")) return all();
    if (!strcmp(what, "enter") && argc > 4) return enter(atoi(argv[2]), atoi(argv[3]), argv + 4);
    if (!strcmp(what, "own") && argc > 2) return start(argv + 2, 1, 1);
    if (!strcmp(what, "same") && argc > 2) return start(argv + 2, 0, 1);
    if (!strcmp(what, "run") && argc > 2) return start(argv + 2, 0, 0);
    if (!strcmp(what, "allowed")) {
        printf("screen %d, keys %d, accessibility %d\n", CGPreflightScreenCaptureAccess(), CGPreflightPostEventAccess(), AXIsProcessTrusted());
        return 0;
    }
    if (!strcmp(what, "reach")) {
        CFDictionaryRef session = CGSessionCopyCurrentDictionary();
        CFArrayRef windows = CGWindowListCopyWindowInfo(kCGWindowListOptionAll, kCGNullWindowID);
        CFMachPortRef keys = CGEventTapCreate(kCGSessionEventTap, kCGHeadInsertEventTap, kCGEventTapOptionListenOnly,
                                              CGEventMaskBit(kCGEventKeyDown), pass, NULL);
        printf("a session of the window server %s, windows listed %ld, may listen to keys %s\n", session ? "yes" : "no",
               windows ? (long)CFArrayGetCount(windows) : -1L, keys ? "yes" : "no");
        return 0;
    }
    if (!strcmp(what, "console")) {
        uid_t uid = 0;
        gid_t gid = 0;
        char text[256] = "";
        CFStringRef name = SCDynamicStoreCopyConsoleUser(NULL, &uid, &gid);
        if (!name) return printf("nobody\n"), 0;
        CFStringGetCString(name, text, sizeof text, kCFStringEncodingUTF8);
        return printf("\"%s\" user %u group %u\n", text, uid, gid), 0;
    }
    if (!strcmp(what, "responsible") && argc > 2) {
        pid_t (*of)(pid_t) = dlsym(RTLD_DEFAULT, "responsibility_get_pid_responsible_for_pid");
        pid_t pid = of ? of(atoi(argv[2])) : -1;
        char path[PROC_PIDPATHINFO_MAXSIZE] = "";
        if (pid > 0) proc_pidpath(pid, path, sizeof path);
        return printf("%d %s\n", pid, path), 0;
    }
    return fprintf(stderr, "see the top of probe.c\n"), 2;
}
