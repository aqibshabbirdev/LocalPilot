//! The chat window: sidebar with chats, the conversation, tool steps, permission buttons, composer.

mod settings;

use crate::engine::{log_path, Engine};
use crate::terminal::Terminal;
use eframe::egui::{self, Align, Color32, FontId, Frame, Layout, Margin, RichText, ScrollArea, Sense, Stroke, TextStyle, Vec2};
use egui_commonmark::{CommonMarkCache, CommonMarkViewer};
use serde_json::{json, Value};

use crate::theme::{self, palette, Palette};

// ───────────────────────── chat model ─────────────────────────
#[derive(Clone, PartialEq)]
enum Kind {
    User,
    Assistant,
    Tool,
    Notice,
    Ask,
    Subagent,
}

/// One question the assistant asked with ask_user.
#[derive(Clone)]
struct Question {
    question: String,
    options: Vec<String>,
    multi: bool,
    picked: Vec<usize>,
    other: String,
}

#[derive(Clone)]
struct Item {
    kind: Kind,
    text: String,
    reasoning: String,
    stats: String,
    attachments: Vec<String>,
    tool_id: String,
    tool_name: String,
    tool_args: String,
    result: Option<String>,
    is_error: bool,
    permission_id: Option<String>,
    permission_reason: String,
    queued: bool,               // a message typed while the assistant was working, not read yet
    ask_id: Option<String>,     // Ask: waiting for answers
    questions: Vec<Question>,
    deny_reason: Option<String>, // permission: "Deny with reason" box is open
    sub_lines: Vec<String>,     // Subagent: tool steps
    done: bool,
}

impl Item {
    fn new(kind: Kind) -> Item {
        Item {
            kind,
            text: String::new(),
            reasoning: String::new(),
            stats: String::new(),
            attachments: vec![],
            tool_id: String::new(),
            tool_name: String::new(),
            tool_args: String::new(),
            result: None,
            is_error: false,
            permission_id: None,
            permission_reason: String::new(),
            queued: false,
            ask_id: None,
            questions: vec![],
            deny_reason: None,
            sub_lines: vec![],
            done: false,
        }
    }
    fn text(kind: Kind, t: &str) -> Item {
        let mut i = Item::new(kind);
        i.text = t.to_string();
        i
    }
}

struct ChatSummary {
    id: String,
    title: String,
}

struct ModelRow {
    key: String, // what to send to set_model
    label: String,
    detail: String,
    current: bool,
    fits: bool,
    remote: bool,
    source: String, // downloaded | folder | gguf | remote
    path: String,
    size_gb: f64,
    tools: bool,
    why: String,
}

struct Recommended {
    name: String,
    label: String,
    about: String,
    size_gb: f64,
    fits: bool,
    downloaded: bool,
}

struct Probe {
    ok: bool,
    host: String,
    models: Vec<String>,
    error: String,
}

#[derive(Default)]
struct ContextInfo {
    tokens: i64,
    setting: i64,
    auto: i64,
    safe: i64,
    model_max: i64,
    note: String,
    options: Vec<(i64, f64, bool, String)>, // tokens, gb, fits, why
}

/// An MCP server from Settings → MCP (what the engine reports).
#[derive(Clone)]
struct McpServer {
    name: String,
    kind: String, // command | url
    target: String,
    state: String, // connected | starting | error | off | stopped
    error: String,
    env: Vec<String>,
    headers: Vec<String>,
    tools: Vec<(String, String)>,
}

/// The add / edit form for an MCP server.
#[derive(Default, Clone)]
struct McpForm {
    old_name: String,
    name: String,
    is_url: bool,
    command_line: String,
    url: String,
    pairs: String, // env (KEY=value) or headers (Key: value), one per line
}

/// Fields of the "Connect to a Server" form and other Settings inputs.
struct SettingsUi {
    open: bool,
    connect_open: bool,
    host: String,
    port: String,
    remote_model: String,
    remote_ctx: i64,
    remote_name: String,
    testing: bool,
    custom_hf: String,
    memory_draft: String,
    memory_loaded: bool,
    tab: usize,
    mcp_form: Option<McpForm>,
    mcp_confirm_remove: Option<String>,
}

impl Default for SettingsUi {
    fn default() -> Self {
        SettingsUi {
            open: false,
            connect_open: false,
            host: String::new(),
            port: "11434".into(),
            remote_model: String::new(),
            remote_ctx: 32768,
            remote_name: String::new(),
            testing: false,
            custom_hf: String::new(),
            memory_draft: String::new(),
            memory_loaded: false,
            tab: 0,
            mcp_form: None,
            mcp_confirm_remove: None,
        }
    }
}

/// A command the assistant ran with its bash tool (shown in the terminal panel).
struct TermCmd {
    id: String,
    command: String,
    output: String,
    running: bool,
    exit: Option<i64>,
    background: bool,
}

struct Attachment {
    name: String,
    path: String,
    text: String,
}

pub struct App {
    engine: Engine,
    chats: Vec<ChatSummary>,
    current: Option<String>,
    items: Vec<Item>,
    busy: bool,
    state: String,
    detail: String,
    model: String,
    cwd: String,
    yolo: bool,
    mode: String,   // strict | auto | yolo
    effort: String, // auto | off | low | medium | high
    context_pct: i64,
    context_tokens: i64,
    models: Vec<ModelRow>,
    input: String,
    attachments: Vec<Attachment>,
    error: Option<String>,
    todos: Vec<(String, String)>,
    md: CommonMarkCache,
    scroll_to_end: bool,
    recommended: Vec<Recommended>,
    model_kind: String, // "mlx" or "gguf": what "Get a model" downloads on this computer
    ssh_hosts: Vec<String>,
    probe: Option<Probe>,
    context: ContextInfo,
    memory: String,
    limit_gb: f64,
    mcp: Vec<McpServer>,
    mcp_path: String,
    mcp_note: Option<(String, bool)>, // text, is_error
    settings: SettingsUi,
    show_terminal: bool,
    term_tab: usize, // 0 = shell, 1 = Claude's commands
    terminal: Option<Terminal>,
    term_error: Option<String>,
    cmds: Vec<TermCmd>,
    user_name: String,
    greeting: String,
    copied: Option<(usize, f64)>,
}

/// The person's display name (for the greeting and the profile button).
fn user_name() -> String {
    let mut name = String::new();
    if cfg!(target_os = "macos") {
        if let Ok(o) = std::process::Command::new("id").arg("-F").output() {
            name = String::from_utf8_lossy(&o.stdout).trim().to_string();
        }
    }
    if name.is_empty() {
        name = std::env::var("USER").or_else(|_| std::env::var("USERNAME")).unwrap_or_default();
    }
    let mut c = name.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => "there".into(),
    }
}

/// "Good morning" / "Good afternoon" / "Good evening" from the local clock.
fn greeting_word() -> String {
    let hour = if cfg!(windows) {
        let mut c = std::process::Command::new("powershell");
        c.args(["-NoProfile", "-Command", "(Get-Date).Hour"]);
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            c.creation_flags(0x0800_0000); // no console window flashing up at start
        }
        c.output().ok()
    } else {
        std::process::Command::new("date").arg("+%H").output().ok()
    }
    .and_then(|o| String::from_utf8_lossy(&o.stdout).trim().parse::<u32>().ok());
    match hour {
        Some(h) if h >= 5 && h < 12 => "Good morning".into(),
        Some(h) if h >= 12 && h < 18 => "Good afternoon".into(),
        Some(_) => "Good evening".into(),
        None => "Hello".into(),
    }
}

fn s(v: &Value, k: &str) -> String {
    v.get(k).and_then(|x| x.as_str()).unwrap_or("").to_string()
}

impl App {
    pub fn new(cc: &eframe::CreationContext) -> App {
        let ctx = cc.egui_ctx.clone();
        let mut engine = Engine::start(move || ctx.request_repaint());
        theme::install_fonts(&cc.egui_ctx);
        theme::install_style(&cc.egui_ctx);
        let error = engine.start_error.clone();
        // tell the engine this window can show multiple-choice questions
        engine.send(json!({"cmd": "hello", "features": ["ask"]}));
        App {
            engine,
            chats: vec![],
            current: None,
            items: vec![],
            busy: false,
            state: if error.is_some() { "error".into() } else { "starting".into() },
            detail: error.clone().unwrap_or_else(|| "Starting engine…".into()),
            model: String::new(),
            cwd: String::new(),
            yolo: false,
            mode: "strict".into(),
            effort: "auto".into(),
            context_pct: 0,
            context_tokens: 0,
            models: vec![],
            input: String::new(),
            attachments: vec![],
            error,
            todos: vec![],
            md: CommonMarkCache::default(),
            scroll_to_end: false,
            recommended: vec![],
            model_kind: String::new(),
            ssh_hosts: vec![],
            probe: None,
            context: ContextInfo::default(),
            memory: String::new(),
            limit_gb: 0.0,
            mcp: vec![],
            mcp_path: String::new(),
            mcp_note: None,
            settings: SettingsUi::default(),
            show_terminal: false,
            term_tab: 0,
            terminal: None,
            term_error: None,
            cmds: vec![],
            user_name: user_name(),
            greeting: greeting_word(),
            copied: None,
        }
    }

    fn model_label(&self) -> String {
        if let Some(m) = self.models.iter().find(|m| m.current) {
            return m.label.clone();
        }
        let last = self.model.rsplit('/').next().unwrap_or(&self.model);
        last.replace(".gguf", "").replace("-4bit", "").replace("-Instruct", "")
    }

    // ───────── actions ─────────
    fn new_chat(&mut self) {
        if self.busy {
            return;
        }
        self.current = None;
        self.items.clear();
        self.todos.clear();
        self.context_pct = 0;
    }

