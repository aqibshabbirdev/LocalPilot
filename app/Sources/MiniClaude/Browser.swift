import AppKit
import SwiftUI
import WebKit

/// The app's built-in browser. You can browse in it, and the assistant can open and read pages through it.
@MainActor
final class BrowserModel: NSObject, ObservableObject, WKNavigationDelegate {
    let webView: WKWebView
    @Published var urlText = ""
    @Published var title = ""
    @Published var isLoading = false
    @Published var canGoBack = false
    @Published var canGoForward = false

    private var waiters: [UUID: () -> Void] = [:]

    override init() {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        webView = WKWebView(frame: .zero, configuration: config)
        super.init()
        webView.navigationDelegate = self
        webView.allowsBackForwardNavigationGestures = true
        webView.allowsMagnification = true
    }

    // MARK: user browsing

    func load(_ input: String) {
        var s = input.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !s.isEmpty else { return }
        if !s.contains("://") {
            if s.contains(".") && !s.contains(" ") {
                s = "https://" + s
            } else {
                s = "https://duckduckgo.com/?q=" + (s.addingPercentEncoding(withAllowedCharacters: .urlQueryAllowed) ?? s)
            }
        }
        guard let url = URL(string: s) else { return }
        webView.load(URLRequest(url: url))
        refresh()
    }

    func reloadOrStop() {
        if isLoading { webView.stopLoading() } else { webView.reload() }
    }
    func back() { webView.goBack() }
    func forward() { webView.goForward() }
    func openInDefaultBrowser() { if let u = webView.url { NSWorkspace.shared.open(u) } }

    // MARK: assistant access

    func openForAgent(_ url: String, completion: @escaping (String) -> Void) {
        load(url)
        waitForLoad { [weak self] in self?.readPage(completion: completion) }
    }

    func readPage(completion: @escaping (String) -> Void) {
        guard webView.url != nil else {
            completion("No page is open in the browser.")
            return
        }
        let js = """
        (() => {
          const clean = s => s.replace(/\\s+/g, ' ').trim();
          const links = Array.from(document.querySelectorAll('a[href]'))
            .filter(a => clean(a.innerText) && a.href.startsWith('http'))
            .slice(0, 40)
            .map(a => '- ' + clean(a.innerText).slice(0, 80) + ' — ' + a.href);
          const body = document.body ? document.body.innerText : '';
          return 'URL: ' + location.href + '\\nTitle: ' + document.title + '\\n\\n' + body.slice(0, 8000)
            + (links.length ? '\\n\\nLinks:\\n' + links.join('\\n') : '');
        })()
        """
        webView.evaluateJavaScript(js) { result, error in
            completion((result as? String) ?? "ERROR: could not read the page (\(error?.localizedDescription ?? "unknown")).")
        }
    }

    private func waitForLoad(timeout: Double = 20, _ done: @escaping () -> Void) {
        let id = UUID()
        waiters[id] = done
        DispatchQueue.main.asyncAfter(deadline: .now() + timeout) { [weak self] in
            MainActor.assumeIsolated { self?.waiters.removeValue(forKey: id)?() }
        }
    }

    private func pageSettled() {
        let pending = waiters
        waiters = [:]
        guard !pending.isEmpty else { return }
        // give JavaScript-heavy pages a moment to render their text
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.8) { pending.values.forEach { $0() } }
    }

    private func refresh() {
        urlText = webView.url?.absoluteString ?? urlText
        title = webView.title ?? ""
        isLoading = webView.isLoading
        canGoBack = webView.canGoBack
        canGoForward = webView.canGoForward
    }

    // MARK: WKNavigationDelegate

    func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) { refresh() }
    func webView(_ webView: WKWebView, didCommit navigation: WKNavigation!) { refresh() }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        refresh()
        pageSettled()
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }

    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        failed(error)
    }

    private func failed(_ error: Error) {
        refresh()
        if (error as NSError).code == NSURLErrorCancelled { return }   // replaced by a newer load
        let pending = waiters
        waiters = [:]
        pending.values.forEach { $0() }
    }
}

struct WebViewRepresentable: NSViewRepresentable {
    let webView: WKWebView
    func makeNSView(context: Context) -> WKWebView { webView }
    func updateNSView(_ nsView: WKWebView, context: Context) {}
}

struct BrowserPane: View {
    @ObservedObject var browser: BrowserModel
    var onAddToChat: () -> Void = {}
    @State private var address = ""

    var body: some View {
        VStack(spacing: 0) {
            HStack(spacing: 6) {
                Button(action: browser.back) { Image(systemName: "chevron.left") }
                    .disabled(!browser.canGoBack)
                Button(action: browser.forward) { Image(systemName: "chevron.right") }
                    .disabled(!browser.canGoForward)
                Button(action: browser.reloadOrStop) {
                    Image(systemName: browser.isLoading ? "xmark" : "arrow.clockwise")
                }
                .disabled(browser.urlText.isEmpty)

                TextField("Search or enter address", text: $address)
                    .textFieldStyle(.roundedBorder)
                    .onSubmit { browser.load(address) }

                Button(action: onAddToChat) {
                    Label("Add to chat", systemImage: "plus.bubble")
                        .labelStyle(.titleAndIcon)
                        .font(.system(size: 12, weight: .medium))
                }
                .help("Attach this page's text to your next message")
                .disabled(browser.urlText.isEmpty || browser.isLoading)

                Button(action: browser.openInDefaultBrowser) { Image(systemName: "safari") }
                    .help("Open in your default browser")
                    .disabled(browser.urlText.isEmpty)
            }
            .buttonStyle(.borderless)
            .padding(8)

            ProgressView(value: browser.isLoading ? 0.6 : 1)
                .progressViewStyle(.linear)
                .opacity(browser.isLoading ? 1 : 0)
                .frame(height: 2)

            Divider()

            ZStack {
                WebViewRepresentable(webView: browser.webView)
                if browser.urlText.isEmpty {
                    VStack(spacing: 10) {
                        Image(systemName: "globe").font(.system(size: 34)).foregroundStyle(Theme.accent)
                        Text("Built-in browser").font(.system(size: 17, weight: .medium, design: .serif))
                        Text("Type an address or search above.\nYou can also ask the assistant to open or read pages.")
                            .multilineTextAlignment(.center)
                            .font(.system(size: 12.5))
                            .foregroundStyle(Theme.muted)
                    }
                    .frame(maxWidth: .infinity, maxHeight: .infinity)
                    .background(Theme.background)
                }
            }
        }
        .onChange(of: browser.urlText) { address = browser.urlText }
        .onAppear { address = browser.urlText }
    }
}
