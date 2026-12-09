//! Look & feel: system fonts (serif for titles, clean sans for answers and the interface) and a warm,
//! low-contrast colour theme with rounded controls. Works on macOS, Windows and Linux —
//! each font has a list of places to look, and egui's built-in fonts stay as the fallback.

use eframe::egui::{
    self, Color32, CornerRadius, FontData, FontDefinitions, FontFamily, FontId, Stroke, TextStyle, Theme,
};
use std::sync::Arc;

pub const SERIF: &str = "serif";

fn first_font(paths: &[&str]) -> Option<Vec<u8>> {
    paths.iter().find_map(|p| std::fs::read(p).ok())
}

pub fn install_fonts(ctx: &egui::Context) {
    let mut defs = FontDefinitions::default();
    let sans = first_font(&[
        "/System/Library/Fonts/SFNS.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:\\Windows\\Fonts\\segoeui.ttf",
        "/usr/share/fonts/truetype/inter/Inter-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]);
    let serif = first_font(&[
        // Georgia before New York: New York is a variable font and egui draws it with thin display shapes
        "/System/Library/Fonts/Supplemental/Georgia.ttf",
        "/System/Library/Fonts/NewYork.ttf",
        "C:\\Windows\\Fonts\\georgia.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
        "/usr/share/fonts/noto/NotoSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
    ]);
    let mono = first_font(&[
        "/System/Library/Fonts/SFNSMono.ttf",
        "/System/Library/Fonts/Menlo.ttc",
        "C:\\Windows\\Fonts\\CascadiaMono.ttf",
        "C:\\Windows\\Fonts\\consola.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ]);
    let mut put = |name: &str, bytes: Option<Vec<u8>>, family: FontFamily| {
        if let Some(b) = bytes {
            defs.font_data.insert(name.into(), Arc::new(FontData::from_owned(b)));
            defs.families.entry(family).or_default().insert(0, name.into());
        }
    };
    put("sys-sans", sans, FontFamily::Proportional);
    put("sys-mono", mono, FontFamily::Monospace);
    // serif: the system serif first, then everything Proportional has (emoji, symbols)
    let mut serif_list: Vec<String> = vec![];
    if let Some(b) = serif {
        defs.font_data.insert("sys-serif".into(), Arc::new(FontData::from_owned(b)));
        serif_list.push("sys-serif".into());
    }
    serif_list.extend(defs.families.get(&FontFamily::Proportional).cloned().unwrap_or_default());
    defs.families.insert(FontFamily::Name(SERIF.into()), serif_list);
    ctx.set_fonts(defs);
}

pub fn serif(size: f32) -> FontId {
    FontId::new(size, FontFamily::Name(SERIF.into()))
}

/// Colours used by the drawing code.
pub struct Palette {
    pub bg: Color32,
    pub sidebar: Color32,
    pub card: Color32,
    pub user: Color32,
    pub hover: Color32,
    pub selected: Color32,
    pub text: Color32,
    pub muted: Color32,
    pub accent: Color32,
    pub danger: Color32,
    pub success: Color32,
    pub border: Color32,
}

pub fn palette(dark: bool) -> Palette {
    if dark {
        Palette {
            bg: Color32::from_rgb(0x26, 0x26, 0x24),
            sidebar: Color32::from_rgb(0x1F, 0x1E, 0x1D),
            card: Color32::from_rgb(0x30, 0x30, 0x2E),
            user: Color32::from_rgb(0x14, 0x14, 0x13),
            hover: Color32::from_rgb(0x2C, 0x2B, 0x29),
            selected: Color32::from_rgb(0x35, 0x34, 0x31),
            text: Color32::from_rgb(0xEC, 0xEA, 0xE3),
            muted: Color32::from_rgb(0x9D, 0x9A, 0x91),
            accent: Color32::from_rgb(0xD9, 0x77, 0x57),
            danger: Color32::from_rgb(0xE5, 0x8A, 0x74),
            success: Color32::from_rgb(0x7D, 0xBE, 0x8C),
            border: Color32::from_rgb(0x3E, 0x3D, 0x39),
        }
    } else {
        Palette {
            bg: Color32::from_rgb(0xFA, 0xF9, 0xF5),
            sidebar: Color32::from_rgb(0xF5, 0xF4, 0xEE),
            card: Color32::WHITE,
            user: Color32::from_rgb(0xF0, 0xEE, 0xE6),
            hover: Color32::from_rgb(0xEC, 0xEA, 0xE1),
            selected: Color32::from_rgb(0xE6, 0xE3, 0xD8),
            text: Color32::from_rgb(0x1F, 0x1E, 0x1D),
            muted: Color32::from_rgb(0x73, 0x72, 0x6C),
            accent: Color32::from_rgb(0xC9, 0x64, 0x42),
            danger: Color32::from_rgb(0xB3, 0x45, 0x2F),
            success: Color32::from_rgb(0x3F, 0x7D, 0x4E),
            border: Color32::from_rgb(0xE5, 0xE2, 0xD8),
        }
    }
}

pub fn install_style(ctx: &egui::Context) {
    for theme in [Theme::Light, Theme::Dark] {
        let p = palette(theme == Theme::Dark);
        ctx.style_mut_of(theme, |s| {
            use FontFamily::{Monospace, Proportional};
            s.text_styles = [
                (TextStyle::Small, FontId::new(12.0, Proportional)),
                (TextStyle::Body, FontId::new(14.5, Proportional)),
                (TextStyle::Button, FontId::new(14.0, Proportional)),
                (TextStyle::Heading, FontId::new(20.0, Proportional)),
                (TextStyle::Monospace, FontId::new(13.0, Monospace)),
            ]
            .into();
            s.spacing.item_spacing = egui::vec2(8.0, 6.0);
            s.spacing.button_padding = egui::vec2(10.0, 5.0);
            s.spacing.interact_size.y = 26.0;

            let v = &mut s.visuals;
            v.panel_fill = p.bg;
            v.window_fill = p.card;
            v.window_stroke = Stroke::new(1.0, p.border);
            v.window_corner_radius = CornerRadius::same(14);
            v.menu_corner_radius = CornerRadius::same(10);
            v.extreme_bg_color = p.card;
            v.faint_bg_color = p.sidebar;
            v.code.bg_color = p.user;
            v.hyperlink_color = p.accent;
            v.selection.bg_fill = p.accent.gamma_multiply(0.30);
            v.selection.stroke = Stroke::new(1.0, p.accent);
            v.text_cursor.stroke = Stroke::new(2.0, p.accent);
            v.override_text_color = None;
            v.indent_has_left_vline = false;
            v.collapsing_header_frame = false;

            let r = CornerRadius::same(8);
            let w = &mut v.widgets;
            w.noninteractive.bg_stroke = Stroke::new(1.0, p.border);
            w.noninteractive.fg_stroke = Stroke::new(1.0, p.text);
            w.noninteractive.corner_radius = r;
            w.inactive.bg_fill = p.card;
            w.inactive.weak_bg_fill = p.card;
            w.inactive.bg_stroke = Stroke::new(1.0, p.border);
            w.inactive.fg_stroke = Stroke::new(1.0, p.text);
            w.inactive.corner_radius = r;
            w.hovered.bg_fill = p.hover;
            w.hovered.weak_bg_fill = p.hover;
            w.hovered.bg_stroke = Stroke::new(1.0, p.border);
            w.hovered.fg_stroke = Stroke::new(1.5, p.text);
            w.hovered.corner_radius = r;
            w.hovered.expansion = 0.0;
            w.active.bg_fill = p.selected;
            w.active.weak_bg_fill = p.selected;
            w.active.bg_stroke = Stroke::new(1.0, p.border);
            w.active.fg_stroke = Stroke::new(1.5, p.text);
            w.active.corner_radius = r;
            w.active.expansion = 0.0;
            w.open.bg_fill = p.selected;
            w.open.weak_bg_fill = p.selected;
            w.open.corner_radius = r;
        });
    }
}