    fn open_chat(&mut self, id: &str) {
        if self.current.as_deref() == Some(id) {
            return;
        }
        if self.busy {
            self.engine.send(json!({"cmd": "stop"}));
        }
        self.current = Some(id.to_string());
        self.items.clear();
        self.todos.clear();
        self.engine.send(json!({"cmd": "open_chat", "id": id}));
    }

    fn send_message(&mut self) {
        let text = self.input.trim().to_string();
        if self.busy && !text.is_empty() && !text.starts_with('/') {
            // steer: the assistant reads it at its next step
            let mut user = Item::text(Kind::User, &text);
            user.queued = true;
            self.items.push(user);
            self.engine.send(json!({"cmd": "steer", "text": text}));
            self.input.clear();
            self.scroll_to_end = true;
            return;
        }
        if (text.is_empty() && self.attachments.is_empty()) || self.busy || self.state != "ready" {
            return;
        }
        let id = self.current.clone().unwrap_or_else(|| {
            let t = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
            format!("{:012x}", t & 0xffff_ffff_ffff)
        });
        self.current = Some(id.clone());
        let mut user = Item::text(Kind::User, &text);
        user.attachments = self.attachments.iter().map(|a| a.name.clone()).collect();
        self.items.push(user);
        self.items.push(Item::new(Kind::Assistant));
        let atts: Vec<Value> = self
            .attachments
            .drain(..)
            .map(|a| json!({"name": a.name, "path": a.path, "text": a.text}))
            .collect();
        self.engine.send(json!({"cmd": "send", "chat_id": id, "text": text, "attachments": atts}));
        self.input.clear();
        self.busy = true;
        self.error = None;
        self.scroll_to_end = true;
    }

    fn pick_folder(&mut self) {
        let mut dlg = rfd::FileDialog::new();
        if !self.cwd.is_empty() {
            dlg = dlg.set_directory(&self.cwd);
        }
        if let Some(p) = dlg.pick_folder() {
            self.engine.send(json!({"cmd": "set_cwd", "path": p.to_string_lossy()}));
        }
    }

    fn attach_files(&mut self) {
        if let Some(paths) = rfd::FileDialog::new().pick_files() {
            for p in paths {
                let name = p.file_name().map(|n| n.to_string_lossy().to_string()).unwrap_or_default();
                match std::fs::read(&p) {
                    // PDFs: the engine pulls the text out
                    Ok(bytes) if bytes.starts_with(b"%PDF") && bytes.len() <= 100_000_000 => {
                        self.attachments.push(Attachment { name, path: p.to_string_lossy().to_string(), text: String::new() })
                    }
                    Ok(bytes) if bytes.len() <= 5_000_000 && !bytes.iter().take(8000).any(|b| *b == 0) => {
                        self.attachments.push(Attachment {
                            name,
                            path: p.to_string_lossy().to_string(),
                            text: String::from_utf8_lossy(&bytes).to_string(),
                        })
                    }
                    _ => self.error = Some(format!("{name}: only text, code and PDF files can be attached here.")),
                }
            }
        }
    }

    fn answer(&mut self, pid: &str, decision: Value) {
        for it in self.items.iter_mut() {
            if it.permission_id.as_deref() == Some(pid) {
                it.permission_id = None;
                it.deny_reason = None;
            }
        }
        self.engine.send(json!({"cmd": "permission", "id": pid, "decision": decision}));
    }

    /// Answers to an ask_user card (None = skipped).
    fn answer_questions(&mut self, idx: usize, skip: bool) {
        let Some(it) = self.items.get_mut(idx) else { return };
        let Some(id) = it.ask_id.take() else { return };
        let answers: Value = if skip {
            Value::Null
        } else {
            Value::Array(
                it.questions
                    .iter()
                    .map(|q| {
                        let mut parts: Vec<String> = q.picked.iter().map(|&k| q.options[k].clone()).collect();
                        if !q.other.trim().is_empty() {
                            parts.push(q.other.trim().to_string());
                        }
                        Value::String(if parts.is_empty() { "(no answer)".into() } else { parts.join(", ") })
                    })
                    .collect(),
            )
        };
        it.done = true;
        it.text = if skip { "Skipped".into() } else { answers.as_array().unwrap().iter().filter_map(|a| a.as_str()).collect::<Vec<_>>().join(" · ") };
        self.engine.send(json!({"cmd": "answer", "id": id, "answers": answers}));
    }

    fn set_mode(&mut self, mode: &str) {
        self.mode = mode.to_string();
        self.engine.send(json!({"cmd": "set_mode", "mode": mode}));
    }

