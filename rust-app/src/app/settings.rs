//! Settings window: servers on your network (SSH), models on this computer, downloads,
//! context size, memory, permissions and the working folder.

use super::{palette, side_row, theme, App, McpForm, Palette, RowIcon};
use eframe::egui::{self, Align, Color32, Frame, Layout, Margin, RichText, ScrollArea, Stroke};
use serde_json::{json, Map, Value};

const CONTEXT_CHOICES: [i64; 4] = [8192, 16384, 32768, 65536];

fn k(t: i64) -> String {
    format!("{}K", t / 1024)
}

const TABS: [&str; 5] = ["Models", "Context", "Memory", "MCP", "General"];

impl App {
    pub(super) fn open_settings(&mut self) {
        self.settings.open = true;
        self.engine.send(json!({"cmd": "list_models"}));
        self.engine.send(json!({"cmd": "get_memory"}));
        self.engine.send(json!({"cmd": "mcp_list"}));
    }

    pub(super) fn settings_window(&mut self, ctx: &egui::Context) {
        if !self.settings.open {
            return;
        }
        let p = palette(ctx.theme() == egui::Theme::Dark);
        let screen = ctx.content_rect();
        let w = (screen.width() - 80.0).clamp(520.0, 820.0);
        let h = (screen.height() - 80.0).clamp(420.0, 640.0);
        let mut close = false;
        let modal = egui::Modal::new(egui::Id::new("settings"))
            .backdrop_color(Color32::from_black_alpha(70))
            .frame(
                Frame::new()
                    .fill(p.bg)
                    .stroke(Stroke::new(1.0, p.border))
                    .corner_radius(16)
                    .shadow(egui::Shadow { offset: [0, 8], blur: 32, spread: 0, color: Color32::from_black_alpha(40) })
                    .inner_margin(Margin::same(0)),
            )
            .show(ctx, |ui| {
                ui.set_width(w);
                ui.set_height(h);
                ui.horizontal(|ui| {
                    ui.spacing_mut().item_spacing.x = 0.0;
                    // left: section list
                    Frame::new().fill(p.sidebar).corner_radius(egui::CornerRadius { nw: 16, sw: 16, ne: 0, se: 0 }).inner_margin(Margin::symmetric(10, 16)).show(ui, |ui| {
                        ui.set_width(170.0);
                        ui.set_height(h - 32.0);
                        ui.vertical(|ui| {
                        ui.horizontal(|ui| {
                            ui.add_space(8.0);
                            ui.label(RichText::new("Settings").font(theme::serif(20.0)).color(p.text));
                        });
                        ui.add_space(14.0);
                        ui.spacing_mut().item_spacing.y = 2.0;
                        for (i, t) in TABS.iter().enumerate() {
                            if side_row(ui, &p, self.settings.tab == i, RowIcon::None, t).clicked() {
                                self.settings.tab = i;
                            }
                        }
                        });
                    });
                    // right: the chosen section
                    ui.vertical(|ui| {
                        ui.set_width(w - 190.0);
                        ui.add_space(14.0);
                        ui.horizontal(|ui| {
                            ui.add_space(24.0);
                            ui.label(RichText::new(TABS[self.settings.tab]).font(theme::serif(22.0)).color(p.text));
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                ui.add_space(14.0);
                                if close_button(ui, &p).on_hover_text("Close (Esc)").clicked() {
                                    close = true;
                                }
                            });
                        });
                        ui.add_space(6.0);
                        ScrollArea::vertical().auto_shrink([false, false]).show(ui, |ui| {
                            Frame::new().inner_margin(Margin { left: 24, right: 24, top: 4, bottom: 24 }).show(ui, |ui| {
                                ui.set_width(w - 190.0 - 48.0);
                                self.settings_body(ui, &p);
                            });
                        });
                    });
                });
            });
        if close || modal.should_close() {
            self.settings.open = false;
        }
    }

    fn settings_body(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let loading = self.state == "loading" || self.state == "starting";
        if loading && !self.detail.is_empty() {
            note_box(ui, p.sidebar, |ui| {
                ui.spinner();
                ui.label(RichText::new(&self.detail).size(12.5));
            });
        }
        if let Some(err) = self.error.clone() {
            let mut clear = false;
            note_box(ui, p.danger.gamma_multiply(0.12), |ui| {
                ui.label(RichText::new("⚠").color(p.danger));
                ui.add(egui::Label::new(RichText::new(err).size(12.5).color(p.danger)).wrap());
                if close_button(ui, p).clicked() {
                    clear = true;
                }
            });
            if clear {
                self.error = None;
            }
        }
        let mut use_model: Option<String> = None;
        let mut remove_remote: Option<String> = None;
        let mut forget: Option<String> = None;
        let mut set_ctx: Option<i64> = None;
        let idle = !self.busy && !loading;

        match self.settings.tab {
            0 => {
                // ───────── servers ─────────
                section(ui, p, "Servers on your network", "Models running on another computer, reached over SSH.");
                let servers: Vec<usize> = (0..self.models.len()).filter(|&i| self.models[i].remote).collect();
                list_card(ui, p, |ui| {
                    if servers.is_empty() {
                        empty_row(ui, p, "None yet. Connect to a computer that runs Ollama or llama.cpp.");
                    }
                    for (n, &i) in servers.iter().enumerate() {
                        let m = &self.models[i];
                        if n > 0 {
                            divider(ui, p);
                        }
                        model_row(ui, p, m.current, &m.label, &format!("{} · over SSH", m.detail), p.muted, |ui| {
                            if ui.add(secondary(p, "Remove")).clicked() {
                                remove_remote = Some(m.key.trim_start_matches("remote:").to_string());
                            }
                            use_or_badge(ui, p, m.current, idle, || use_model = Some(m.key.clone()));
                        });
                    }
                });
                ui.add_space(8.0);
                let label = if self.settings.connect_open { "Hide the connect form" } else { "Connect to a server…" };
                if ui.add(secondary(p, label)).clicked() {
                    self.settings.connect_open = !self.settings.connect_open;
                    if self.settings.host.is_empty() {
                        self.settings.host = self.ssh_hosts.first().cloned().unwrap_or_default();
                    }
                }
                if self.settings.connect_open {
                    ui.add_space(8.0);
                    self.connect_form(ui, p);
                }

                // ───────── models on this computer ─────────
                section(ui, p, "On this computer", "MLX model folders and GGUF files (run through llama.cpp).");
                list_card(ui, p, |ui| {
                    let local: Vec<_> = self.models.iter().filter(|m| !m.remote).collect();
                    if local.is_empty() {
                        empty_row(ui, p, "No models found yet.");
                    }
                    for (n, m) in local.iter().enumerate() {
                        if n > 0 {
                            divider(ui, p);
                        }
                        let mut info = size_text(m.size_gb);
                        if m.source == "folder" {
                            info.push_str(" · your folder");
                        }
                        if m.source == "gguf" {
                            info.push_str(" · GGUF via llama.cpp");
                        }
                        let mut color = p.muted;
                        if !m.tools {
                            info.push_str(" · no tool support");
                            color = p.danger;
                        }
                        if !m.fits {
                            info.push_str(&format!(" · {}", m.why));
                            color = p.danger;
                        }
                        model_row(ui, p, m.current, &m.label, &info, color, |ui| {
                            if m.source != "downloaded" && ui.add(secondary(p, "Remove")).clicked() {
                                forget = Some(m.path.clone());
                            }
                            use_or_badge(ui, p, m.current, idle && m.fits, || use_model = Some(m.key.clone()));
                        });
                    }
                });
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    if ui.add_enabled(idle, secondary(p, "Locate model folder…")).clicked() {
                        if let Some(dir) = rfd::FileDialog::new().set_title("Choose a model folder").pick_folder() {
                            use_model = Some(dir.to_string_lossy().to_string());
                        }
                    }
                    if ui.add_enabled(idle, secondary(p, "Locate GGUF file…")).clicked() {
                        if let Some(f) = rfd::FileDialog::new().add_filter("GGUF model", &["gguf"]).pick_file() {
                            use_model = Some(f.to_string_lossy().to_string());
                        }
                    }
                });

                // ───────── downloads ─────────
                let gguf = self.model_kind == "gguf";
                section(ui, p, "Get a model", if gguf { "Downloads a GGUF file from Hugging Face and runs it with llama.cpp." } else { "Downloads from Hugging Face, then switches to it." });
                list_card(ui, p, |ui| {
                    let recs: Vec<_> = self.recommended.iter().filter(|r| !r.downloaded).collect();
                    if recs.is_empty() {
                        empty_row(ui, p, "All suggested models are already downloaded.");
                    }
                    for (n, r) in recs.iter().enumerate() {
                        if n > 0 {
                            divider(ui, p);
                        }
                        let sub = format!("{} · about {}", r.about, size_text(r.size_gb));
                        let title = if r.label.is_empty() { r.name.rsplit('/').next().unwrap_or(&r.name) } else { &r.label };
                        model_row(ui, p, false, title, &sub, if r.fits { p.muted } else { p.danger }, |ui| {
                            if ui.add_enabled(r.fits && idle, secondary(p, "Download")).clicked() {
                                use_model = Some(r.name.clone());
                            }
                        });
                    }
                });
                ui.add_space(8.0);
                ui.horizontal(|ui| {
                    ui.add(
                        egui::TextEdit::singleline(&mut self.settings.custom_hf)
                            .hint_text(if gguf { "Any GGUF on Hugging Face: owner/repo/file.gguf" } else { "Any Hugging Face name, e.g. mlx-community/…-4bit" })
                            .margin(Margin::symmetric(10, 6))
                            .desired_width((ui.available_width() - 110.0).max(120.0)),
                    );
                    let name = self.settings.custom_hf.trim().to_string();
                    if ui.add_enabled(!name.is_empty() && !self.busy, secondary(p, "Download")).clicked() {
                        use_model = Some(name);
                        self.settings.custom_hf.clear();
                    }
                });
                if gguf {
                    ui.hyperlink_to(RichText::new("Browse GGUF models on Hugging Face").size(12.5), "https://huggingface.co/models?library=gguf");
                } else {
                    ui.hyperlink_to(RichText::new("Browse MLX models on Hugging Face").size(12.5), "https://huggingface.co/mlx-community");
                }
            }
            1 => {
                let c = &self.context;
                section(ui, p, "How much the model remembers", "Bigger is more memory of the chat, but uses more RAM and is slower.");
                list_card(ui, p, |ui| {
                    let mut choices: Vec<(i64, String, bool)> =
                        vec![(0, format!("Auto · {} for this model on this computer", k(c.auto.max(0))), true)];
                    for (tokens, gb, fits, why) in &c.options {
                        let detail = if !fits {
                            why.clone()
                        } else if *gb > 0.0 {
                            format!("uses about {gb:.1} GB of memory")
                        } else {
                            "handled by the server / llama.cpp".into()
                        };
                        choices.push((*tokens, format!("{} · {}", k(*tokens), detail), *fits));
                    }
                    for (n, (tokens, text, fits)) in choices.iter().enumerate() {
                        if n > 0 {
                            divider(ui, p);
                        }
                        Frame::new().inner_margin(Margin::symmetric(14, 8)).show(ui, |ui| {
                            ui.set_width(ui.available_width());
                            let r = ui.add_enabled(*fits && !self.busy, egui::RadioButton::new(c.setting == *tokens, RichText::new(text).size(13.5)));
                            if r.clicked() {
                                set_ctx = Some(*tokens);
                            }
                        });
                    }
                });
                ui.add_space(8.0);
                if c.safe > 0 {
                    ui.label(
                        RichText::new(format!(
                            "This computer can hold about {} with this model{}.",
                            k(c.safe),
                            if c.model_max > 0 { format!(" (the model supports {})", k(c.model_max)) } else { String::new() }
                        ))
                        .size(12.5)
                        .color(p.muted),
                    );
                }
                if !c.note.is_empty() {
                    // "Limited to …" is a warning; other notes (e.g. "Running on gpu-box over SSH") are just information
                    let color = if c.note.starts_with("Limited") { p.danger } else { p.muted };
                    ui.label(RichText::new(&c.note).size(12.5).color(color));
                }
            }
            2 => {
                section(ui, p, "What the assistant remembers", "Facts used in every chat, one per line. The assistant can add to this too.");
                ui.add(
                    egui::TextEdit::multiline(&mut self.settings.memory_draft)
                        .desired_rows(10)
                        .margin(Margin::same(12))
                        .desired_width(f32::INFINITY),
                );
                ui.add_space(8.0);
                let changed = self.settings.memory_draft != self.memory;
                ui.with_layout(Layout::right_to_left(Align::Min), |ui| {
                    if ui.add_enabled(changed && self.settings.memory_loaded, primary(p, "Save")).clicked() {
                        self.engine.send(json!({"cmd": "set_memory", "text": self.settings.memory_draft}));
                    }
                    if changed && ui.add(secondary(p, "Discard")).clicked() {
                        self.settings.memory_draft = self.memory.clone();
                    }
                });
            }
            3 => self.mcp_tab(ui, p),
            _ => {
                section(ui, p, "Permissions", "When the assistant asks before running a tool. Blocked commands never run.");
                let mut pick_mode: Option<&str> = None;
                list_card(ui, p, |ui| {
                    for (n, (key, name, about)) in super::MODES.iter().enumerate() {
                        if n > 0 {
                            divider(ui, p);
                        }
                        let on = self.mode == *key;
                        model_row(ui, p, on, name, about, p.muted, |ui| {
                            if !on && ui.add(secondary(p, "Use")).clicked() {
                                pick_mode = Some(key);
                            }
                        });
                    }
                });
                if let Some(m) = pick_mode {
                    self.set_mode(m);
                }
                section(ui, p, "Thinking effort", "How long reasoning models think before answering. Models that can't change it ignore this.");
                let mut pick_effort: Option<&str> = None;
                list_card(ui, p, |ui| {
                    Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal_wrapped(|ui| {
                            for (key, name) in [("auto", "Model default"), ("off", "Off"), ("low", "Low"), ("medium", "Medium"), ("high", "High")] {
                                if ui.add(egui::Button::selectable(self.effort == key, RichText::new(name).size(13.0))).clicked() {
                                    pick_effort = Some(key);
                                }
                            }
                        });
                    });
                });
                if let Some(e) = pick_effort {
                    self.effort = e.to_string();
                    self.engine.send(json!({"cmd": "send_local", "text": format!("/effort {e}")}));
                }
                section(ui, p, "Working folder", "Where the assistant reads and writes files.");
                list_card(ui, p, |ui| {
                    let cwd = if self.cwd.is_empty() { "(none)".to_string() } else { self.cwd.clone() };
                    let mut pick = false;
                    model_row(ui, p, false, &cwd, "", p.muted, |ui| {
                        if ui.add(secondary(p, "Choose…")).clicked() {
                            pick = true;
                        }
                    });
                    if pick {
                        self.pick_folder();
                    }
                });
                section(ui, p, "Shortcuts", "");
                for (keys, what) in [("⌘ ,", "Settings"), ("Ctrl `", "Show or hide the terminal"), ("Return", "Send (or steer while it works)"), ("Shift Return", "New line"), ("/help", "Slash commands")] {
                    ui.horizontal(|ui| {
                        ui.label(RichText::new(keys).font(egui::FontId::monospace(12.0)).background_color(p.user).color(p.text));
                        ui.label(RichText::new(what).size(13.0).color(p.muted));
                    });
                }
            }
        }

        // apply choices after drawing (avoids borrowing self twice)
        if let Some(m) = use_model {
            self.engine.send(json!({"cmd": "set_model", "model": m}));
        }
        if let Some(id) = remove_remote {
            self.engine.send(json!({"cmd": "remove_remote", "id": id}));
        }
        if let Some(path) = forget {
            self.engine.send(json!({"cmd": "forget_model", "path": path}));
        }
        if let Some(t) = set_ctx {
            self.engine.send(json!({"cmd": "set_context", "tokens": t}));
        }
    }

    /// "Connect to a Server": SSH host → Test → pick model + context → Connect & Use.
    fn connect_form(&mut self, ui: &mut egui::Ui, p: &Palette) {
        egui::Frame::new()
            .fill(p.card)
            .stroke(egui::Stroke::new(1.0, p.border))
            .corner_radius(12)
            .inner_margin(egui::Margin::same(14))
            .show(ui, |ui| {
                ui.label(
                    RichText::new(
                        "Use a model running on another computer (Ollama or llama.cpp). The app connects through an \
                         encrypted SSH tunnel, so the server doesn't need to be open on your network.",
                    )
                    .small()
                    .color(p.muted),
                );
                egui::Grid::new("connect").num_columns(2).spacing([10.0, 8.0]).show(ui, |ui| {
                    ui.label("SSH host");
                    ui.horizontal(|ui| {
                        ui.add(egui::TextEdit::singleline(&mut self.settings.host).hint_text("e.g. gpu-box or user@192.168.1.44").desired_width(220.0));
                        if !self.ssh_hosts.is_empty() {
                            egui::ComboBox::from_id_salt("ssh_hosts").selected_text("From SSH config").show_ui(ui, |ui| {
                                for h in &self.ssh_hosts {
                                    if ui.selectable_label(self.settings.host == *h, h).clicked() {
                                        self.settings.host = h.clone();
                                    }
                                }
                            });
                        }
                    });
                    ui.end_row();
                    ui.label("Server port");
                    ui.add(egui::TextEdit::singleline(&mut self.settings.port).hint_text("11434 Ollama · 8080 llama.cpp").desired_width(220.0));
                    ui.end_row();
                });

                let host = self.settings.host.trim().to_string();
                let port: i64 = self.settings.port.trim().parse().unwrap_or(11434);
                let probe_ok = self.probe.as_ref().map(|pr| pr.ok && pr.host == host).unwrap_or(false);
                ui.horizontal(|ui| {
                    let label = if self.settings.testing { "Testing…" } else { "Test Connection" };
                    if ui.add_enabled(!host.is_empty() && !self.settings.testing, secondary(p, label)).clicked() {
                        self.settings.testing = true;
                        self.probe = None;
                        self.engine.send(json!({"cmd": "probe_remote", "ssh_host": host, "remote_port": port}));
                    }
                    if self.settings.testing {
                        ui.spinner();
                    }
                    if let Some(pr) = self.probe.as_ref().filter(|pr| pr.host == host) {
                        if pr.ok {
                            ui.label(RichText::new(format!("✔ Connected · {} model(s)", pr.models.len())).color(p.success));
                        } else {
                            ui.label(RichText::new("✕ Failed").color(p.danger));
                        }
                    }
                });
                if let Some(pr) = self.probe.as_ref().filter(|pr| pr.host == host && !pr.ok) {
                    ui.add(egui::Label::new(RichText::new(&pr.error).small().color(p.danger)).wrap());
                }
                if probe_ok {
                    let models = self.probe.as_ref().map(|pr| pr.models.clone()).unwrap_or_default();
                    egui::Grid::new("connect2").num_columns(2).spacing([10.0, 8.0]).show(ui, |ui| {
                        ui.label("Model");
                        egui::ComboBox::from_id_salt("remote_model")
                            .selected_text(&self.settings.remote_model)
                            .width(260.0)
                            .show_ui(ui, |ui| {
                                for m in &models {
                                    ui.selectable_value(&mut self.settings.remote_model, m.clone(), m);
                                }
                            });
                        ui.end_row();
                        ui.label("Context");
                        egui::ComboBox::from_id_salt("remote_ctx")
                            .selected_text(k(self.settings.remote_ctx))
                            .show_ui(ui, |ui| {
                                for t in CONTEXT_CHOICES {
                                    ui.selectable_value(&mut self.settings.remote_ctx, t, k(t));
                                }
                            });
                        ui.end_row();
                        ui.label("Name");
                        ui.add(egui::TextEdit::singleline(&mut self.settings.remote_name).hint_text("e.g. Home PC (RTX 4090)").desired_width(220.0));
                        ui.end_row();
                    });
                    ui.label(RichText::new("Match the context the server uses for this model (Ollama: num_ctx).").small().color(p.muted));
                    let can = !self.settings.remote_model.is_empty() && !self.busy;
                    if ui
                        .add_enabled(can, primary(p, "Connect & Use"))
                        .clicked()
                    {
                        let name = if self.settings.remote_name.trim().is_empty() { host.clone() } else { self.settings.remote_name.trim().to_string() };
                        self.engine.send(json!({"cmd": "add_remote", "name": name, "ssh_host": host, "remote_port": port,
                            "model": self.settings.remote_model, "context_tokens": self.settings.remote_ctx, "use": true}));
                        self.settings.connect_open = false;
                        self.settings.remote_name.clear();
                        self.probe = None;
                    }
                }
            });
    }
}

