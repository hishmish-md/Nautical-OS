//! Original vector artwork, scaled at the monitor's native resolution.
use gtk::{
    Align, DrawingArea, Overlay,
    cairo::{Context, LinearGradient, RadialGradient},
    prelude::*,
};
use std::f64::consts::{PI, TAU};

fn source(c: &Context, rgb: u32, a: f64) {
    let [_, r, g, b] = rgb.to_be_bytes();
    c.set_source_rgba(r as f64 / 255., g as f64 / 255., b as f64 / 255., a);
}
fn stop(gradient: &gtk::cairo::Gradient, pos: f64, rgb: u32, a: f64) {
    let [_, r, g, b] = rgb.to_be_bytes();
    gradient.add_color_stop_rgba(pos, r as f64 / 255., g as f64 / 255., b as f64 / 255., a);
}
fn dot(c: &Context, x: f64, y: f64, r: f64) {
    c.arc(x, y, r, 0., TAU);
    let _ = c.fill();
}
fn line(c: &Context, x: f64, y: f64, w: f64, weight: f64) {
    c.set_line_width(weight);
    c.move_to(x, y);
    c.rel_line_to(w, 0.);
    let _ = c.stroke();
}
fn rounded(c: &Context, w: f64, h: f64, r: f64) {
    c.new_sub_path();
    c.arc(w - r, r, r, -PI / 2., 0.);
    c.arc(w - r, h - r, r, 0., PI / 2.);
    c.arc(r, h - r, r, PI / 2., PI);
    c.arc(r, r, r, PI, 3. * PI / 2.);
    c.close_path();
}

pub fn emblem(size: i32) -> DrawingArea {
    let art = DrawingArea::builder()
        .content_height(size)
        .content_width(size)
        .halign(Align::Center)
        .valign(Align::Center)
        .build();
    art.set_draw_func(|area, c, w, h| {
        let side = (w.min(h) as f64).max(1.);
        c.scale(side / 40., side / 40.);
        let dark = area.color().red() > 0.5;
        let (light_hi, light_lo, deep_hi, deep_lo) = if dark {
            (0xb5daff, 0x8ec5ff, 0x3b82f6, 0x1d63b8)
        } else {
            (0x3b82f6, 0x60a5fa, 0x1d63b8, 0x164e93)
        };
        let light = LinearGradient::new(4., 4., 36., 36.);
        stop(&light, 0., light_hi, 1.);
        stop(&light, 1., light_lo, 1.);
        let deep = LinearGradient::new(36., 4., 4., 36.);
        stop(&deep, 0., deep_hi, 1.);
        stop(&deep, 1., deep_lo, 1.);
        let (cx, cy, tip, waist) = (20., 20., 18.2, 4.3);
        let facets = [
            // North (right light, left deep)
            ((cx, cy - tip), (cx + waist, cy - waist), true),
            ((cx, cy - tip), (cx - waist, cy - waist), false),
            // East (top light, bottom deep)
            ((cx + tip, cy), (cx + waist, cy - waist), true),
            ((cx + tip, cy), (cx + waist, cy + waist), false),
            // South (left light, right deep)
            ((cx, cy + tip), (cx - waist, cy + waist), true),
            ((cx, cy + tip), (cx + waist, cy + waist), false),
            // West (bottom light, top deep)
            ((cx - tip, cy), (cx - waist, cy + waist), true),
            ((cx - tip, cy), (cx - waist, cy - waist), false),
        ];
        for ((x1, y1), (x2, y2), is_light) in facets {
            let _ = c.set_source(if is_light { &light } else { &deep });
            c.move_to(cx, cy);
            c.line_to(x1, y1);
            c.line_to(x2, y2);
            c.close_path();
            let _ = c.fill();
        }
    });
    art
}

