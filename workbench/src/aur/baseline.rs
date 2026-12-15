//! Save the exact escaped text shown in a single review. A snapshot grants no trust.
use super::{
    display_path, fetch_pkgbuild_with_curl, heading, render_review, retrieve, storage, AurContext,
    MAX_LINES, MAX_PKGBUILD_BYTES,
};
use std::collections::HashMap;
use std::fmt::Write as _;
use std::io::{self, BufRead, Write};
use std::path::{Path, PathBuf};

// A byte may expand to four printable characters. Leave room for the fixed header.
const MAX_BASELINE: usize = 4 * MAX_PKGBUILD_BYTES + 128;
const MAX_CELLS: usize = 1_000_000;

fn location(ctx: &AurContext, pkg: &str) -> Result<PathBuf, String> {
    super::validate_package_name(pkg)?;
    let parent = ctx
        .state_file
        .parent()
        .filter(|p| p.is_absolute())
        .ok_or("A baseline needs an absolute user configuration directory.")?;
    Ok(parent.join("aur-baselines").join(format!("{pkg}.txt")))
}

fn header(pkg: &str, len: usize) -> String {
    format!("Nautical AUR baseline v1 {pkg} {len}")
}

fn load(path: &Path, pkg: &str) -> Result<String, String> {
    let data = storage::read(path, true, MAX_BASELINE)?.ok_or_else(||
        format!("No baseline for {pkg}. Review it first with `nautical-workbench aur review --save --opt-in {pkg}`."))?;
    let invalid = "Invalid or incomplete local baseline. Inspect it before comparing.";
    let stored = std::str::from_utf8(&data).map_err(|_| invalid)?;
    let (marker, text) = stored.split_once('\n').ok_or(invalid)?;
    if marker != header(pkg, text.len())
        || text.is_empty()
        || text.len() > 4 * MAX_PKGBUILD_BYTES
        || text.split_inclusive('\n').count() > MAX_LINES
        || !text.bytes().all(|b| matches!(b, b'\n' | b' '..=b'~'))
    {
        return Err(invalid.into());
    }
    Ok(text.to_owned())
}

pub fn save_review(ctx: &AurContext, pkg: &str, once: bool) -> Result<String, String> {
    save_with(
        ctx,
        pkg,
        once,
        fetch_pkgbuild_with_curl,
        io::stdin().lock(),
        io::stdout().lock(),
    )
}

fn save_with(
    ctx: &AurContext,
    pkg: &str,
    once: bool,
    fetch: impl FnOnce(&str) -> Result<Vec<u8>, String>,
    input: impl BufRead,
    mut output: impl Write,
) -> Result<String, String> {
    let url = ctx.request_url(pkg, once)?;
    let path = location(ctx, pkg)?;
    if storage::read(&path, true, MAX_BASELINE)?.is_some() {
        return Err(format!(
            "A baseline already exists at {}. Use `aur diff` or move it aside yourself. Nothing was fetched.",
            display_path(&path)
        ));
    }
    let recipe = retrieve(&url, fetch)?;
    let confirmation = format!("SAVE {pkg}");
    write!(output,
        "{}\nSave a private comparison copy at {}? This does not approve the recipe.\nType {confirmation} or press Enter to cancel > ",
        render_review(pkg, &url, &recipe), display_path(&path)
    ).and_then(|_| output.flush()).map_err(|_| "Could not display the review. Nothing saved.")?;
    let mut response = Vec::new();
    input
        .take(96)
        .read_until(b'\n', &mut response)
        .map_err(|_| "Could not read confirmation.")?;
    if response != format!("{confirmation}\n").as_bytes() {
        return Err("Cancelled. No baseline saved.".into());
    }
    let data = format!("{}\n{}", header(pkg, recipe.text.len()), recipe.text);
    storage::publish(&path, true, data.as_bytes())?;
    Ok(format!("Saved a private baseline for {pkg}. Compare later with `nautical-workbench aur diff --opt-in {pkg}`.\n"))
}