/// "105 MB" under 1 GB, else "4.7 GB".
fn size_text(gb: f64) -> String {
    if gb > 0.0 && gb < 1.0 {
        format!("{:.0} MB", gb * 1000.0)
    } else {
        format!("{:.1} GB", gb)
    }
}

fn section(ui: &mut egui::Ui, p: &Palette, title: &str, sub: &str) {
    ui.add_space(18.0);
    ui.label(RichText::new(title).size(14.5).strong().color(p.text));
    if !sub.is_empty() {
        ui.label(RichText::new(sub).size(12.5).color(p.muted));
    }
    ui.add_space(6.0);
}

/// A rounded, outlined box holding rows separated by thin lines.
fn list_card(ui: &mut egui::Ui, p: &Palette, add: impl FnOnce(&mut egui::Ui)) {
    Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.border)).corner_radius(12).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.spacing_mut().item_spacing.y = 0.0;
        add(ui);
    });
}

fn divider(ui: &mut egui::Ui, p: &Palette) {
    let (r, _) = ui.allocate_exact_size(egui::vec2(ui.available_width(), 1.0), egui::Sense::hover());
    ui.painter().hline(r.x_range().shrink(14.0), r.center().y, Stroke::new(1.0, p.border));
}

fn empty_row(ui: &mut egui::Ui, p: &Palette, text: &str) {
    Frame::new().inner_margin(Margin::symmetric(14, 12)).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.label(RichText::new(text).size(13.0).color(p.muted));
    });
}