fn scene(c: &Context, w: f64, h: f64, night: bool) {
    rounded(c, w, h, 18.);
    c.clip();
    let a = w * 0.752;
    let b = h * 0.636;
    let s = (w * 0.086).min(h * 0.237);
    let sky = LinearGradient::new(0., 0., 0., b + 2.);
    let colors = if night {
        [0x080d16, 0x0f1726, 0x1a3154, 0x3b82f6]
    } else {
        [0x1d63b8, 0x3b82f6, 0x8ec5ff, 0xe8eff7]
    };
    for (y, color) in [0., 0.54, 0.84, 1.].into_iter().zip(colors) {
        stop(&sky, y, color, 1.)
    }
    let _ = c.set_source(sky);
    let _ = c.paint();
    // Pinpoints and the brightest star above the horizon.
    let mut seed = 73u32;
    let mut rand = || {
        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
        seed as f64 / u32::MAX as f64
    };
    for _ in 0..(w * 0.185) as usize {
        let y = rand() * 0.78;
        source(c, 0xffffff, (1. - y) * (0.20 + rand() * 0.58));
        dot(c, rand() * w, y * b, 0.3 + rand() * 0.64);
    }
    for (x, y, r) in [
        (0.487, 0.192, 2.8),
        (0.625, 0.327, 1.6),
        (0.907, 0.234, 3.9),
        (0.824, 0.154, 1.7),
    ] {
        let x = w * x;
        let y = b * y;
        source(c, 0xffffff, 0.95);
        c.move_to(x - r, y);
        c.line_to(x - 0.55, y - 0.55);
        c.line_to(x, y - r * 1.35);
        c.line_to(x + 0.55, y - 0.55);
        c.line_to(x + r, y);
        c.line_to(x + 0.55, y + 0.55);
        c.line_to(x, y + r * 1.35);
        c.line_to(x - 0.55, y + 0.55);
        let _ = c.fill();
    }
    // Warm afterglow with a pale disk just above the sea.
    let sun_y = b - s * 0.66;
    let sun = RadialGradient::new(a, sun_y, 0., a, sun_y, s * 3.6);
    let glow = if night { 0xb7b9ff } else { 0xffcc98 };
    stop(&sun, 0., 0xfffbf0, 0.92);
    stop(&sun, 0.3, glow, 0.56);
    stop(&sun, 0.65, glow, 0.19);
    stop(&sun, 1., glow, 0.);
    let _ = c.set_source(sun);
    let _ = c.paint();
    source(c, if night { 0xeeeefe } else { 0xfff8e9 }, 0.99);
    dot(c, a, sun_y, s * 0.62);
    // Broad wisps, thin breaks of light, and a coast in three receding planes.
    for _ in 0..25 {
        let y = b * (0.73 + 0.26 * rand());
        source(c, 0xffebdf, rand() * 0.23);
        line(
            c,
            (0.34 + rand() * 0.68) * w,
            y,
            (rand() * 0.14 + 0.012) * w,
            rand() * 1.2 + 0.3,
        );
    }
    for (plane, base, color) in [
        (1., 0.92, 0x5879a8),
        (0.74, 0.98, 0x315783),
        (0.53, 1.015, 0x1c426b),
    ] {
        source(c, color, if night { 0.65 } else { 0.76 });
        c.move_to(0., b + 5.);
        let mut noise = 0.;
        for i in 0..=165 {
            let t = i as f64 / 165.;
            noise = 0.78 * noise + (rand() - 0.51) * 0.026;
            let ridge = ((t - 0.755).abs() - 0.085).max(0.)
                * (1.01 + 0.54 * (t * 27. + plane * 11.).sin() + 0.2 * (t * 62.).cos());
            let y =
                b * (base - plane * ridge + noise + 0.14 * (1. - (t - 0.75).abs() * 9.).max(0.));
            c.line_to(w * t, y);
        }
        c.line_to(w, b + 5.);
        c.close_path();
        let _ = c.fill();
    }
    let sea = LinearGradient::new(0., b, 0., h);
    stop(&sea, 0., if night { 0x586b9f } else { 0x88abd5 }, 1.);
    stop(&sea, 0.42, if night { 0x283e74 } else { 0x4c7cb3 }, 1.);
    stop(&sea, 1., if night { 0x17294a } else { 0x214b7c }, 1.);
    let _ = c.set_source(sea);
    c.rectangle(0., b, w, h - b);
    let _ = c.fill();
    let reflected = RadialGradient::new(a, b, 0., a, b, 2.7 * s);
    stop(&reflected, 0., 0xffe6ce, 0.76);
    stop(&reflected, 1., 0xffc7ae, 0.);
    let _ = c.set_source(reflected);
    c.rectangle(0., b, w, h - b);
    let _ = c.fill();
    source(c, 0xffecd8, 0.93);
    line(c, a - s, b, 2. * s, 1.);
    for _ in 0..(w * 0.87) as usize {
        let t = rand().powf(1.42);
        let x = w * rand();
        source(
            c,
            if rand() > 0.51 { 0x1c426b } else { 0xffffff },
            0.055 + rand() * 0.13,
        );
        line(
            c,
            x,
            b + (h - b) * t,
            (3. + rand() * 25.) * (0.52 + t),
            0.53 + rand() * 0.8,
        );
    }
    for _ in 0..88 {
        let t = rand().powf(1.52);
        let width = s * (0.08 + rand() * 0.65) * (1. - t * 0.78);
        source(c, 0xfff6e8, (0.34 + rand() * 0.63) * (1. - t * 0.84));
        let x = a + (rand() - 0.5) * (0.83 + t * 1.3) * s;
        line(
            c,
            x - width * 0.5,
            b + (h - b) * t,
            width,
            0.4 + rand() * 1.15,
        );
    }
    // A small boat, a mast and two sails.
    let x = w * 0.89;
    let y = b + (h - b) * 0.55;
    let _ = c.save();
    c.translate(x, y);
    c.scale(s / 45., s / 45.);
    source(c, 0x112c55, 0.96);
    c.move_to(-13., -3.);
    c.line_to(14., -3.);
    c.line_to(9., 1.);
    c.line_to(-9., 1.);
    c.close_path();
    let _ = c.fill();
    c.set_line_width(1.);
    c.move_to(-2., -31.);
    c.line_to(-2., -3.);
    let _ = c.stroke();
    source(c, 0xfff5e9, 0.93);
    c.move_to(-0.5, -30.);
    c.line_to(11., -5.);
    c.line_to(-0.5, -6.);
    c.close_path();
    let _ = c.fill();
    source(c, 0xd3e4f7, 0.86);
    c.move_to(-4., -22.);
    c.line_to(-4., -5.);
    c.line_to(-12., -5.);
    c.close_path();
    let _ = c.fill();
    source(c, 0xa8c7e8, 0.8);
    line(c, -22., 2., 34., 1.);
    line(c, -9., 5., 15., 0.8);
    let _ = c.restore();
    let shade = LinearGradient::new(0., 0., w, 0.);
    let left = if night { 0x0e2241 } else { 0x193f70 };
    stop(&shade, 0., left, 0.97);
    stop(&shade, 0.31, left, 0.87);
    stop(&shade, 0.65, left, 0.);
    stop(&shade, 1., left, 0.);
    let _ = c.set_source(shade);
    let _ = c.paint();
}

pub fn banner(title: &str, sub: &str, night: bool, small: bool) -> Overlay {
    let overlay = Overlay::new();
    let canvas = DrawingArea::builder()
        .content_height(if small { 124 } else { 190 })
        .hexpand(true)
        .build();
    canvas.set_draw_func(move |_, c, w, h| scene(c, w as f64, h as f64, night));
    overlay.set_child(Some(&canvas));
    let text = gtk::Box::new(gtk::Orientation::Vertical, 6);
    text.set_margin_start(if small { 20 } else { 30 });
    text.set_valign(Align::Center);
    text.set_halign(Align::Start);
    let heading = gtk::Label::new(Some(title));
    heading.set_halign(Align::Start);
    heading.set_ellipsize(gtk::pango::EllipsizeMode::End);
    heading.add_css_class(if small {
        "banner-small"
    } else {
        "banner-title"
    });
    text.append(&heading);
    let detail = gtk::Label::new(Some(sub));
    detail.add_css_class("banner-subtitle");
    detail.set_halign(Align::Start);
    text.append(&detail);
    overlay.add_overlay(&text);
    overlay
}
