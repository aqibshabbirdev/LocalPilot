//! A real terminal: your shell in a pseudo-terminal (PTY), drawn with egui.
//! portable-pty runs the shell (PTY on macOS/Linux, ConPTY on Windows); vt100 keeps the screen
//! (colours, cursor, scrollback), so full-screen programs like vim, top and htop work.

use eframe::egui::{self, Color32, FontId, Key, Rect, Sense, Stroke, Vec2};
use portable_pty::{native_pty_system, Child, CommandBuilder, MasterPty, PtySize};
use std::io::{Read, Write};
use std::num::NonZeroU16;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::thread;

pub struct Terminal {
    parser: Arc<Mutex<vt100::Parser>>,
    writer: Box<dyn Write + Send>,
    master: Box<dyn MasterPty + Send>,
    child: Box<dyn Child + Send + Sync>,
    exited: Arc<AtomicBool>,
    rows: u16,
    cols: u16,
    pub focused: bool,
    scroll: usize,
}

fn nz(v: u16) -> NonZeroU16 {
    NonZeroU16::new(v.max(1)).unwrap()
}

impl Terminal {
    /// Start the user's shell in `cwd`.
    pub fn spawn(cwd: &str, repaint: impl Fn() + Send + 'static) -> Result<Terminal, String> {
        let (rows, cols) = (24u16, 80u16);
        let pair = native_pty_system()
            .openpty(PtySize { rows, cols, pixel_width: 0, pixel_height: 0 })
            .map_err(|e| format!("could not open a terminal: {e}"))?;
        let mut cmd = CommandBuilder::new_default_prog(); // $SHELL on macOS/Linux, cmd/PowerShell on Windows
        if !cwd.is_empty() && std::path::Path::new(cwd).is_dir() {
            cmd.cwd(cwd);
        }
        cmd.env("TERM", "xterm-256color");
        cmd.env("COLORTERM", "truecolor");
        let child = pair.slave.spawn_command(cmd).map_err(|e| format!("could not start the shell: {e}"))?;
        drop(pair.slave);
        let mut reader = pair.master.try_clone_reader().map_err(|e| e.to_string())?;
        let writer = pair.master.take_writer().map_err(|e| e.to_string())?;
        let parser = Arc::new(Mutex::new(vt100::Parser::new(nz(rows), nz(cols), 5000)));
        let exited = Arc::new(AtomicBool::new(false));
        {
            let parser = parser.clone();
            let exited = exited.clone();
            thread::spawn(move || {
                let mut buf = [0u8; 8192];
                loop {
                    match reader.read(&mut buf) {
                        Ok(0) | Err(_) => break,
                        Ok(n) => {
                            if let Ok(mut p) = parser.lock() {
                                p.process(&buf[..n]);
                            }
                            repaint();
                        }
                    }
                }
                exited.store(true, Ordering::SeqCst);
                repaint();
            });
        }
        Ok(Terminal { parser, writer, master: pair.master, child, exited, rows, cols, focused: false, scroll: 0 })
    }

    pub fn exited(&self) -> bool {
        self.exited.load(Ordering::SeqCst)
    }

    pub fn write(&mut self, bytes: &[u8]) {
        self.scroll = 0; // typing jumps back to the live screen
        let _ = self.writer.write_all(bytes);
        let _ = self.writer.flush();
    }

    fn resize(&mut self, rows: u16, cols: u16) {
        if rows == self.rows && cols == self.cols {
            return;
        }
        self.rows = rows;
        self.cols = cols;
        let _ = self.master.resize(PtySize { rows, cols, pixel_width: 0, pixel_height: 0 });
        if let Ok(mut p) = self.parser.lock() {
            p.set_size(nz(rows), nz(cols));
        }
    }

    /// Visible text (for "Add to chat").
    pub fn screen_text(&self) -> String {
        self.parser.lock().map(|p| p.screen().contents()).unwrap_or_default().trim_end().to_string()
    }

