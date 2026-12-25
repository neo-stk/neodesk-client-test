/* allowed <account>: whether macOS would let the account sign in, as its
 * directory service says it. */
#include <OpenDirectory/OpenDirectory.h>
#include <stdio.h>

static void say(const char *what, CFTypeRef value) {
    char text[1024] = "";
    CFStringRef words = value ? CFCopyDescription(value) : NULL;
    if (words) {
        CFStringGetCString(words, text, sizeof text, kCFStringEncodingUTF8);
        CFRelease(words);
    }
    printf("%s: %s\n", what, text);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    CFErrorRef error = NULL;
    ODNodeRef node = ODNodeCreateWithNodeType(NULL, kODSessionDefault, kODNodeTypeAuthentication, &error);
    if (!node) return say("no node", error), 3;
    CFStringRef name = CFStringCreateWithCString(NULL, argv[1], kCFStringEncodingUTF8);
    ODRecordRef record = ODNodeCopyRecord(node, kODRecordTypeUsers, name, NULL, &error);
    if (!record) return say("no record", error), 3;
    error = NULL;
    bool allowed = ODRecordAuthenticationAllowed(record, &error);
    printf("allowed %d\n", allowed);
    if (error) {
        printf("code %ld\n", (long)CFErrorGetCode(error));
        say("why", error);
    }
    return !allowed;
}