    // ───────── events from the engine ─────────
    fn handle_events(&mut self) {
        while let Ok(ev) = self.engine.events.try_recv() {
            let t = s(&ev, "type");
            if let Some(cid) = ev.get("chat_id").and_then(|c| c.as_str()) {
                if Some(cid) != self.current.as_deref() {
                    continue; // another chat's stream
                }
            }
            match t.as_str() {
                "status" => {
                    self.state = s(&ev, "state");
                    self.detail = s(&ev, "detail");
                    let m = s(&ev, "model");
                    if !m.is_empty() {
                        self.model = m;
                    }
                    let c = s(&ev, "cwd");
                    if !c.is_empty() {
                        self.cwd = c;
                    }
                    self.yolo = ev.get("yolo").and_then(|y| y.as_bool()).unwrap_or(self.yolo);
                    let m = s(&ev, "mode");
                    if !m.is_empty() {
                        self.mode = m;
                    }
                    let e = s(&ev, "effort");
                    if !e.is_empty() {
                        self.effort = e;
                    }
                    if let Some(c) = ev.get("context").filter(|c| c.get("tokens").is_some()) {
                        self.context_tokens = c["tokens"].as_i64().unwrap_or(0);
                        self.context = ContextInfo {
                            tokens: self.context_tokens,
                            setting: c["setting"].as_i64().unwrap_or(0),
                            auto: c["auto"].as_i64().unwrap_or(0),
                            safe: c["safe"].as_i64().unwrap_or(0),
                            model_max: c["model_max"].as_i64().unwrap_or(0),
                            note: s(c, "note"),
                            options: c["options"]
                                .as_array()
                                .map(|a| {
                                    a.iter()
                                        .map(|o| {
                                            (
                                                o["tokens"].as_i64().unwrap_or(0),
                                                o["gb"].as_f64().unwrap_or(0.0),
                                                o["fits"].as_bool().unwrap_or(false),
                                                s(o, "why"),
                                            )
                                        })
                                        .collect()
                                })
                                .unwrap_or_default(),
                        };
                    }
                }
                "chats" => {
                    self.chats = ev["chats"]
                        .as_array()
                        .map(|a| a.iter().map(|c| ChatSummary { id: s(c, "id"), title: s(c, "title") }).collect())
                        .unwrap_or_default();
                }
                "chat" => {
                    if Some(s(&ev, "id").as_str()) == self.current.as_deref() {
                        self.items = build_items(ev["messages"].as_array().cloned().unwrap_or_default());
                        self.context_pct = ev["context_pct"].as_i64().unwrap_or(0);
                        self.scroll_to_end = true;
                    }
                }
                "models" => {
                    self.models = ev["models"]
                        .as_array()
                        .map(|a| {
                            a.iter()
                                .map(|m| {
                                    let source = s(m, "source");
                                    let key = if source == "folder" || source == "gguf" { s(m, "path") } else { s(m, "name") };
                                    ModelRow {
                                        key,
                                        label: s(m, "label"),
                                        detail: s(m, "detail"),
                                        current: m["current"].as_bool().unwrap_or(false),
                                        fits: m["fits"].as_bool().unwrap_or(true),
                                        remote: source == "remote",
                                        path: s(m, "path"),
                                        size_gb: m["size_gb"].as_f64().unwrap_or(0.0),
                                        tools: m["tools"].as_bool().unwrap_or(true),
                                        why: s(m, "why"),
                                        source,
                                    }
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                    self.recommended = ev["recommended"]
                        .as_array()
                        .map(|a| {
                            a.iter()
                                .map(|r| Recommended {
                                    name: s(r, "name"),
                                    label: s(r, "label"),
                                    about: s(r, "about"),
                                    size_gb: r["size_gb"].as_f64().unwrap_or(0.0),
                                    fits: r["fits"].as_bool().unwrap_or(true),
                                    downloaded: r["downloaded"].as_bool().unwrap_or(false),
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                    if let Some(h) = ev["ssh_hosts"].as_array() {
                        self.ssh_hosts = h.iter().filter_map(|x| x.as_str().map(String::from)).collect();
                    }
                    self.limit_gb = ev["limit_gb"].as_f64().unwrap_or(self.limit_gb);
                    self.model_kind = s(&ev, "kind");
                }
                "remote_probe" => {
                    let models: Vec<String> = ev["models"]
                        .as_array()
                        .map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect())
                        .unwrap_or_default();
                    // pick a sensible default model: a "-32k" variant if there is one
                    if self.settings.remote_model.is_empty() || !models.contains(&self.settings.remote_model) {
                        self.settings.remote_model =
                            models.iter().find(|m| m.contains("32k")).or(models.first()).cloned().unwrap_or_default();
                    }
                    self.settings.testing = false;
                    self.probe = Some(Probe {
                        ok: ev["ok"].as_bool().unwrap_or(false),
                        host: s(&ev, "ssh_host"),
                        models,
                        error: s(&ev, "error"),
                    });
                }
                "mcp" => {
                    self.mcp_path = s(&ev, "path");
                    self.mcp = ev["servers"]
                        .as_array()
                        .map(|a| {
                            a.iter()
                                .map(|m| {
                                    let strs = |k: &str| {
                                        m[k].as_array().map(|x| x.iter().filter_map(|v| v.as_str().map(String::from)).collect()).unwrap_or_default()
                                    };
                                    McpServer {
                                        name: s(m, "name"),
                                        kind: s(m, "kind"),
                                        target: s(m, "target"),
                                        state: s(m, "state"),
                                        error: s(m, "error"),
                                        env: strs("env"),
                                        headers: strs("headers"),
                                        tools: m["tools"]
                                            .as_array()
                                            .map(|t| t.iter().map(|x| (s(x, "name"), s(x, "description"))).collect())
                                            .unwrap_or_default(),
                                    }
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                }
                "mcp_note" => self.mcp_note = Some((s(&ev, "text"), ev["error"].as_bool().unwrap_or(false))),
                "memory" => {
                    self.memory = s(&ev, "text");
                    self.settings.memory_draft = self.memory.clone();
                    self.settings.memory_loaded = true;
                }
                "reasoning" => self.append_assistant("", &s(&ev, "text")),
                "text" => self.append_assistant(&s(&ev, "text"), ""),
                "replace_text" => {
                    // the engine tidied the final answer (e.g. dropped an apology for a check you never saw)
                    if let Some(it) = self.items.iter_mut().rev().find(|i| i.kind == Kind::Assistant && !i.text.is_empty()) {
                        it.text = s(&ev, "text");
                    }
                }
                "usage" => {
                    if let Some(i) = self.items.iter().rposition(|i| i.kind == Kind::Assistant) {
                        let out = ev["completion_tokens"].as_i64().unwrap_or(0);
                        self.items[i].stats = match ev["tps"].as_f64() {
                            Some(tps) => format!("{out} tokens · {tps:.0} tok/s"),
                            None => format!("{out} tokens"),
                        };
                    }
                    if let Some(p) = ev["context_pct"].as_i64() {
                        self.context_pct = p;
                    }
                }
                "tool_start" => {
                    self.items.retain(|i| !(i.kind == Kind::Assistant && i.text.is_empty() && i.reasoning.is_empty()));
                    let mut it = Item::new(Kind::Tool);
                    it.tool_id = s(&ev, "id");
                    it.tool_name = s(&ev, "name");
                    it.tool_args = s(&ev, "args");
                    if it.tool_name == "bash" {
                        let args: Value = serde_json::from_str(&it.tool_args).unwrap_or(json!({}));
                        let cmd = args["command"].as_str().or(args["cmd"].as_str()).unwrap_or("").to_string();
                        self.cmds.push(TermCmd {
                            id: it.tool_id.clone(),
                            command: cmd,
                            output: String::new(),
                            running: true,
                            exit: None,
                            background: false,
                        });
                    }
                    self.items.push(it);
                }
                "permission" => {
                    if let Some(i) = self.items.iter().rposition(|i| i.kind == Kind::Tool && i.result.is_none()) {
                        self.items[i].permission_id = Some(s(&ev, "id"));
                        self.items[i].permission_reason = s(&ev, "reason");
                    }
                }
                "tool_end" => {
                    let id = s(&ev, "id");
                    if let Some(c) = self.cmds.iter_mut().rev().find(|c| c.id == id) {
                        let mut out = s(&ev, "result");
                        c.background = out.starts_with("status: running");
                        let mut code = if out.starts_with("ERROR") || out.starts_with("The user denied") { 1 } else { 0 };
                        if let Some(pos) = out.rfind("[exit code ") {
                            code = out[pos + 11..].trim_end_matches(|ch: char| ch == ']' || ch.is_whitespace()).parse().unwrap_or(code);
                            out.truncate(pos);
                        }
                        c.output = out.trim_end().to_string();
                        c.running = false;
                        c.exit = Some(code);
                    }
                    if let Some(i) = self.items.iter().rposition(|i| i.tool_id == id) {
                        self.items[i].result = Some(s(&ev, "result"));
                        self.items[i].is_error = ev["error"].as_bool().unwrap_or(false);
                        self.items[i].permission_id = None;
                    }
                }
                "ask" => {
                    self.items.retain(|i| !(i.kind == Kind::Assistant && i.text.is_empty() && i.reasoning.is_empty()));
                    let mut it = Item::new(Kind::Ask);
                    it.ask_id = Some(s(&ev, "id"));
                    it.questions = ev["questions"]
                        .as_array()
                        .map(|a| {
                            a.iter()
                                .map(|q| Question {
                                    question: s(q, "question"),
                                    options: q["options"]
                                        .as_array()
                                        .map(|o| o.iter().filter_map(|x| x.as_str().map(String::from)).collect())
                                        .unwrap_or_default(),
                                    multi: q["multi_select"].as_bool().unwrap_or(false),
                                    picked: vec![],
                                    other: String::new(),
                                })
                                .collect()
                        })
                        .unwrap_or_default();
                    self.items.push(it);
                }
                "subagent" => match s(&ev, "state").as_str() {
                    "start" => {
                        let mut it = Item::text(Kind::Subagent, &s(&ev, "task"));
                        it.tool_name = s(&ev, "name");
                        self.items.push(it);
                    }
                    st => {
                        if let Some(it) = self.items.iter_mut().rev().find(|i| i.kind == Kind::Subagent && !i.done) {
                            if st == "tool" {
                                let args: Value = serde_json::from_str(&s(&ev, "args")).unwrap_or(json!({}));
                                let what = ["command", "path", "pattern", "query", "url"]
                                    .iter()
                                    .find_map(|k| args[*k].as_str().map(String::from))
                                    .unwrap_or_default();
                                it.sub_lines.push(format!("{}  {}", s(&ev, "tool"), what));
                            } else {
                                it.done = true;
                            }
                        }
                    }
                },
                "steered" => {
                    let text = s(&ev, "text");
                    if let Some(it) = self.items.iter_mut().find(|i| i.queued && i.text == text) {
                        it.queued = false;
                    }
                }
                "followup" => {
                    // a queued message (or the next /goal round) starts a new turn
                    let text = s(&ev, "text");
                    self.items.retain(|i| !(i.kind == Kind::Assistant && i.text.is_empty() && i.reasoning.is_empty()));
                    if let Some(k) = self.items.iter().position(|i| i.queued && i.text == text) {
                        let mut it = self.items.remove(k);
                        it.queued = false;
                        self.items.push(it);
                    } else if !text.is_empty() {
                        self.items.push(Item::text(Kind::User, &text));
                    }
                    self.items.push(Item::new(Kind::Assistant));
                    self.busy = true;
                }
                "notice" => {
                    let keep = ev["keep"].as_bool().unwrap_or(false);
                    if !keep && self.items.last().map(|i| i.kind == Kind::Assistant).unwrap_or(false) {
                        self.items.pop(); // the harness rejected that answer
                    }
                    self.items.push(Item::new(Kind::Assistant));
                }
                "todos" => {
                    self.todos = ev["todos"]
                        .as_array()
                        .map(|a| a.iter().map(|t| (s(t, "content"), s(t, "status"))).collect())
                        .unwrap_or_default();
                }
                "turn_end" => {
                    self.busy = false;
                    for it in self.items.iter_mut() {
                        if it.kind == Kind::Subagent {
                            it.done = true;
                        }
                    }
                    self.items.retain(|i| !(i.kind == Kind::Assistant && i.text.is_empty() && i.reasoning.is_empty()));
                }
                "undo_done" => {
                    let n = ev["files"].as_array().map(|a| a.len()).unwrap_or(0);
                    self.items.push(Item::text(Kind::Notice, &format!("Undid changes to {n} file(s)")));
                }
                "browser" => {
                    // No built-in browser in this app (yet): answer right away so the engine doesn't wait.
                    self.engine.send(json!({"cmd": "browser_result", "id": s(&ev, "id"),
                        "text": "ERROR: this app has no built-in browser. Use web_search or web_fetch instead."}));
                }
                "error" => {
                    self.error = Some(s(&ev, "message"));
                    if ev.get("chat_id").is_none()
                        && self.busy
                        && self.items.last().map(|i| i.kind == Kind::Assistant && i.text.is_empty()).unwrap_or(false)
                    {
                        self.busy = false;
                        self.items.pop();
                    }
                }
                "engine_exit" => {
                    self.state = "error".into();
                    self.busy = false;
                    self.detail = format!("The engine stopped. Log: {}", log_path().display());
                }
                _ => {}
            }
            self.scroll_to_end = true;
        }
    }

    fn append_assistant(&mut self, text: &str, reasoning: &str) {
        if self.items.last().map(|i| i.kind != Kind::Assistant).unwrap_or(true) {
            self.items.push(Item::new(Kind::Assistant));
        }
        let last = self.items.last_mut().unwrap();
        last.text.push_str(text);
        last.reasoning.push_str(reasoning);
    }
}

/// Saved chat messages → what the window shows.
fn build_items(messages: Vec<Value>) -> Vec<Item> {
    let mut out: Vec<Item> = vec![];
    for m in messages {
        match m["role"].as_str().unwrap_or("") {
            "user" => {
                if let Some(note) = m.get("undo_note").and_then(|n| n.as_str()) {
                    out.push(Item::text(Kind::Notice, note));
                    continue;
                }
                if m["hidden"].as_bool() == Some(true) {
                    continue;
                }
                let text = m.get("display").and_then(|d| d.as_str()).unwrap_or(m["content"].as_str().unwrap_or(""));
                let mut it = Item::text(Kind::User, text);
                it.attachments = m["attachments"]
                    .as_array()
                    .map(|a| a.iter().filter_map(|x| x.as_str().map(String::from)).collect())
                    .unwrap_or_default();
                out.push(it);
            }
            "assistant" => {
                let content = m["content"].as_str().unwrap_or("").trim().to_string();
                if !content.is_empty() && m["superseded"].as_bool() != Some(true) {
                    out.push(Item::text(Kind::Assistant, &content));
                }
                for tc in m["tool_calls"].as_array().cloned().unwrap_or_default() {
                    let mut it = Item::new(Kind::Tool);
                    it.tool_id = s(&tc, "id");
                    it.tool_name = tc["function"]["name"].as_str().unwrap_or("").to_string();
                    it.tool_args = tc["function"]["arguments"].as_str().unwrap_or("").to_string();
                    out.push(it);
                }
            }
            "tool" => {
                let id = s(&m, "tool_call_id");
                if let Some(i) = out.iter().rposition(|i| i.kind == Kind::Tool && i.tool_id == id) {
                    let r = m["content"].as_str().unwrap_or("").to_string();
                    out[i].is_error = r.starts_with("ERROR");
                    out[i].result = Some(r);
                }
            }
            _ => {}
        }
    }
    out
}

/// "Read 2 files, ran a command and searched the web".
fn activity_summary(tools: &[&Item]) -> String {
    let phrase = |name: &str, n: usize| -> String {
        let (one, many): (&str, &str) = match name {
            "read_file" => ("read a file", "read {} files"),
            "list_dir" => ("listed a folder", "listed {} folders"),
            "grep" => ("searched the code", "searched {} times"),
            "glob" => ("found files", "looked for files {} times"),
            "bash" => ("ran a command", "ran {} commands"),
            "write_file" => ("wrote a file", "wrote {} files"),
            "edit_file" => ("edited a file", "made {} edits"),
            "web_search" => ("searched the web", "searched the web {} times"),
            "web_fetch" => ("read a web page", "read {} web pages"),
            "todo_write" => ("updated the plan", "updated the plan {} times"),
            "remember" => ("saved a memory", "saved {} memories"),
            "desktop_open" => ("opened an app", "opened {} apps"),
            "desktop_read" | "desktop_apps" => ("looked at an app", "looked at apps {} times"),
            "desktop_click" => ("clicked", "clicked {} times"),
            "desktop_type" => ("typed text", "typed {} times"),
            "desktop_key" => ("pressed keys", "pressed keys {} times"),
            "desktop_menu" => ("used a menu", "used menus {} times"),
            "applescript" => ("ran an AppleScript", "ran {} AppleScripts"),
            _ => ("used a tool", "used tools {} times"),
        };
        if n == 1 { one.to_string() } else { many.replace("{}", &n.to_string()) }
    };
    let mut order: Vec<String> = vec![];
    let mut counts = std::collections::HashMap::new();
    for t in tools {
        if !counts.contains_key(&t.tool_name) {
            order.push(t.tool_name.clone());
        }
        *counts.entry(t.tool_name.clone()).or_insert(0usize) += 1;
    }
    let parts: Vec<String> = order.iter().map(|n| phrase(n, counts[n])).collect();
    let mut text = match parts.len() {
        0 => String::new(),
        1 => parts[0].clone(),
        _ => format!("{} and {}", parts[..parts.len() - 1].join(", "), parts.last().unwrap()),
    };
    if let Some(c) = text.get(0..1) {
        text = c.to_uppercase() + &text[1..];
    }
    text
}

fn tool_subject(it: &Item) -> String {
    let args: Value = serde_json::from_str(&it.tool_args).unwrap_or(json!({}));
    for k in ["command", "path", "pattern", "url", "query", "fact", "keys", "text", "app", "script"] {
        if let Some(v) = args.get(k).and_then(|v| v.as_str()) {
            return v.to_string();
        }
    }
    if let Some(n) = args.get("element").and_then(|v| v.as_i64()) {
        return format!("[{n}]");
    }
    String::new()
}

// ───────────────────────── drawing ─────────────────────────
impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        self.handle_events();
        if ui.input(|i| i.modifiers.command && i.key_pressed(egui::Key::Comma)) {
            self.open_settings();
        }
        let ctx = ui.ctx().clone();
        self.settings_window(&ctx);
        if ui.input(|i| i.modifiers.ctrl && i.key_pressed(egui::Key::Backtick)) {
            self.show_terminal = !self.show_terminal;
        }
        let p = palette(ui.ctx().theme() == egui::Theme::Dark);

        // ── sidebar ──
        egui::Panel::left("sidebar")
            .resizable(true)
            .default_size(260.0)
            .min_size(200.0)
            .max_size(360.0)
            .frame(Frame::new().fill(p.sidebar).inner_margin(Margin::symmetric(10, 12)))
            .show(ui, |ui| self.sidebar(ui, &p));

        // ── terminal panel (right) ──
        if self.show_terminal {
            let room = ui.available_width() - 420.0; // keep at least ~420 px for the chat
            egui::Panel::right("terminal")
                .resizable(true)
                .default_size(room.clamp(300.0, 520.0))
                .max_size(room.max(300.0))
                .frame(Frame::new().fill(p.sidebar).inner_margin(Margin::same(8)))
                .show(ui, |ui| self.terminal_panel(ui, &p));
        }

        // ── composer (at the bottom once a chat has started; centred on the welcome screen) ──
        let empty = self.items.is_empty();
        if !empty {
            egui::Panel::bottom("composer")
                .frame(Frame::new().fill(p.bg).inner_margin(Margin { left: 24, right: 24, top: 4, bottom: 8 }))
                .show(ui, |ui| {
                    self.composer(ui, &p);
                    ui.add_space(4.0);
                    ui.vertical_centered(|ui| {
                        ui.label(
                            RichText::new("Runs on your own computers. Answers can be wrong, so check the important ones.")
                                .size(11.0)
                                .color(p.muted),
                        );
                    });
                });
        }

        // ── conversation ──
        egui::CentralPanel::default().frame(Frame::new().fill(p.bg).inner_margin(Margin::symmetric(0, 6))).show(ui, |ui| {
            ui.horizontal(|ui| {
                ui.set_min_height(28.0);
                let title = self
                    .current
                    .as_ref()
                    .and_then(|id| self.chats.iter().find(|c| &c.id == id))
                    .map(|c| c.title.clone())
                    .unwrap_or_default();
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    ui.add_space(10.0);
                    let label = if self.show_terminal { "Hide terminal" } else { ">_  Terminal" };
                    if ui
                        .add(egui::Button::new(RichText::new(label).size(12.5).color(p.muted)).frame(false))
                        .on_hover_text("Show or hide the terminal (Ctrl+`)")
                        .clicked()
                    {
                        self.show_terminal = !self.show_terminal;
                    }
                    ui.with_layout(Layout::left_to_right(Align::Center), |ui| {
                        ui.add_space(16.0);
                        ui.add(egui::Label::new(RichText::new(title).size(13.5).color(p.text)).truncate());
                    });
                });
            });
            if self.state != "ready" {
                banner(ui, p.sidebar, |ui| {
                    if self.state == "error" {
                        ui.label(RichText::new("⚠").color(p.danger));
                    } else {
                        ui.spinner();
                    }
                    ui.label(RichText::new(if self.detail.is_empty() { "Loading model…" } else { &self.detail }).size(12.5));
                });
            }
            if let Some(err) = self.error.clone() {
                let mut close = false;
                banner(ui, p.danger.gamma_multiply(0.12), |ui| {
                    ui.label(RichText::new("⚠").color(p.danger));
                    ui.add(egui::Label::new(RichText::new(&err).size(12.5)).wrap());
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        if settings::close_button(ui, &p).clicked() {
                            close = true;
                        }
                    });
                });
                if close {
                    self.error = None;
                }
            }
            if empty {
                self.welcome(ui, &p);
                return;
            }
            let stick = std::mem::take(&mut self.scroll_to_end);
            ScrollArea::vertical().auto_shrink([false, false]).stick_to_bottom(true).show(ui, |ui| {
                let width = ui.available_width().min(720.0);
                let pad = ((ui.available_width() - width) / 2.0).max(20.0);
                Frame::new().inner_margin(Margin { left: pad as i8, right: pad as i8, top: 18, bottom: 24 }).show(ui, |ui| {
                    ui.set_max_width(width);
                    self.messages(ui, &p);
                });
                if stick {
                    ui.scroll_to_cursor(Some(Align::BOTTOM)); // follow new text, without jumping past it
                }
            });
        });
    }
}

/// A full-width notice strip (loading, errors).
fn banner(ui: &mut egui::Ui, fill: Color32, add: impl FnOnce(&mut egui::Ui)) {
    Frame::new().fill(fill).corner_radius(10).inner_margin(Margin::symmetric(14, 8)).outer_margin(Margin::symmetric(16, 4)).show(
        ui,
        |ui| {
            ui.set_width(ui.available_width());
            ui.horizontal(add);
        },
    );
}

/// A four-point sparkle (the app's mark), drawn as shapes so it needs no font glyph.
fn sparkle(painter: &egui::Painter, c: egui::Pos2, r: f32, color: Color32, turn: f32) {
    let at = |a: f32, rad: f32| c + Vec2::angled(a + turn) * rad;
    let q = std::f32::consts::FRAC_PI_2;
    let inner = r * 0.26;
    for k in 0..4 {
        let a = k as f32 * q - q;
        painter.add(egui::Shape::convex_polygon(
            vec![at(a, r), at(a + q / 2.0, inner), at(a - q / 2.0, inner)],
            color,
            Stroke::NONE,
        ));
    }
    painter.add(egui::Shape::convex_polygon(
        (0..4).map(|k| at(k as f32 * q + q / 2.0, inner)).collect(),
        color,
        Stroke::NONE,
    ));
}

enum RowIcon {
    None,
    Plus,
}

/// A sidebar row: rounded hover/selected fill, optional icon, text cut to fit.
fn side_row(ui: &mut egui::Ui, p: &Palette, selected: bool, icon: RowIcon, text: &str) -> egui::Response {
    let w = ui.available_width();
    let (rect, resp) = ui.allocate_exact_size(Vec2::new(w, 32.0), Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, text));
    let _ = selected;
    let fill = if selected {
        p.selected
    } else if resp.hovered() {
        p.hover
    } else {
        Color32::TRANSPARENT
    };
    let painter = ui.painter();
    painter.rect_filled(rect, egui::CornerRadius::same(8), fill);
    let mut x = rect.left() + 10.0;
    if let RowIcon::Plus = icon {
        let c = egui::pos2(x + 10.0, rect.center().y);
        painter.circle_filled(c, 10.5, p.accent);
        let st = Stroke::new(1.8, Color32::WHITE);
        painter.line_segment([c - Vec2::new(4.5, 0.0), c + Vec2::new(4.5, 0.0)], st);
        painter.line_segment([c - Vec2::new(0.0, 4.5), c + Vec2::new(0.0, 4.5)], st);
        x += 30.0;
    }
    let mut job = egui::text::LayoutJob::simple_singleline(text.to_string(), FontId::proportional(14.0), p.text);
    job.wrap = egui::text::TextWrapping::truncate_at_width((rect.right() - 10.0 - x).max(10.0));
    let g = painter.layout_job(job);
    painter.galley(egui::pos2(x, rect.center().y - g.size().y / 2.0), g, p.text);
    resp
}

fn initials(name: &str) -> String {
    let s: String = name.split_whitespace().take(2).filter_map(|w| w.chars().next()).collect();
    if s.is_empty() { "?".into() } else { s.to_uppercase() }
}

impl App {
    fn sidebar(&mut self, ui: &mut egui::Ui, p: &Palette) {
        ui.horizontal(|ui| {
            ui.add_space(8.0);
            ui.label(RichText::new("LocalPilot").font(theme::serif(19.0)).color(p.text));
        });
        ui.add_space(12.0);
        let new_chat = side_row(ui, p, false, RowIcon::Plus, "New chat");
        // eframe queues a screen reader's "press" without drawing a new frame, so an idle window would
        // ignore it until the mouse moves. While accessibility is on (this row is in its tree), look
        // again a few times a second.
        if ui.ctx().has_accesskit_node(new_chat.id) {
            ui.ctx().request_repaint_after(std::time::Duration::from_millis(250));
        }
        if new_chat.clicked() {
            self.new_chat();
        }
        ui.add_space(14.0);
        ui.horizontal(|ui| {
            ui.add_space(10.0);
            ui.label(RichText::new("Recents").size(12.0).color(p.muted));
        });
        ui.add_space(2.0);
        let mut open: Option<String> = None;
        let mut delete: Option<String> = None;
        ScrollArea::vertical().auto_shrink([false, false]).max_height((ui.available_height() - 64.0).max(40.0)).show(ui, |ui| {
            ui.spacing_mut().item_spacing.y = 1.0;
            for c in &self.chats {
                let selected = self.current.as_deref() == Some(c.id.as_str());
                let r = side_row(ui, p, selected, RowIcon::None, &c.title);
                if r.clicked() {
                    open = Some(c.id.clone());
                }
                r.context_menu(|ui| {
                    if ui.button("Delete").clicked() {
                        delete = Some(c.id.clone());
                        ui.close();
                    }
                });
            }
        });
        if let Some(id) = open {
            self.open_chat(&id);
        }
        if let Some(id) = delete {
            if self.current.as_deref() == Some(id.as_str()) {
                self.new_chat();
            }
            self.engine.send(json!({"cmd": "delete_chat", "id": id}));
        }

        // profile / settings button at the bottom
        ui.with_layout(Layout::bottom_up(Align::LEFT), |ui| {
            let w = ui.available_width();
            let (rect, resp) = ui.allocate_exact_size(Vec2::new(w, 50.0), Sense::click());
            resp.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, "Settings"));
            let painter = ui.painter();
            painter.line_segment(
                [rect.left_top() + Vec2::new(4.0, -4.0), rect.right_top() + Vec2::new(-4.0, -4.0)],
                Stroke::new(1.0, p.border),
            );
            if resp.hovered() {
                painter.rect_filled(rect, egui::CornerRadius::same(10), p.hover);
            }
            let c = egui::pos2(rect.left() + 24.0, rect.center().y);
            painter.circle_filled(c, 15.0, p.text);
            painter.text(c, egui::Align2::CENTER_CENTER, initials(&self.user_name), FontId::proportional(13.0), p.bg);
            let dot = match self.state.as_str() {
                "ready" => p.success,
                "error" => p.danger,
                _ => p.accent,
            };
            let dc = c + Vec2::new(11.0, 11.0);
            painter.circle_filled(dc, 5.0, p.sidebar);
            painter.circle_filled(dc, 3.5, dot);
            let x = rect.left() + 48.0;
            let tw = (rect.right() - 34.0 - x).max(10.0);
            let mut job = egui::text::LayoutJob::simple_singleline(self.user_name.clone(), FontId::proportional(14.0), p.text);
            job.wrap = egui::text::TextWrapping::truncate_at_width(tw);
            let g = painter.layout_job(job);
            painter.galley(egui::pos2(x, rect.center().y - g.size().y), g, p.text);
            let mut job = egui::text::LayoutJob::simple_singleline(self.model_label(), FontId::proportional(12.0), p.muted);
            job.wrap = egui::text::TextWrapping::truncate_at_width(tw);
            let g = painter.layout_job(job);
            painter.galley(egui::pos2(x, rect.center().y + 1.0), g, p.muted);
            painter.text(
                egui::pos2(rect.right() - 16.0, rect.center().y),
                egui::Align2::CENTER_CENTER,
                "⚙",
                FontId::proportional(16.0),
                p.muted,
            );
            if resp.on_hover_text("Settings and models (⌘,)").clicked() {
                self.open_settings();
            }
        });
    }

    /// The welcome screen: greeting, the message box in the middle, a few starters.
    fn welcome(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let h = ui.available_height();
        ui.add_space((h * 0.26).max(16.0));
        let avail = ui.available_width();
        let size = if avail < 640.0 { 28.0 } else { 36.0 };
        let g = ui.painter().layout_no_wrap(format!("{}, {}", self.greeting, self.user_name), theme::serif(size), p.text);
        let star = size * 0.95;
        let gap = 14.0;
        let total = star + gap + g.size().x;
        let (rect, _) = ui.allocate_exact_size(Vec2::new(avail, g.size().y.max(star)), Sense::hover());
        let x0 = rect.center().x - total / 2.0;
        sparkle(ui.painter(), egui::pos2(x0 + star / 2.0, rect.center().y), star / 2.0, p.accent, 0.0);
        ui.painter().galley(egui::pos2(x0 + star + gap, rect.center().y - g.size().y / 2.0), g, p.text);
        ui.add_space(28.0);
        self.composer(ui, p);
        ui.add_space(14.0);

        let starters = [
            ("Code", "Help me write code that "),
            ("Write", "Help me write "),
            ("Learn", "Explain "),
            ("Search the web", "Search the web for "),
            ("This folder", "Look at the files in this folder and tell me what this project does."),
        ];
        let pad = ui.spacing().button_padding.x * 2.0 + 2.0;
        let widths: f32 = starters
            .iter()
            .map(|(l, _)| ui.painter().layout_no_wrap(l.to_string(), FontId::proportional(13.0), p.text).size().x + pad)
            .sum::<f32>()
            + ui.spacing().item_spacing.x * (starters.len() as f32 - 1.0);
        ui.horizontal_wrapped(|ui| {
            ui.add_space(((avail - widths) / 2.0).max(0.0));
            for (label, prefix) in starters {
                let b = egui::Button::new(RichText::new(label).size(13.0).color(p.muted))
                    .fill(p.bg)
                    .stroke(Stroke::new(1.0, p.border))
                    .corner_radius(10);
                if ui.add(b).clicked() {
                    self.input = prefix.to_string();
                }
            }
        });
    }

    fn messages(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let n = self.items.len();
        let last_answer = self.items.iter().rposition(|x| x.kind == Kind::Assistant);
        let now = ui.input(|i| i.time);
        let mut i = 0;
        let mut answers: Vec<(String, Value)> = vec![];
        let mut ask_actions: Vec<(usize, bool)> = vec![];
        while i < n {
            let it = self.items[i].clone();
            match it.kind {
                Kind::User => {
                    ui.with_layout(Layout::right_to_left(Align::TOP), |ui| {
                        Frame::new().fill(p.user).corner_radius(16).inner_margin(Margin::symmetric(16, 10)).show(ui, |ui| {
                            ui.set_max_width((ui.available_width() * 0.85).min(540.0));
                            ui.vertical(|ui| {
                                if !it.attachments.is_empty() {
                                    ui.label(RichText::new(format!("📎 {}", it.attachments.join(", "))).size(12.0).color(p.muted));
                                }
                                if !it.text.is_empty() {
                                    ui.add(egui::Label::new(RichText::new(&it.text).size(15.0).color(p.text)).wrap());
                                }
                            });
                        });
                    });
                    if it.queued {
                        ui.with_layout(Layout::right_to_left(Align::TOP), |ui| {
                            ui.label(RichText::new("Queued · read at the next step").size(11.5).color(p.muted));
                        });
                    }
                    ui.add_space(16.0);
                    i += 1;
                }
                Kind::Assistant => {
                    let streaming = self.busy && i == n - 1;
                    if !it.reasoning.is_empty() {
                        egui::CollapsingHeader::new(RichText::new("Thinking").size(12.5).color(p.muted))
                            .id_salt(("think", i))
                            .show(ui, |ui| {
                                ui.add(egui::Label::new(RichText::new(&it.reasoning).size(12.5).color(p.muted)).wrap());
                            });
                    }
                    if it.text.is_empty() && streaming {
                        ui.horizontal(|ui| {
                            let (r, _) = ui.allocate_exact_size(Vec2::splat(20.0), Sense::hover());
                            sparkle(ui.painter(), r.center(), 9.0, p.accent, (now as f32) * 2.0);
                            ui.label(RichText::new("Thinking…").size(13.0).color(p.muted));
                        });
                        ui.ctx().request_repaint();
                    } else {
                        let resp = ui
                            .scope(|ui| {
                                let st = ui.style_mut();
                                // answers in the clean sans: long text, lists and code-heavy replies read better
                                st.text_styles.insert(TextStyle::Body, egui::FontId::proportional(15.5));
                                st.text_styles.insert(TextStyle::Heading, egui::FontId::proportional(20.0));
                                st.spacing.item_spacing.y = 9.0;
                                CommonMarkViewer::new().show(ui, &mut self.md, &unescape_newlines(&it.text));
                            })
                            .response;
                        // Copy + stats under each finished answer (always on the last, on hover for others)
                        if !streaming && !it.text.is_empty() {
                            let show = Some(i) == last_answer || ui.rect_contains_pointer(resp.rect.expand2(Vec2::new(0.0, 28.0)));
                            ui.horizontal(|ui| {
                                ui.set_min_height(22.0);
                                if show {
                                    let copied = self.copied.map(|(k, t)| k == i && now - t < 1.5).unwrap_or(false);
                                    let label = if copied { "✔ Copied" } else { "Copy" };
                                    if ui
                                        .add(egui::Button::new(RichText::new(label).size(12.0).color(p.muted)).frame(false))
                                        .on_hover_text("Copy this answer")
                                        .clicked()
                                    {
                                        ui.ctx().copy_text(unescape_newlines(&it.text).into_owned());
                                        self.copied = Some((i, now));
                                        ui.ctx().request_repaint_after(std::time::Duration::from_millis(1600));
                                    }
                                    if !it.stats.is_empty() {
                                        ui.label(RichText::new(&it.stats).size(11.5).color(p.muted));
                                    }
                                }
                            });
                        }
                    }
                    ui.add_space(14.0);
                    i += 1;
                }
                Kind::Ask => {
                    if let Some(skip) = self.ask_card(ui, p, i) {
                        ask_actions.push((i, skip));
                    }
                    ui.add_space(12.0);
                    i += 1;
                }
                Kind::Subagent => {
                    Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(12).inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            let (r, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                            let turn = if it.done { 0.0 } else { (now as f32) * 2.0 };
                            sparkle(ui.painter(), r.center(), 7.0, if it.done { p.muted } else { p.accent }, turn);
                            if !it.done {
                                ui.ctx().request_repaint();
                            }
                            let status = if it.done { format!("done · {} steps", it.sub_lines.len()) } else { format!("working · {} steps", it.sub_lines.len()) };
                            ui.label(RichText::new(format!("{} agent", it.tool_name)).size(13.5).strong().color(p.text));
                            ui.label(RichText::new(status).size(12.0).color(p.muted));
                        });
                        ui.add(egui::Label::new(RichText::new(&it.text).size(12.5).color(p.muted)).wrap());
                        if !it.sub_lines.is_empty() {
                            egui::CollapsingHeader::new(RichText::new("Steps").size(12.0).color(p.muted)).id_salt(("sub", i)).show(ui, |ui| {
                                for l in &it.sub_lines {
                                    ui.add(egui::Label::new(RichText::new(l).font(FontId::monospace(11.5)).color(p.muted)).truncate());
                                }
                            });
                        }
                    });
                    ui.add_space(10.0);
                    i += 1;
                }
                Kind::Notice => {
                    ui.vertical_centered(|ui| ui.label(RichText::new(&it.text).size(12.0).color(p.muted)));
                    ui.add_space(8.0);
                    i += 1;
                }
                Kind::Tool => {
                    // fold back-to-back tool steps into one line
                    let start = i;
                    while i < n && self.items[i].kind == Kind::Tool {
                        i += 1;
                    }
                    let group: Vec<&Item> = self.items[start..i].iter().collect();
                    let running = group.iter().any(|t| t.result.is_none());
                    let failed = group.iter().filter(|t| t.is_error).count();
                    let mut title = activity_summary(&group);
                    if failed > 0 {
                        title.push_str(&format!(" · {failed} failed"));
                    }
                    let pending: Vec<Item> = group.iter().filter(|t| t.permission_id.is_some()).map(|t| (*t).clone()).collect();
                    let group_owned: Vec<Item> = group.iter().map(|t| (*t).clone()).collect();
                    ui.horizontal(|ui| {
                        if running && pending.is_empty() {
                            let (r, _) = ui.allocate_exact_size(Vec2::splat(16.0), Sense::hover());
                            sparkle(ui.painter(), r.center(), 7.0, p.accent, (now as f32) * 2.0);
                            ui.ctx().request_repaint();
                        }
                        egui::CollapsingHeader::new(RichText::new(title).size(13.5).color(p.muted))
                            .id_salt(("tools", start))
                            .show(ui, |ui| {
                                for t in &group_owned {
                                    tool_card(ui, t, p);
                                }
                            });
                    });
                    for t in &pending {
                        tool_card(ui, t, p);
                        Frame::new()
                            .fill(p.card)
                            .stroke(Stroke::new(1.0, p.accent.gamma_multiply(0.7)))
                            .corner_radius(12)
                            .inner_margin(Margin::symmetric(14, 10))
                            .show(ui, |ui| {
                                ui.set_width(ui.available_width());
                                let pid = t.permission_id.clone().unwrap_or_default();
                                ui.horizontal_wrapped(|ui| {
                                    ui.label(RichText::new("Allow this action?").size(14.0).strong().color(p.text));
                                    if !t.permission_reason.is_empty() {
                                        ui.label(RichText::new(&t.permission_reason).size(12.0).color(p.danger));
                                    }
                                });
                                ui.add_space(4.0);
                                let idx = self.items.iter().position(|x| x.permission_id.as_deref() == Some(pid.as_str()));
                                let reasoning = idx.and_then(|k| self.items[k].deny_reason.clone());
                                ui.horizontal_wrapped(|ui| {
                                    let allow = egui::Button::new(RichText::new("Allow once").color(Color32::WHITE)).fill(p.accent).stroke(Stroke::NONE);
                                    if ui.add(allow).clicked() {
                                        answers.push((pid.clone(), json!("yes")));
                                    }
                                    let session = if t.tool_name == "bash" { "Allow similar this session" } else { "Allow this session" };
                                    if ui.button(session).on_hover_text("Don't ask again until the app restarts").clicked() {
                                        answers.push((pid.clone(), json!("always")));
                                    }
                                    if ui.button("Always allow").on_hover_text("Save a rule in settings").clicked() {
                                        answers.push((pid.clone(), json!("always_save")));
                                    }
                                    if ui.button("Deny").clicked() {
                                        answers.push((pid.clone(), json!("no")));
                                    }
                                    if reasoning.is_none() && ui.button("Deny with reason…").clicked() {
                                        if let Some(k) = idx {
                                            self.items[k].deny_reason = Some(String::new());
                                        }
                                    }
                                });
                                if let (Some(k), Some(_)) = (idx, reasoning) {
                                    ui.horizontal(|ui| {
                                        let why = self.items[k].deny_reason.as_mut().unwrap();
                                        let r = ui.add(
                                            egui::TextEdit::singleline(why)
                                                .hint_text("Tell the assistant what to do instead")
                                                .desired_width(ui.available_width() - 90.0),
                                        );
                                        let enter = r.lost_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter));
                                        if ui.button("Send").clicked() || enter {
                                            answers.push((pid.clone(), json!({"decision": "no", "reason": why.trim()})));
                                        }
                                    });
                                }
                            });
                    }
                    ui.add_space(10.0);
                }
            }
        }
        for (pid, d) in answers {
            self.answer(&pid, d);
        }
        for (k, skip) in ask_actions {
            self.answer_questions(k, skip);
        }
        if !self.todos.is_empty() {
            let done = self.todos.iter().filter(|t| t.1 == "completed").count();
            Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(12).inner_margin(Margin::same(14)).show(ui, |ui| {
                ui.set_width(ui.available_width());
                ui.label(RichText::new(format!("Plan · {done} of {} done", self.todos.len())).size(13.5).strong());
                for (content, status) in &self.todos {
                    let (mark, color) = match status.as_str() {
                        "completed" => ("✔", p.success),
                        "in_progress" => ("▶", p.accent),
                        _ => ("○", p.muted),
                    };
                    ui.horizontal(|ui| {
                        ui.label(RichText::new(mark).color(color));
                        let mut t = RichText::new(content).size(13.5);
                        if status == "completed" {
                            t = t.strikethrough().color(p.muted);
                        }
                        ui.label(t);
                    });
                }
            });
        }
    }

    fn composer(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let width = if self.items.is_empty() { (ui.available_width() - 40.0).min(720.0) } else { ui.available_width().min(720.0) };
        let welcome = self.items.is_empty();
        ui.vertical_centered(|ui| {
            Frame::new()
                .fill(p.card)
                .stroke(Stroke::new(1.0, p.border))
                .corner_radius(20)
                .shadow(egui::Shadow { offset: [0, 2], blur: 14, spread: 0, color: Color32::from_black_alpha(16) })
                .inner_margin(Margin { left: 16, right: 12, top: 14, bottom: 10 })
                .show(ui, |ui| {
                    ui.set_width(width - 28.0);
                    if !self.attachments.is_empty() {
                        let mut remove = None;
                        ui.horizontal_wrapped(|ui| {
                            for (k, a) in self.attachments.iter().enumerate() {
                                let b = egui::Button::new(RichText::new(format!("📄 {}   ✕", a.name)).size(12.5))
                                    .fill(p.user)
                                    .stroke(Stroke::NONE)
                                    .corner_radius(8);
                                if ui.add(b).on_hover_text("Remove").clicked() {
                                    remove = Some(k);
                                }
                            }
                        });
                        if let Some(k) = remove {
                            self.attachments.remove(k);
                        }
                        ui.add_space(4.0);
                    }
                    let hint = if welcome {
                        "How can I help you today?"
                    } else if self.busy {
                        "Add to the task — it reads this at its next step…"
                    } else {
                        "Reply…"
                    };
                    let before = self.input.clone();
                    let edit = ui.add(
                        egui::TextEdit::multiline(&mut self.input)
                            .hint_text(RichText::new(hint).size(15.5).color(p.muted))
                            .font(FontId::proportional(15.5))
                            .desired_rows(if welcome { 2 } else { 1 })
                            .desired_width(f32::INFINITY)
                            .frame(Frame::NONE),
                    );
                    // Return sends, Shift+Return makes a new line
                    // (some input methods deliver Return as a typed newline instead of a key press)
                    let shift = ui.input(|i| i.modifiers.shift);
                    let typed_newline = edit.changed() && !shift && self.input.matches('\n').count() > before.matches('\n').count();
                    if typed_newline {
                        self.input = before;
                    }
                    if typed_newline || (edit.has_focus() && ui.input(|i| i.key_pressed(egui::Key::Enter)) && !shift) {
                        while self.input.ends_with('\n') {
                            self.input.pop();
                        }
                        self.send_message();
                        edit.request_focus();
                    }
                    ui.add_space(6.0);
                    // narrow window (e.g. terminal open): two rows so nothing overlaps
                    let narrow = ui.available_width() < 560.0;
                    ui.horizontal(|ui| {
                        if round_button(ui, p, "+").on_hover_text("Add files").clicked() {
                            self.attach_files();
                        }
                        let folder = std::path::Path::new(&self.cwd)
                            .file_name()
                            .map(|n| n.to_string_lossy().to_string())
                            .unwrap_or_else(|| "Choose folder".into());
                        if ui
                            .add(egui::Button::new(RichText::new(format!("📁 {folder}")).size(12.5).color(p.muted)).frame(false))
                            .on_hover_text(format!("Working folder: {}", self.cwd))
                            .clicked()
                        {
                            self.pick_folder();
                        }
                        self.mode_picker(ui, p);
                        if !narrow {
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| self.composer_right(ui, p, 190.0));
                        }
                    });
                    if narrow {
                        let w = ui.available_width();
                        ui.allocate_ui_with_layout(Vec2::new(w, 34.0), Layout::right_to_left(Align::Center), |ui| {
                            self.composer_right(ui, p, 150.0)
                        });
                    }
                });
        });
    }
}