    /// Draw the screen and handle keyboard/mouse. Takes all the space it is given.
    pub fn ui(&mut self, ui: &mut egui::Ui, dark: bool) {
        let font = FontId::monospace(13.0);
        let (cw, ch) = ui.ctx().fonts_mut(|f| (f.glyph_width(&font, 'M'), f.row_height(&font)));
        let size = ui.available_size();
        let (rect, response) = ui.allocate_exact_size(size, Sense::click_and_drag());
        if response.clicked() || response.drag_started() {
            self.focused = true;
            response.request_focus();
        }
        if ui.input(|i| i.pointer.any_pressed()) && !response.hovered() {
            self.focused = false; // clicked somewhere else (e.g. the chat box)
        }
        let cols = ((rect.width() - 8.0) / cw).floor().max(10.0) as u16;
        let rows = ((rect.height() - 8.0) / ch).floor().max(4.0) as u16;
        self.resize(rows, cols);

        // mouse wheel scrolls back through history
        if response.hovered() {
            let dy = ui.input(|i| i.smooth_scroll_delta.y);
            if dy.abs() > 0.5 {
                let max = self.parser.lock().map(|mut p| {
                    p.screen_mut().set_scrollback(usize::MAX);
                    p.screen().scrollback()
                }).unwrap_or(0);
                let step = (dy / ch).round() as isize;
                self.scroll = (self.scroll as isize + step).clamp(0, max as isize) as usize;
            }
        }
        if self.focused {
            self.handle_keys(ui);
        }

        let bg = if dark { Color32::from_rgb(0x1C, 0x1C, 0x1B) } else { Color32::WHITE };
        let fg = if dark { Color32::from_rgb(0xE6, 0xE4, 0xDD) } else { Color32::from_rgb(0x2A, 0x27, 0x1E) };
        let painter = ui.painter_at(rect);
        painter.rect_filled(rect, 10.0, bg);
        let edge = if self.focused {
            Color32::from_rgba_unmultiplied(0xC9, 0x64, 0x42, 140)
        } else if dark {
            Color32::from_rgb(0x3E, 0x3D, 0x39)
        } else {
            Color32::from_rgb(0xE5, 0xE2, 0xD8)
        };
        painter.rect_stroke(rect, 10.0, Stroke::new(1.0, edge), egui::StrokeKind::Inside);

        let Ok(mut p) = self.parser.lock() else { return };
        p.screen_mut().set_scrollback(self.scroll);
        let screen = p.screen();
        let origin = rect.min + Vec2::new(4.0, 4.0);
        for r in 0..rows {
            for c in 0..cols {
                let Some(cell) = screen.cell(r, c) else { continue };
                if cell.is_wide_continuation() {
                    continue;
                }
                let (mut f, mut b) = (color(cell.fgcolor(), fg, true), color(cell.bgcolor(), bg, false));
                if cell.inverse() {
                    std::mem::swap(&mut f, &mut b);
                }
                let pos = origin + Vec2::new(c as f32 * cw, r as f32 * ch);
                let w = if cell.is_wide() { cw * 2.0 } else { cw };
                if b != bg {
                    painter.rect_filled(Rect::from_min_size(pos, Vec2::new(w, ch)), 0.0, b);
                }
                let text = cell.contents();
                if !text.is_empty() && text != " " {
                    let fid = if cell.bold() { FontId::monospace(13.0) } else { font.clone() };
                    painter.text(pos, egui::Align2::LEFT_TOP, text, fid, if cell.bold() { f.gamma_multiply(1.15) } else { f });
                }
            }
        }
        // cursor (only on the live screen)
        if self.scroll == 0 && !screen.hide_cursor() {
            let (cr, cc) = screen.cursor_position();
            let pos = origin + Vec2::new(cc as f32 * cw, cr as f32 * ch);
            let cur = Rect::from_min_size(pos, Vec2::new(cw, ch));
            if self.focused {
                painter.rect_filled(cur, 1.0, fg.gamma_multiply(0.55));
            } else {
                painter.rect_stroke(cur, 1.0, Stroke::new(1.0, fg.gamma_multiply(0.6)), egui::StrokeKind::Inside);
            }
        }
        if self.scroll > 0 {
            painter.text(rect.right_top() + Vec2::new(-8.0, 6.0), egui::Align2::RIGHT_TOP,
                format!("↑ {} lines back", self.scroll), FontId::proportional(11.0), fg.gamma_multiply(0.6));
        }
        drop(p);
        if self.exited() {
            painter.text(rect.center_bottom() - Vec2::new(0.0, 14.0), egui::Align2::CENTER_BOTTOM,
                "The shell has exited.", FontId::proportional(12.0), fg.gamma_multiply(0.7));
        }
    }

