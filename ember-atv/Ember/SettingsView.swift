import SwiftUI

struct SettingsView: View {
    @EnvironmentObject var store: Store
    @EnvironmentObject var notices: Notices
    @AppStorage("feed") private var feed = ""
    @AppStorage("hdrOutput") private var hdrOutput = true
    @AppStorage("engineKS") private var engineKS = true

    var body: some View {
        NavigationStack {
            HStack(alignment: .top, spacing: 80) {
                VStack(spacing: 24) {
                    Flame().frame(width: 120, height: 155)
                    Text("Ember").font(.ember(60, .bold)).foregroundStyle(Theme.accent)
                    Text("Version \(Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "")")
                        .font(.ember(19)).foregroundStyle(Theme.muted)
                }
                .frame(width: 520)
                .padding(.top, 60)

                List {
                    Section {
                        TextField("lucapi address", text: $feed, prompt: Text(API.defaultFeed))
                            .keyboardType(.URL)
                            .autocorrectionDisabled()
                            .textInputAutocapitalization(.never)
                    } header: { Text("lucapi") } footer: {
                        Text("Your rows, where you are in everything, and the stream picker all come from here. Leave it empty for \(API.defaultFeed).")
                    }
                    Section("AIOStreams") {
                        HStack {
                            Text(store.aio.isEmpty ? "Not linked yet" : "Linked, from lucapi")
                            Spacer()
                            Image(systemName: store.aio.isEmpty ? "exclamationmark.triangle" : "checkmark.circle.fill")
                                .foregroundStyle(store.aio.isEmpty ? .yellow : Theme.accent)
                        }
                        if store.aio.isEmpty {
                            Text("Open Ember PC once: it shares the link with your TVs through lucapi.").font(.ember(19)).foregroundStyle(Theme.muted)
                        }
                    }
                    Section {
                        Toggle("HDR output", isOn: $hdrOutput)
                        Toggle("Omni's player (KSPlayer)", isOn: $engineKS)
                    } header: { Text("Picture") } footer: {
                        Text("HDR output on (best): HDR and Dolby Vision go to the TV as HDR, at full quality. Needs Match Content > Match Dynamic Range on in the Apple TV's Video and Audio settings. Off: converted to a normal picture.\n\nOmni's player on: films play through KSPlayer, the player Omni uses (Apple's own decoding and display: HDR highlights and frame timing as in Omni). Off: Ember's original player (mpv). YouTube always uses the original player.")
                    }
                    Section {
                        Button("Test notifications") {
                            notices.say("Test: in 1h 00m  ·  Shift: MOTD at 18:30", level: 1)
                            notices.showCat("Test: Winnie came in")
                        }
                    } header: { Text("Notifications") } footer: {
                        Text("Calendar alerts show top right and the cats top left, while Ember is open (including over the player). tvOS doesn't let apps show anything over other apps.")
                    }
                    Section("What Ember last did") {
                        let steps = Array(Diag.lastSteps(25).reversed())
                        ForEach(steps.indices, id: \.self) { i in
                            Text(steps[i]).font(.system(size: 16, design: .monospaced)).lineLimit(2)
                        }
                    }
                    Section {
                        Button("Reload everything") { Task { await store.loadHome() } }
                    } footer: {
                        Text("Plays and progress are reported as \"\(API.deviceName)\", so Ember PC and Ember TV can carry on where you stopped.")
                    }
                }
                .frame(maxWidth: 1000)
            }.tabRoot()
            .padding(.horizontal, 90)
            .background { AmbientBackground() }
        }
    }
}