/// A small round outlined button ("+").
fn round_button(ui: &mut egui::Ui, p: &Palette, label: &str) -> egui::Response {
    let (rect, resp) = ui.allocate_exact_size(Vec2::splat(30.0), Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, "Add files"));
    let painter = ui.painter();
    if resp.hovered() {
        painter.circle_filled(rect.center(), 15.0, p.hover);
    }
    painter.circle_stroke(rect.center(), 14.5, Stroke::new(1.0, p.border));
    painter.text(rect.center(), egui::Align2::CENTER_CENTER, label, FontId::proportional(18.0), p.muted);
    resp
}

impl App {
    /// Send/Stop, the model picker and the context meter (right side of the message box).
    fn composer_right(&mut self, ui: &mut egui::Ui, p: &Palette, combo_width: f32) {
        let (rect, resp) = ui.allocate_exact_size(Vec2::splat(32.0), Sense::click());
        // while it works: Stop, or Send (steer) once something is typed
        let busy = self.busy && self.input.trim().is_empty();
        resp.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, if busy { "Stop" } else { "Send" }));
        let painter = ui.painter();
        if busy {
            painter.rect_filled(rect, egui::CornerRadius::same(9), p.text);
            painter.rect_filled(egui::Rect::from_center_size(rect.center(), Vec2::splat(10.0)), egui::CornerRadius::same(2), p.bg);
            if resp.on_hover_text("Stop").clicked() {
                self.engine.send(json!({"cmd": "stop"}));
            }
        } else {
            let can = (!self.input.trim().is_empty() || !self.attachments.is_empty()) && (self.state == "ready" || self.busy);
            let fill = if can { p.accent } else { p.accent.gamma_multiply(0.45) };
            painter.rect_filled(rect, egui::CornerRadius::same(9), fill);
            let c = rect.center();
            let st = Stroke::new(2.0, Color32::WHITE);
            painter.line_segment([c + Vec2::new(0.0, 7.0), c + Vec2::new(0.0, -7.0)], st);
            painter.line_segment([c + Vec2::new(-5.5, -1.5), c + Vec2::new(0.0, -7.0)], st);
            painter.line_segment([c + Vec2::new(5.5, -1.5), c + Vec2::new(0.0, -7.0)], st);
            if can && resp.on_hover_text("Send (Return)").clicked() {
                self.send_message();
            }
        }
        // model picker: plain text with a chevron, like the rest of the composer
        let mut chosen: Option<String> = None;
        let label_w = ui.painter().layout_no_wrap(self.model_label(), FontId::proportional(13.0), p.muted).size().x;
        let combo_width = (label_w + 34.0).min(combo_width);
        ui.scope(|ui| {
            let w = &mut ui.visuals_mut().widgets;
            w.inactive.weak_bg_fill = Color32::TRANSPARENT;
            w.inactive.bg_stroke = Stroke::NONE;
            w.hovered.bg_stroke = Stroke::NONE;
            w.open.bg_stroke = Stroke::NONE;
            egui::ComboBox::from_id_salt("model")
                .selected_text(RichText::new(self.model_label()).size(13.0).color(p.muted))
                .width(combo_width)
                .show_ui(ui, |ui| {
                    for m in &self.models {
                        let label = if m.remote { format!("🌐 {}  ({})", m.label, m.detail) } else { m.label.clone() };
                        let r = ui.add_enabled(m.fits && !self.busy, egui::Button::selectable(m.current, label));
                        if r.clicked() && !m.current {
                            chosen = Some(m.key.clone());
                        }
                    }
                });
        });
        if let Some(k) = chosen {
            self.engine.send(json!({"cmd": "set_model", "model": k}));
        }
        if self.context_tokens > 0 {
            let c = if self.context_pct >= 85 { p.danger } else if self.context_pct >= 60 { p.accent } else { p.muted };
            ui.label(RichText::new(format!("{}% · {}K", self.context_pct, self.context_tokens / 1024)).size(11.5).color(c))
                .on_hover_text("How full the model's context is. Older messages are summarized when it fills up.");
        }
    }
}