/// Name + one line of detail on the left, buttons on the right.
fn model_row(ui: &mut egui::Ui, p: &Palette, current: bool, title: &str, sub: &str, sub_color: Color32, right: impl FnOnce(&mut egui::Ui)) {
    Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(|ui| {
            ui.spacing_mut().item_spacing.y = 2.0;
            if current {
                let (r, _) = ui.allocate_exact_size(egui::vec2(8.0, 8.0), egui::Sense::hover());
                ui.painter().circle_filled(r.center(), 4.0, p.accent);
            }
            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                right(ui);
                ui.with_layout(Layout::top_down(Align::Min), |ui| {
                    ui.add(egui::Label::new(RichText::new(title).size(14.0).color(p.text)).truncate());
                    if !sub.is_empty() {
                        ui.add(egui::Label::new(RichText::new(sub).size(12.0).color(sub_color)).truncate());
                    }
                });
            });
        });
    });
}

fn use_or_badge(ui: &mut egui::Ui, p: &Palette, current: bool, enabled: bool, mut on_use: impl FnMut()) {
    if current {
        ui.add_space(4.0);
        ui.label(RichText::new(" In use ").size(12.0).color(p.accent).background_color(p.accent.gamma_multiply(0.12)));
    } else if ui.add_enabled(enabled, primary(p, "Use")).clicked() {
        on_use();
    }
}