pub fn diff_pkg(ctx: &AurContext, pkg: &str, once: bool) -> Result<String, String> {
    compare_with(ctx, pkg, once, fetch_pkgbuild_with_curl)
}

fn compare_with(
    ctx: &AurContext,
    pkg: &str,
    once: bool,
    fetch: impl FnOnce(&str) -> Result<Vec<u8>, String>,
) -> Result<String, String> {
    let url = ctx.request_url(pkg, once)?;
    let path = location(ctx, pkg)?;
    let old = load(&path, pkg)?;
    let new = retrieve(&url, fetch)?;
    if load(&path, pkg)? != old {
        return Err("The baseline changed during the request. Inspect it before retrying.".into());
    }
    let mut out = heading(pkg, &url, &new);
    writeln!(out, "Local baseline  {}", display_path(&path)).unwrap();
    if old == new.text {
        out.push_str("\nNo changes to the reviewed PKGBUILD text.\n");
    } else {
        out.push_str("\n- saved lines / + fetched lines. Numbers refer to each version.\n");
        compare_lines(&old, &new.text, &mut out);
    }
    out.push_str(
        "\nBaseline unchanged. This comparison cannot verify sources, related files or safety.\n",
    );
    Ok(out)
}

fn show_line(out: &mut String, sign: char, index: usize, line: &str) {
    writeln!(
        out,
        "{sign} {:>5} | {}",
        index + 1,
        line.trim_end_matches('\n')
    )
    .unwrap();
    if !line.ends_with('\n') {
        writeln!(out, "{sign}       | [No final newline]").unwrap();
    }
}

fn compare_lines(old: &str, new: &str, out: &mut String) {
    let old: Vec<_> = old.split_inclusive('\n').collect();
    let new: Vec<_> = new.split_inclusive('\n').collect();
    let start = old.iter().zip(&new).take_while(|(x, y)| x == y).count();
    let end = old[start..]
        .iter()
        .rev()
        .zip(new[start..].iter().rev())
        .take_while(|(x, y)| x == y)
        .count();
    let a = &old[start..old.len() - end];
    let b = &new[start..new.len() - end];
    let width = b.len() + 1;
    // Both dimensions are already bounded by MAX_LINES. Above 4 MB of table
    // storage, show one complete replacement block instead of dropping edits.
    let cells = (a.len() + 1) * width;
    if cells > MAX_CELLS || a.is_empty() || b.is_empty() {
        if cells > MAX_CELLS {
            out.push_str("Large change. Showing the entire changed region as one block.\n");
        }
        for (sign, rows) in [('-', a), ('+', b)] {
            for (i, row) in rows.iter().enumerate() {
                show_line(out, sign, start + i, row);
            }
        }
        return;
    }

    // Intern exact lines. Repeated long strings cannot multiply the work per cell.
    let mut ids = HashMap::new();
    let mut encode = |line| {
        let id = ids.len();
        *ids.entry(line).or_insert(id)
    };
    let x: Vec<_> = a.iter().copied().map(&mut encode).collect();
    let y: Vec<_> = b.iter().copied().map(encode).collect();
    let mut lengths = vec![0u32; cells];
    for i in (0..x.len()).rev() {
        for j in (0..y.len()).rev() {
            let k = i * width + j;
            lengths[k] = if x[i] == y[j] {
                lengths[k + width + 1] + 1
            } else {
                lengths[k + width].max(lengths[k + 1])
            };
        }
    }
    let (mut i, mut j) = (0, 0);
    while i < x.len() || j < y.len() {
        let k = i * width + j;
        if i < x.len() && j < y.len() && x[i] == y[j] {
            i += 1;
            j += 1;
        } else if j == y.len() || (i < x.len() && lengths[k + width] >= lengths[k + 1]) {
            show_line(out, '-', start + i, a[i]);
            i += 1;
        } else {
            show_line(out, '+', start + j, b[j]);
            j += 1;
        }
    }
}

#[cfg(test)]
mod tests;