fn tool_card(ui: &mut egui::Ui, t: &Item, p: &Palette) {
    let (icon, verb) = match t.tool_name.as_str() {
        "bash" => (">_", "Ran command"),
        "read_file" => ("📄", "Read"),
        "write_file" => ("📝", "Wrote"),
        "edit_file" => ("📝", "Edited"),
        "list_dir" => ("📁", "Listed"),
        "grep" => ("🔍", "Searched"),
        "glob" => ("🔍", "Found files"),
        "web_search" => ("🌐", "Searched the web"),
        "web_fetch" => ("🌐", "Read"),
        "todo_write" => ("☑", "Plan"),
        "remember" => ("🔖", "Remembered"),
        "desktop_open" => ("🖥", "Opened"),
        "desktop_apps" => ("🖥", "Listed apps"),
        "desktop_read" => ("🖥", "Looked at"),
        "desktop_click" => ("🖥", "Clicked"),
        "desktop_type" => ("⌨", "Typed"),
        "desktop_key" => ("⌨", "Pressed"),
        "desktop_menu" => ("🖥", "Menu"),
        "applescript" => ("🖥", "AppleScript"),
        _ => ("🔧", t.tool_name.as_str()),
    };
    let status = if t.permission_id.is_some() {
        RichText::new("?").color(p.accent)
    } else if t.result.is_none() {
        RichText::new("…").color(p.muted)
    } else if t.is_error || t.result.as_deref().map(|r| r.starts_with("The user denied")).unwrap_or(false) {
        RichText::new("✕").color(p.danger)
    } else {
        RichText::new("✔").color(p.success)
    };
    Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(10).inner_margin(Margin::symmetric(10, 6)).show(ui, |ui| {
        ui.set_width(ui.available_width());
        egui::CollapsingHeader::new(
            RichText::new(format!("{icon}  {verb}  {}", tool_subject(t).chars().take(90).collect::<String>())).monospace(),
        )
        .id_salt(("tool", &t.tool_id))
        .show(ui, |ui| {
            ui.label(RichText::new(&t.tool_args).font(egui::FontId::monospace(11.5)));
            if let Some(r) = &t.result {
                ui.separator();
                ScrollArea::vertical().max_height(220.0).id_salt(("res", &t.tool_id)).show(ui, |ui| {
                    ui.label(RichText::new(r).font(egui::FontId::monospace(11.5)).color(if t.is_error { p.danger } else { p.text }));
                });
            }
        });
        ui.with_layout(Layout::right_to_left(Align::TOP), |ui| ui.label(status));
    });
}


