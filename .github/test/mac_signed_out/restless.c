/* Starts itself anew and ends, all the time, for a minute at most. */
#include <time.h>
#include <unistd.h>
int main(void) {
    time_t end = time(0) + 60;
    for (;;) {
        pid_t pid = fork();
        if (pid > 0) _exit(0);
        if (pid < 0) usleep(100);
        if (time(0) > end) _exit(0);
    }
}
