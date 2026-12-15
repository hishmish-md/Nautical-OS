//! An original lighthouse and beacon. This illustration is decorative.
//! Resource bars are created separately from measured counters.
use gtk::{
    Align, DrawingArea, Overlay,
    cairo::{Context, LinearGradient, RadialGradient},
    prelude::*,
};
use std::f64::consts::{PI, TAU};

fn color(c: &Context, rgb: u32, alpha: f64) {
    let [_, r, g, b] = rgb.to_be_bytes();
    c.set_source_rgba(r as f64 / 255., g as f64 / 255., b as f64 / 255., alpha);
}
fn stop(g: &gtk::cairo::Gradient, t: f64, rgb: u32, alpha: f64) {
    let [_, r, green, b] = rgb.to_be_bytes();
    g.add_color_stop_rgba(
        t,
        r as f64 / 255.,
        green as f64 / 255.,
        b as f64 / 255.,
        alpha,
    );
}
fn fill(c: &Context) {
    let _ = c.fill();
}
fn line(c: &Context, x: f64, y: f64, width: f64) {
    c.move_to(x, y);
    c.rel_line_to(width, 0.);
    let _ = c.stroke();
}
fn polygon(c: &Context, points: &[(f64, f64)]) {
    for (i, &(x, y)) in points.iter().enumerate() {
        if i == 0 {
            c.move_to(x, y);
        } else {
            c.line_to(x, y);
        }
    }
    c.close_path();
    fill(c);
}
fn rounded(c: &Context, w: f64, h: f64, r: f64) {
    c.arc(w - r, r, r, -PI / 2., 0.);
    c.arc(w - r, h - r, r, 0., PI / 2.);
    c.arc(r, h - r, r, PI / 2., PI);
    c.arc(r, r, r, PI, 3. * PI / 2.);
    c.close_path();
}
fn scene(c: &Context, w: f64, h: f64, dark: bool) {
    rounded(c, w, h, 17.);
    c.clip();
    let sky = LinearGradient::new(0., 0., 0., h);
    let colors = if dark {
        [0x0f2040, 0x374678, 0x8078a5, 0x193155]
    } else {
        [0x255289, 0x608abe, 0xf5c9be, 0x3f679c]
    };
    for (t, rgb) in [0., 0.41, 0.71, 1.].into_iter().zip(colors) {
        stop(&sky, t, rgb, 1.);
    }
    let _ = c.set_source(sky);
    let _ = c.paint();
    let x = w * 0.819;
    let sea = h * 0.72;
    let s = (h / 132.).min(w / 570.);
    let mut seed = 35u32;
    let mut rand = || {
        seed = seed.wrapping_mul(1664525).wrapping_add(1013904223);
        seed as f64 / u32::MAX as f64
    };
    for _ in 0..130 {
        color(c, 0xffffff, 0.25 + rand() * 0.5);
        c.arc(
            rand() * w,
            rand() * sea * 0.77,
            0.2 + rand() * 0.65,
            0.,
            TAU,
        );
        fill(c);
    }
    for (x, y) in [(0.62, 0.24), (0.936, 0.164), (0.736, 0.109)] {
        let (x, y) = (x * w, y * h);
        color(c, 0xffffff, 0.94);
        polygon(
            c,
            &[
                (x - 3., y),
                (x - 0.7, y - 0.7),
                (x, y - 4.),
                (x + 0.7, y - 0.7),
                (x + 3., y),
                (x + 0.7, y + 0.7),
                (x, y + 4.),
                (x - 0.7, y + 0.7),
            ],
        );
    }
    let water = LinearGradient::new(0., sea, 0., h);
    stop(&water, 0., if dark { 0x666d9c } else { 0xa5bcd5 }, 1.);
    stop(&water, 1., if dark { 0x101f38 } else { 0x285488 }, 1.);
    let _ = c.set_source(water);
    c.rectangle(0., sea, w, h - sea);
    fill(c);
    c.set_line_width(0.75);
    for _ in 0..270 {
        color(
            c,
            if rand() > 0.44 { 0xffeadb } else { 0x213754 },
            0.1 + rand() * 0.19,
        );
        line(c, w * rand(), sea + (h - sea) * rand(), rand() * 23. + 2.);
    }
    // Distant coastal ridgeline.
    for (plane, shade) in [(0., 0x6880a5), (1., 0x395f89)] {
        color(c, shade, 0.80);
        c.move_to(0., sea + 1.);
        for i in 0..=146 {
            let t = i as f64 / 146.;
            let amplitude = (1. - ((t - 0.59).abs() * 6.).min(1.)) * 0.21;
            let y = sea
                * (1.
                    - amplitude
                        * (0.7 + (t * 48. + plane * 1.73).sin() * 0.25 + rand() * 0.1)
                        * (1. - plane * 0.4));
            c.line_to(w * t, y);
        }
        c.line_to(w, sea + 1.);
        c.close_path();
        fill(c);
    }
    let _ = c.save();
    c.translate(x, sea);
    c.scale(s, s);
    let ink = if dark { 0x0b1e38 } else { 0x173965 };
    color(c, ink, 0.96);
    polygon(
        c,
        &[
            (-93., 33.),
            (-74., 28.),
            (-62., 21.),
            (-46., 18.),
            (-27., 10.),
            (-12., 8.),
            (13., 6.),
            (32., 10.),
            (54., 22.),
            (82., 26.),
            (94., 34.),
            (112., 85.),
            (-108., 85.),
        ],
    );
    color(c, 0x8fb1dc, 0.37);
    polygon(c, &[(-63., 21.), (-24., 10.), (-37., 18.), (-52., 18.)]);
    polygon(c, &[(-21., 11.), (0., 8.), (-11., 19.), (-37., 24.)]);
    color(c, 0xf3f6ff, 1.);
    polygon(c, &[(-10., 9.), (-5., -44.), (6., -44.), (11., 8.)]);
    color(c, 0x809bc1, 0.9);
    polygon(c, &[(2., -44.), (6., -44.), (11., 8.), (4., 8.)]);
    color(c, ink, 1.);
    polygon(c, &[(-11., -47.), (11., -47.), (7., -41.), (-7., -41.)]);
    c.rectangle(-1., 0., 4., 9.);
    fill(c);
    for y in [-34., -19.] {
        c.rectangle(-3., y, 2.5, 5.);
        fill(c);
    }
    c.rectangle(-6., -59., 12., 12.);
    fill(c);
    color(c, 0xfff3d3, 1.);
    c.rectangle(-4.5, -58., 9., 9.);
    fill(c);
    color(c, ink, 1.);
    polygon(c, &[(-9., -59.), (0., -67.), (9., -59.)]);
    c.rectangle(-0.7, -71., 1.4, 6.);
    fill(c);
    let beam = LinearGradient::new(0., 0., -207., 0.);
    stop(&beam, 0., 0xfff8d9, 0.87);
    stop(&beam, 1., 0xffefd9, 0.);
    let _ = c.set_source(beam);
    polygon(c, &[(-5., -57.), (-213., -93.), (-213., -20.), (-5., -50.)]);
    let flare = RadialGradient::new(0., -53., 0., 0., -53., 27.);
    stop(&flare, 0., 0xfffcd9, 1.);
    stop(&flare, 1., 0xffdbac, 0.);
    let _ = c.set_source(flare);
    let _ = c.paint();
    let _ = c.restore();
    let shade = LinearGradient::new(0., 0., w, 0.);
    let left = if dark { 0x132a4b } else { 0x173c6d };
    stop(&shade, 0., left, 1.);
    stop(&shade, 0.33, left, 0.95);
    stop(&shade, 0.74, left, 0.);
    let _ = c.set_source(shade);
    let _ = c.paint();
}

pub fn banner(subtitle: &str, dark: bool) -> Overlay {
    let overlay = Overlay::new();
    let drawing = DrawingArea::builder()
        .hexpand(true)
        .content_height(130)
        .build();
    drawing.set_draw_func(move |_, c, w, h| scene(c, w as f64, h as f64, dark));
    overlay.set_child(Some(&drawing));
    let words = gtk::Box::new(gtk::Orientation::Vertical, 7);
    words.set_margin_start(25);
    words.set_halign(Align::Start);
    words.set_valign(Align::Center);
    for (text, style) in [("Host overview", "hero-title"), (subtitle, "hero-subtitle")] {
        let l = gtk::Label::new(Some(text));
        l.add_css_class(style);
        l.set_halign(Align::Start);
        words.append(&l);
    }
    overlay.add_overlay(&words);
    overlay
}