impl App {
    fn terminal_panel(&mut self, ui: &mut egui::Ui, p: &Palette) {
        ui.horizontal(|ui| {
            ui.set_min_height(30.0);
            // segmented tabs
            Frame::new().fill(p.user).corner_radius(9).inner_margin(Margin::same(2)).show(ui, |ui| {
                ui.spacing_mut().item_spacing.x = 2.0;
                let tabs = [("Shell".to_string(), 0usize), (format!("Agent commands  {}", self.cmds.len()), 1)];
                for (label, idx) in tabs {
                    let on = self.term_tab == idx;
                    let b = egui::Button::new(RichText::new(label).size(12.5).color(if on { p.text } else { p.muted }))
                        .fill(if on { p.card } else { Color32::TRANSPARENT })
                        .stroke(if on { Stroke::new(1.0, p.border) } else { Stroke::NONE })
                        .corner_radius(7);
                    if ui.add(b).clicked() {
                        self.term_tab = idx;
                    }
                }
            });
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                if settings::close_button(ui, p).on_hover_text("Hide the terminal (Ctrl+`)").clicked() {
                    self.show_terminal = false;
                }
                let small = |t: &str| {
                    egui::Button::new(RichText::new(t.to_string()).size(12.0).color(p.muted)).fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(7)
                };
                if self.term_tab == 0 && ui.add(small("Restart")).on_hover_text("Start a new shell").clicked() {
                    self.terminal = None;
                }
                if ui.add(small("Add to chat")).on_hover_text("Attach what the terminal shows to your next message").clicked() {
                    let text = if self.term_tab == 0 {
                        self.terminal.as_ref().map(|t| t.screen_text()).unwrap_or_default()
                    } else {
                        self.cmds.last().map(|c| format!("$ {}\n{}", c.command, c.output)).unwrap_or_default()
                    };
                    if !text.trim().is_empty() {
                        self.attachments.retain(|a| a.path != "terminal");
                        self.attachments.push(Attachment { name: "Terminal output".into(), path: "terminal".into(), text });
                    }
                }
            });
        });
        ui.add_space(4.0);
        if self.term_tab == 1 {
            ScrollArea::vertical().auto_shrink([false, false]).stick_to_bottom(true).show(ui, |ui| {
                if self.cmds.is_empty() {
                    ui.label(RichText::new("Commands the assistant runs show up here.").small().color(p.muted));
                }
                for c in &self.cmds {
                    Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(10).inner_margin(Margin::symmetric(12, 8)).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            ui.label(RichText::new("$").font(FontId::monospace(12.5)).color(p.accent));
                            ui.add(egui::Label::new(RichText::new(&c.command).font(FontId::monospace(12.5)).color(p.text)).wrap());
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                if c.running {
                                    ui.spinner();
                                } else if c.background {
                                    ui.label(RichText::new("in background").size(11.5).color(p.accent));
                                } else if let Some(code) = c.exit {
                                    let (t, col) = if code == 0 { ("done".to_string(), p.success) } else { (format!("exit {code}"), p.danger) };
                                    ui.label(RichText::new(t).size(11.5).color(col));
                                }
                            });
                        });
                        if !c.output.is_empty() {
                            ui.add_space(2.0);
                            let color = if c.exit.unwrap_or(0) != 0 { p.danger } else { p.muted };
                            ui.add(egui::Label::new(RichText::new(&c.output).font(FontId::monospace(11.5)).color(color)).wrap());
                        }
                    });
                    ui.add_space(6.0);
                }
            });
            return;
        }
        if self.terminal.is_none() && self.term_error.is_none() {
            let ctx = ui.ctx().clone();
            match Terminal::spawn(&self.cwd, move || ctx.request_repaint()) {
                Ok(t) => {
                    let mut t = t;
                    t.focused = true;
                    self.terminal = Some(t);
                }
                Err(e) => self.term_error = Some(e),
            }
        }
        if let Some(err) = &self.term_error {
            ui.label(RichText::new(err).color(p.danger));
            if ui.button("Try again").clicked() {
                self.term_error = None;
            }
            return;
        }
        let dark = ui.ctx().theme() == egui::Theme::Dark;
        if let Some(t) = self.terminal.as_mut() {
            t.ui(ui, dark);
        }
    }
}

