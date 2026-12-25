// Types a name and a password at the login window that asks for both.
import CoreGraphics
import Foundation

func press(_ code: CGKeyCode, _ text: String? = nil) {
    for down in [true, false] {
        let event = CGEvent(keyboardEventSource: nil, virtualKey: code, keyDown: down)!
        if let text = text { event.keyboardSetUnicodeString(stringLength: text.utf16.count, unicodeString: Array(text.utf16)) }
        event.post(tap: .cghidEventTap)
        usleep(40000)
    }
}

func type(_ text: String) { for letter in text { press(0, String(letter)) } }

print("may type:", CGPreflightPostEventAccess())
type(CommandLine.arguments[1])
press(48) // Tab
usleep(300000)
type(CommandLine.arguments[2])
press(36) // Return