fn primary(p: &Palette, text: &str) -> egui::Button<'static> {
    egui::Button::new(RichText::new(text.to_string()).size(13.0).color(Color32::WHITE))
        .fill(p.accent)
        .stroke(Stroke::NONE)
        .corner_radius(8)
}

fn secondary(p: &Palette, text: &str) -> egui::Button<'static> {
    egui::Button::new(RichText::new(text.to_string()).size(13.0).color(p.text))
        .fill(p.card)
        .stroke(Stroke::new(1.0, p.border))
        .corner_radius(8)
}

fn note_box(ui: &mut egui::Ui, fill: Color32, add: impl FnOnce(&mut egui::Ui)) {
    Frame::new().fill(fill).corner_radius(10).inner_margin(Margin::symmetric(12, 8)).show(ui, |ui| {
        ui.set_width(ui.available_width());
        ui.horizontal(add);
    });
}

/// A drawn "×" (no font glyph needed).
pub(super) fn close_button(ui: &mut egui::Ui, p: &Palette) -> egui::Response {
    let (r, resp) = ui.allocate_exact_size(egui::vec2(28.0, 28.0), egui::Sense::click());
    resp.widget_info(|| egui::WidgetInfo::labeled(egui::WidgetType::Button, true, "Close"));
    if resp.hovered() {
        ui.painter().rect_filled(r, 7.0, p.hover);
    }
    let c = r.center();
    let st = Stroke::new(1.6, if resp.hovered() { p.text } else { p.muted });
    ui.painter().line_segment([c + egui::vec2(-5.0, -5.0), c + egui::vec2(5.0, 5.0)], st);
    ui.painter().line_segment([c + egui::vec2(5.0, -5.0), c + egui::vec2(-5.0, 5.0)], st);
    resp
}