/// Permission modes: what the engine calls them, and what the picker shows.
const MODES: [(&str, &str, &str); 3] = [
    ("strict", "Ask before changes", "Reading is free; edits and commands ask first"),
    ("auto", "Auto-accept", "Edits and commands run; risky ones still ask"),
    ("yolo", "Don't ask", "Everything runs without asking (except blocked commands)"),
];

impl App {
    /// The permission-mode dropdown in the message box.
    fn mode_picker(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let label = MODES.iter().find(|m| m.0 == self.mode).map(|m| m.1).unwrap_or("Ask before changes");
        let color = if self.mode == "yolo" { p.danger } else { p.muted };
        let mut pick: Option<&str> = None;
        egui::ComboBox::from_id_salt("mode")
            .selected_text(RichText::new(label).size(12.5).color(color))
            .width(ui.painter().layout_no_wrap(label.into(), FontId::proportional(12.5), color).size().x + 30.0)
            .show_ui(ui, |ui| {
                ui.set_min_width(300.0);
                for (key, name, about) in MODES {
                    let mut job = egui::text::LayoutJob::default();
                    RichText::new(name).size(13.5).color(p.text).append_to(&mut job, ui.style(), egui::FontSelection::Default, Align::Min);
                    RichText::new(format!("\n{about}")).size(11.5).color(p.muted).append_to(&mut job, ui.style(), egui::FontSelection::Default, Align::Min);
                    let r = ui.add(egui::Button::selectable(self.mode == key, job));
                    if r.clicked() {
                        pick = Some(key);
                    }
                }
            })
            .response
            .on_hover_text("When to ask before running tools");
        if let Some(m) = pick {
            self.set_mode(m);
        }
    }