    fn handle_keys(&mut self, ui: &mut egui::Ui) {
        let (app_cursor, bracketed) =
            self.parser.lock().map(|p| (p.screen().application_cursor(), p.screen().bracketed_paste())).unwrap_or((false, false));
        let events = ui.input(|i| i.events.clone());
        let mut out: Vec<u8> = vec![];
        for ev in events {
            match ev {
                egui::Event::Text(t) => out.extend_from_slice(t.as_bytes()),
                egui::Event::Paste(t) => {
                    if bracketed {
                        out.extend_from_slice(b"\x1b[200~");
                    }
                    out.extend_from_slice(t.as_bytes());
                    if bracketed {
                        out.extend_from_slice(b"\x1b[201~");
                    }
                }
                egui::Event::Key { key, pressed: true, modifiers, .. } => {
                    if modifiers.ctrl && !modifiers.mac_cmd && !modifiers.alt {
                        // Ctrl+letter → control character (Ctrl+C = interrupt, Ctrl+D = EOF, …)
                        if let Some(ch) = key.symbol_or_name().chars().next().filter(|c| c.is_ascii_alphabetic()) {
                            out.push((ch.to_ascii_uppercase() as u8) & 0x1f);
                            continue;
                        }
                    }
                    let arrow = |c: char| -> Vec<u8> {
                        if app_cursor { format!("\x1bO{c}").into_bytes() } else { format!("\x1b[{c}").into_bytes() }
                    };
                    let seq: Option<Vec<u8>> = match key {
                        Key::Enter => Some(b"\r".to_vec()),
                        Key::Backspace => Some(vec![0x7f]),
                        Key::Tab => Some(if modifiers.shift { b"\x1b[Z".to_vec() } else { b"\t".to_vec() }),
                        Key::Escape => Some(vec![0x1b]),
                        Key::ArrowUp => Some(arrow('A')),
                        Key::ArrowDown => Some(arrow('B')),
                        Key::ArrowRight => Some(arrow('C')),
                        Key::ArrowLeft => Some(arrow('D')),
                        Key::Home => Some(b"\x1b[H".to_vec()),
                        Key::End => Some(b"\x1b[F".to_vec()),
                        Key::PageUp => Some(b"\x1b[5~".to_vec()),
                        Key::PageDown => Some(b"\x1b[6~".to_vec()),
                        Key::Delete => Some(b"\x1b[3~".to_vec()),
                        _ => None,
                    };
                    if let Some(s) = seq {
                        out.extend_from_slice(&s);
                    }
                }
                _ => {}
            }
        }
        if !out.is_empty() {
            self.write(&out);
        }
        // keep Tab/arrows/Escape for the terminal instead of moving egui's focus
        ui.input_mut(|i| {
            i.events.retain(|e| !matches!(e, egui::Event::Key { .. } | egui::Event::Text(_) | egui::Event::Paste(_)))
        });
    }
}

impl Drop for Terminal {
    fn drop(&mut self) {
        let _ = self.child.kill();
    }
}

/// Map a terminal colour to egui (16 ANSI colours, the 256-colour cube, or true colour).
fn color(c: vt100::Color, default: Color32, _fg: bool) -> Color32 {
    const ANSI: [(u8, u8, u8); 16] = [
        (0x1E, 0x1E, 0x1E), (0xCD, 0x3D, 0x3D), (0x3F, 0xA5, 0x4F), (0xC9, 0xA2, 0x27),
        (0x3B, 0x7B, 0xD4), (0xB0, 0x5B, 0xC4), (0x2F, 0xA5, 0xA9), (0xCC, 0xCC, 0xCC),
        (0x76, 0x76, 0x76), (0xF1, 0x4C, 0x4C), (0x5F, 0xD0, 0x6F), (0xF5, 0xD2, 0x4A),
        (0x5C, 0x9C, 0xF5), (0xD6, 0x70, 0xD6), (0x29, 0xB8, 0xDB), (0xF2, 0xF2, 0xF2),
    ];
    match c {
        vt100::Color::Default => default,
        vt100::Color::Rgb(r, g, b) => Color32::from_rgb(r, g, b),
        vt100::Color::Idx(i) if i < 16 => {
            let (r, g, b) = ANSI[i as usize];
            Color32::from_rgb(r, g, b)
        }
        vt100::Color::Idx(i) if i < 232 => {
            let i = i - 16;
            let lv = |v: u8| if v == 0 { 0 } else { 55 + v * 40 };
            Color32::from_rgb(lv(i / 36), lv((i / 6) % 6), lv(i % 6))
        }
        vt100::Color::Idx(i) => {
            let g = 8 + (i - 232) * 10;
            Color32::from_rgb(g, g, g)
        }
    }
}
