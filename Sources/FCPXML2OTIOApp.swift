import AppKit
import SwiftUI

final class AppDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        true
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        Task { @MainActor in
            AppState.shared.handleIncomingURLs(urls, fromExternalOpen: true)
            NSApp.activate(ignoringOtherApps: true)
        }
    }
}

@main
struct FCPXML2OTIOApp: App {
    @NSApplicationDelegateAdaptor(AppDelegate.self) var appDelegate
    @StateObject private var state = AppState.shared

    var body: some Scene {
        Window("FCPXML → Resolve OTIO", id: "main") {
            ContentView(state: state)
        }
        .defaultSize(width: 980, height: 700)
        .commands {
            CommandGroup(replacing: .newItem) {
                Button("打开 FCPXML / FCPXMLD...") {
                    state.chooseInputFiles()
                }
                .keyboardShortcut("o", modifiers: .command)
            }
        }
    }
}