    /// A card with the assistant's multiple-choice questions. Returns Some(skip) when answered.
    fn ask_card(&mut self, ui: &mut egui::Ui, p: &Palette, idx: usize) -> Option<bool> {
        let mut result = None;
        let it = &mut self.items[idx];
        let waiting = it.ask_id.is_some();
        Frame::new()
            .fill(p.card)
            .stroke(Stroke::new(1.0, if waiting { p.accent.gamma_multiply(0.7) } else { p.border }))
            .corner_radius(12)
            .inner_margin(Margin::symmetric(16, 12))
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                if !waiting {
                    ui.label(RichText::new("You answered").size(12.0).color(p.muted));
                    for q in &it.questions {
                        ui.label(RichText::new(&q.question).size(13.5).color(p.text));
                    }
                    ui.label(RichText::new(&it.text).size(13.5).strong().color(p.accent));
                    return;
                }
                for (qi, q) in it.questions.iter_mut().enumerate() {
                    if qi > 0 {
                        ui.add_space(8.0);
                    }
                    ui.label(RichText::new(&q.question).size(14.5).strong().color(p.text));
                    if q.multi {
                        ui.label(RichText::new("Pick any").size(11.5).color(p.muted));
                    }
                    ui.add_space(2.0);
                    ui.horizontal_wrapped(|ui| {
                        for (k, opt) in q.options.iter().enumerate() {
                            let on = q.picked.contains(&k);
                            let b = egui::Button::new(RichText::new(opt).size(13.0).color(if on { Color32::WHITE } else { p.text }))
                                .fill(if on { p.accent } else { p.bg })
                                .stroke(Stroke::new(1.0, if on { p.accent } else { p.border }))
                                .corner_radius(10);
                            if ui.add(b).clicked() {
                                if q.multi {
                                    if on {
                                        q.picked.retain(|x| *x != k);
                                    } else {
                                        q.picked.push(k);
                                    }
                                } else {
                                    q.picked = vec![k];
                                    q.other.clear();
                                }
                            }
                        }
                    });
                    let r = ui.add(
                        egui::TextEdit::singleline(&mut q.other)
                            .hint_text("Or type your own answer")
                            .desired_width(ui.available_width().min(420.0)),
                    );
                    if r.changed() && !q.multi && !q.other.is_empty() {
                        q.picked.clear();
                    }
                }
                ui.add_space(8.0);
                let ready = it.questions.iter().all(|q| !q.picked.is_empty() || !q.other.trim().is_empty());
                ui.horizontal(|ui| {
                    let send = egui::Button::new(RichText::new("Submit").color(Color32::WHITE))
                        .fill(if ready { p.accent } else { p.accent.gamma_multiply(0.45) })
                        .stroke(Stroke::NONE);
                    if ui.add_enabled(ready, send).clicked() {
                        result = Some(false);
                    }
                    if ui.button("Skip").on_hover_text("Let the assistant decide").clicked() {
                        result = Some(true);
                    }
                });
            });
        result
    }
}

/// Some fine-tuned models write a literal "\\n" instead of a line break. In prose (not in ``` blocks or
/// `inline code`), turn those into real line breaks, but only when there are two or more, so a lone
/// path such as C:\\new is left alone.
fn unescape_newlines(text: &str) -> std::borrow::Cow<'_, str> {
    if text.matches("\\n").count() < 2 {
        return std::borrow::Cow::Borrowed(text);
    }
    let mut out = String::with_capacity(text.len());
    let mut in_fence = false;
    for (i, line) in text.split('\n').enumerate() {
        if i > 0 {
            out.push('\n');
        }
        if line.trim_start().starts_with("```") {
            in_fence = !in_fence;
            out.push_str(line);
            continue;
        }
        if in_fence {
            out.push_str(line);
            continue;
        }
        for (j, part) in line.split('`').enumerate() {
            if j > 0 {
                out.push('`');
            }
            if j % 2 == 0 {
                out.push_str(&part.replace("\\n", "\n"));
            } else {
                out.push_str(part);
            }
        }
    }
    std::borrow::Cow::Owned(out)
}

#[cfg(test)]
mod unescape_tests {
    use super::unescape_newlines;

    #[test]
    fn prose_gets_line_breaks() {
        assert_eq!(unescape_newlines("a:\\n\\n- b\\n- c"), "a:\n\n- b\n- c");
    }

    #[test]
    fn code_is_left_alone() {
        let t = "x\\ny\\n`printf(\"\\n\")`\n```\nputs(\"\\n\")\n```";
        assert_eq!(unescape_newlines(t), "x\ny\n`printf(\"\\n\")`\n```\nputs(\"\\n\")\n```");
    }

    #[test]
    fn single_escape_is_kept() {
        assert_eq!(unescape_newlines("open C:\\new"), "open C:\\new");
    }
}