/// "KEY=value" or "Key: value" lines → a JSON object. A key with no value keeps the saved one (null).
fn parse_pairs(text: &str, sep: char) -> Map<String, Value> {
    let mut out = Map::new();
    for line in text.lines() {
        let line = line.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        match line.split_once(sep) {
            Some((k, v)) => out.insert(k.trim().to_string(), Value::String(v.trim().to_string())),
            None => out.insert(line.to_string(), Value::Null),
        };
    }
    out
}

impl App {
    fn mcp_tab(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let path = if self.mcp_path.is_empty() { "~/.localpilot/mcp.json".to_string() } else { self.mcp_path.clone() };
        section(
            ui,
            p,
            "MCP servers",
            &format!("Give the assistant more tools: GitHub, databases, a browser, your own scripts. Saved in {path}."),
        );
        if let Some((note, is_err)) = self.mcp_note.clone() {
            let mut clear = false;
            note_box(ui, if is_err { p.danger.gamma_multiply(0.12) } else { p.sidebar }, |ui| {
                ui.add(egui::Label::new(RichText::new(note).size(12.5).color(if is_err { p.danger } else { p.text })).wrap());
                ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                    if close_button(ui, p).clicked() {
                        clear = true;
                    }
                });
            });
            if clear {
                self.mcp_note = None;
            }
            ui.add_space(6.0);
        }
        if self.settings.mcp_form.is_none() {
            ui.horizontal(|ui| {
                if ui.add(primary(p, "Add server")).clicked() {
                    self.settings.mcp_form = Some(McpForm::default());
                    self.mcp_note = None;
                }
                if ui.add(secondary(p, "Import from Claude")).on_hover_text("Copy servers from the Claude desktop app and Claude Code").clicked() {
                    self.engine.send(json!({"cmd": "mcp_import"}));
                }
                if !self.mcp.is_empty() && ui.add(secondary(p, "Reload all")).clicked() {
                    self.engine.send(json!({"cmd": "mcp_reload"}));
                }
            });
            ui.add_space(8.0);
        } else {
            self.mcp_form_ui(ui, p);
            ui.add_space(8.0);
        }

        let mut send: Vec<Value> = vec![];
        let mut edit: Option<McpForm> = None;
        let mut confirm = self.settings.mcp_confirm_remove.clone();
        list_card(ui, p, |ui| {
            if self.mcp.is_empty() {
                empty_row(ui, p, "No servers yet. Add one, or import the ones you use in Claude.");
            }
            for (n, m) in self.mcp.iter().enumerate() {
                if n > 0 {
                    divider(ui, p);
                }
                let (dot, status) = match m.state.as_str() {
                    "connected" => (p.success, format!("Connected · {} tool{}", m.tools.len(), if m.tools.len() == 1 { "" } else { "s" })),
                    "starting" => (p.accent, "Starting…".to_string()),
                    "error" => (p.danger, format!("Error: {}", m.error)),
                    "off" => (p.muted, "Off".to_string()),
                    _ => (p.muted, "Not running".to_string()),
                };
                Frame::new().inner_margin(Margin::symmetric(14, 10)).show(ui, |ui| {
                    ui.set_width(ui.available_width());
                    ui.spacing_mut().item_spacing.y = 3.0;
                    ui.horizontal(|ui| {
                        let (r, _) = ui.allocate_exact_size(egui::vec2(10.0, 10.0), egui::Sense::hover());
                        ui.painter().circle_filled(r.center(), 4.0, dot);
                        if m.state == "starting" {
                            ui.ctx().request_repaint_after(std::time::Duration::from_millis(300));
                        }
                        ui.label(RichText::new(&m.name).size(14.0).strong().color(p.text));
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            if confirm.as_deref() == Some(m.name.as_str()) {
                                let del = egui::Button::new(RichText::new("Remove").size(13.0).color(Color32::WHITE)).fill(p.danger).stroke(Stroke::NONE).corner_radius(8);
                                if ui.add(del).clicked() {
                                    send.push(json!({"cmd": "mcp_remove", "name": m.name}));
                                    confirm = None;
                                }
                                if ui.add(secondary(p, "Keep")).clicked() {
                                    confirm = None;
                                }
                                return;
                            }
                            if ui.add(secondary(p, "Remove")).clicked() {
                                confirm = Some(m.name.clone());
                            }
                            if ui.add(secondary(p, "Edit")).clicked() {
                                let is_url = m.kind == "url";
                                let keys = if is_url { &m.headers } else { &m.env };
                                edit = Some(McpForm {
                                    old_name: m.name.clone(),
                                    name: m.name.clone(),
                                    is_url,
                                    command_line: if is_url { String::new() } else { m.target.clone() },
                                    url: if is_url { m.target.clone() } else { String::new() },
                                    pairs: keys.join("\n"),
                                });
                            }
                            let on = m.state != "off";
                            if on && m.state != "starting" && ui.add(secondary(p, "Reload")).clicked() {
                                send.push(json!({"cmd": "mcp_reload", "name": m.name}));
                            }
                            if ui.add(secondary(p, if on { "Turn off" } else { "Turn on" })).clicked() {
                                send.push(json!({"cmd": "mcp_enable", "name": m.name, "enabled": !on}));
                            }
                        });
                    });
                    let color = if m.state == "error" { p.danger } else { p.muted };
                    ui.add(egui::Label::new(RichText::new(status).size(12.0).color(color)).wrap());
                    ui.add(egui::Label::new(RichText::new(&m.target).font(egui::FontId::monospace(11.5)).color(p.muted)).truncate());
                    if !m.tools.is_empty() {
                        egui::CollapsingHeader::new(RichText::new("Tools").size(12.0).color(p.muted))
                            .id_salt(("mcp-tools", &m.name))
                            .show(ui, |ui| {
                                for (name, about) in &m.tools {
                                    ui.horizontal_wrapped(|ui| {
                                        ui.label(RichText::new(name).font(egui::FontId::monospace(12.0)).color(p.text));
                                        if !about.is_empty() {
                                            ui.label(RichText::new(about).size(12.0).color(p.muted));
                                        }
                                    });
                                }
                            });
                    }
                });
            }
        });
        self.settings.mcp_confirm_remove = confirm;
        if let Some(f) = edit {
            self.settings.mcp_form = Some(f);
            self.mcp_note = None;
        }
        for c in send {
            self.engine.send(c);
        }
        section(ui, p, "How the assistant uses them", "");
        ui.label(
            RichText::new(
                "Each tool shows up as mcp__server__tool. MCP tools always ask before running in \"Ask before changes\" mode. \
                 Changes apply to the next message you send. Type /mcp in a chat to see what is connected.",
            )
            .size(12.5)
            .color(p.muted),
        );
    }

    fn mcp_form_ui(&mut self, ui: &mut egui::Ui, p: &Palette) {
        let Some(mut f) = self.settings.mcp_form.clone() else { return };
        let mut save = false;
        let mut cancel = false;
        Frame::new().fill(p.card).stroke(Stroke::new(1.0, p.accent.gamma_multiply(0.6))).corner_radius(12).inner_margin(Margin::same(14)).show(ui, |ui| {
            ui.set_width(ui.available_width());
            ui.label(RichText::new(if f.old_name.is_empty() { "Add an MCP server" } else { "Edit server" }).size(14.0).strong().color(p.text));
            ui.add_space(6.0);
            let field_w = ui.available_width();
            ui.label(RichText::new("Name").size(12.5).color(p.muted));
            ui.add(egui::TextEdit::singleline(&mut f.name).hint_text("github").desired_width(field_w.min(260.0)));
            ui.add_space(4.0);
            ui.horizontal(|ui| {
                if ui.add(egui::Button::selectable(!f.is_url, RichText::new("Run a command").size(13.0))).clicked() {
                    f.is_url = false;
                }
                if ui.add(egui::Button::selectable(f.is_url, RichText::new("Connect to a URL").size(13.0))).clicked() {
                    f.is_url = true;
                }
            });
            ui.add_space(4.0);
            if f.is_url {
                ui.label(RichText::new("URL").size(12.5).color(p.muted));
                ui.add(egui::TextEdit::singleline(&mut f.url).hint_text("https://example.com/mcp").desired_width(field_w));
                ui.label(RichText::new("Headers (optional, one per line)").size(12.5).color(p.muted));
                ui.add(egui::TextEdit::multiline(&mut f.pairs).hint_text("Authorization: Bearer …").desired_rows(2).desired_width(field_w).font(egui::TextStyle::Monospace));
            } else {
                ui.label(RichText::new("Command").size(12.5).color(p.muted));
                ui.add(
                    egui::TextEdit::singleline(&mut f.command_line)
                        .hint_text("npx -y @modelcontextprotocol/server-filesystem ~/Documents")
                        .desired_width(field_w)
                        .font(egui::TextStyle::Monospace),
                );
                ui.label(RichText::new("Environment variables (optional, one per line)").size(12.5).color(p.muted));
                ui.add(egui::TextEdit::multiline(&mut f.pairs).hint_text("GITHUB_TOKEN=…").desired_rows(2).desired_width(field_w).font(egui::TextStyle::Monospace));
            }
            if !f.old_name.is_empty() && !f.pairs.trim().is_empty() {
                ui.label(RichText::new("Saved values are hidden. A name on its own keeps its saved value.").size(11.5).color(p.muted));
            }
            ui.add_space(8.0);
            let ready = !f.name.trim().is_empty() && if f.is_url { !f.url.trim().is_empty() } else { !f.command_line.trim().is_empty() };
            ui.horizontal(|ui| {
                if ui.add_enabled(ready, primary(p, if f.old_name.is_empty() { "Add and connect" } else { "Save and reconnect" })).clicked() {
                    save = true;
                }
                if ui.add(secondary(p, "Cancel")).clicked() {
                    cancel = true;
                }
            });
        });
        if save {
            let mut cmd = json!({"cmd": "mcp_save", "name": f.name.trim(), "old_name": f.old_name});
            if f.is_url {
                cmd["url"] = json!(f.url.trim());
                cmd["headers"] = Value::Object(parse_pairs(&f.pairs, ':'));
            } else {
                cmd["command_line"] = json!(f.command_line.trim());
                cmd["env"] = Value::Object(parse_pairs(&f.pairs, '='));
            }
            self.engine.send(cmd);
            self.mcp_note = None;
            self.settings.mcp_form = None;
        } else if cancel {
            self.settings.mcp_form = None;
        } else {
            self.settings.mcp_form = Some(f);
        }
    }
}
