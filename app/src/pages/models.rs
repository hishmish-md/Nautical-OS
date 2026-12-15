use crate::{Ui, bridge::Job, state, widgets::*};
use gtk::prelude::*;
use std::rc::Rc;

fn valid_alias(name: &str) -> bool {
    state::is_project(name)
        && !name.starts_with('-')
        && !matches!(name, "light" | "full" | "custom" | "none")
}
pub(super) fn build(ui: &Rc<Ui>) -> gtk::ScrolledWindow {
    let (scroll, body) = page(
        "Models",
        "Run one local model at a time. The desktop and diagnostics work without a model.",
    );
    let service = card();
    let top = row(8);
    top.append(&title(
        "Local server",
        "Choose an installed model to start inference.",
    ));
    let refresh = icon_button("view-refresh-symbolic", "Check server status");
    top.append(&refresh);
    service.append(&top);
    let status = info("");
    status.add_css_class("mono");
    let controls = column(10);
    let actions = row(8);
    let mounted = gtk::DropDown::from_strings(&[
        "Light  ·  Lower VRAM",
        "Full  ·  Higher VRAM",
        "Custom  ·  Imported model",
    ]);
    mounted.set_hexpand(true);
    let run = action("media-playback-start-symbolic", "Start", "primary");
    let stop = action("media-playback-stop-symbolic", "Stop", "");
    actions.append(&mounted);
    actions.append(&run);
    actions.append(&stop);
    controls.append(&actions);
    let alias = entry("Custom model name  ·  Leave blank for the default");
    alias.set_visible(false);
    alias.set_max_length(64);
    let slot = alias.clone();
    mounted.connect_selected_notify(move |d| slot.set_visible(d.selected() == 2));
    controls.append(&alias);
    let advanced = gtk::Expander::new(Some("Launch options"));
    let form = column(8);
    form.set_margin_top(10);
    let provider = gtk::DropDown::from_strings(&[
        "Configured provider",
        "vLLM · GPU",
        "vLLM · CPU",
        "llama-server · GGUF",
    ]);
    let resources = row(8);
    let context = entry("Context length");
    context.set_input_purpose(gtk::InputPurpose::Digits);
    let budget = entry("GPU memory fraction");
    budget.set_input_purpose(gtk::InputPurpose::Number);
    resources.append(&provider);
    resources.append(&context);
    resources.append(&budget);
    form.append(&resources);
    form.append(&label("Blank fields use the current defaults. A memory fraction of 0.75 leaves 25% for the desktop and other workloads.","muted"));
    advanced.set_child(Some(&form));
    controls.append(&advanced);
    let tools = row(8);
    let list = button("List installed models", "");
    let validate = button("Check launch", "");
    tools.append(&list);
    tools.append(&validate);
    controls.append(&tools);
    service.append(&controls);
    service.append(&status);
    for (control, dry_run) in [(&run, false), (&validate, true)] {
        let outer = service.downgrade();
        let output = status.clone();
        let mounted = mounted.clone();
        let alias = alias.clone();
        let provider = provider.clone();
        let context = context.clone();
        let budget = budget.clone();
        ui.click(control, move |u| {
            let (Some(c), Some(profile)) = (
                outer.upgrade(),
                ["light", "full", "custom"].get(mounted.selected() as usize),
            ) else {
                return;
            };
            let mut args = vec!["start", *profile];
            let alias = alias.text();
            let name = alias.trim();
            if *profile == "custom" && !name.is_empty() {
                if !valid_alias(name) {
                    u.toast("Use a unique model name without spaces or a leading dash.");
                    return;
                }
                args.extend(["--name", name]);
            }
            if let Some(&p) =
                ["", "vllm-gpu", "vllm-cpu", "llama-server"].get(provider.selected() as usize)
                && !p.is_empty()
            {
                args.extend(["--provider", p]);
            }
            let context = context.text();
            let length = context.trim();
            if !length.is_empty() {
                if !length
                    .parse::<u32>()
                    .is_ok_and(|n| (256..=131072).contains(&n))
                {
                    u.toast("Use a context length from 256 to 131072 tokens.");
                    return;
                }
                args.extend(["--context", length]);
            }
            let budget = budget.text();
            let fraction = budget.trim();
            if !fraction.is_empty() {
                if !fraction
                    .parse::<f32>()
                    .is_ok_and(|v| (0.10..=0.98).contains(&v))
                {
                    u.toast("Set the GPU memory fraction between 0.10 and 0.98.");
                    return;
                }
                args.extend(["--gpu-memory", fraction]);
            }
            let message = if dry_run {
                args.push("--dry-run");
                "Checking model files and launch options…"
            } else {
                "Starting the local model. The first launch can take several minutes…"
            };
            wait(&c, &output, message, Job::model(&args), |_| {});
        });
    }
    for (b, command, text) in [
        (&refresh, "status", "Checking server status…"),
        (&stop, "stop", "Stopping local inference…"),
        (&list, "list", "Looking for installed models…"),
    ] {
        let outer = service.downgrade();
        let output = status.clone();
        ui.click(b, move |_| {
            if let Some(c) = outer.upgrade() {
                wait(&c, &output, text, Job::model(&[command]), |_| {});
            }
        });
    }
    body.append(&service);
    let custom = card();
    custom.append(&title(
        "Import a model",
        "Register a trusted local model folder or GGUF file. Files stay in their current location.",
    ));
    let fields = column(8);
    let location = row(8);
    let path = entry("Model file or directory");
    let browse = icon_button("folder-open-symbolic", "Choose a folder");
    let file = icon_button("text-x-generic-symbolic", "Choose a GGUF file");
    let import = button("Import", "");
    location.append(&path);
    location.append(&browse);
    location.append(&file);
    let options = row(8);
    let name = entry("Custom model name  ·  Optional");
    name.set_max_length(64);
    let default = gtk::CheckButton::with_label("Set as default custom model");
    options.append(&name);
    options.append(&default);
    options.append(&import);
    fields.append(&location);
    fields.append(&options);
    custom.append(&fields);
    let output = info("");
    custom.append(&output);
    let field = path.clone();
    ui.click(&browse, move |u| chooser(&u.window, &field, true));
    let field = path.clone();
    ui.click(&file, move |u| chooser(&u.window, &field, false));
    let controls = fields.downgrade();
    ui.click(&import,move|u|{
        let full=path.text().trim().to_owned();
        if !std::path::Path::new(&full).is_absolute(){u.toast("Choose an absolute path to the model.");return;}
        let controls=controls.clone();let output=output.clone();
        let mut args=vec!["import",&full];
        let name=name.text();let name=name.trim();
        if !name.is_empty(){
            if !valid_alias(name){u.toast("Use a unique model name without spaces or a leading dash.");return;}
            args.extend(["--name",name]);
        }
        if default.is_active(){args.push("--set-default");}
        let job=Job::model(&args);
        confirm(&u.window,"Register this local model?","Import only models from sources you trust. This can take several minutes while the files are verified.","Import",move||{
            if let Some(c)=controls.upgrade(){wait(&c,&output,"Importing local model…",job,|_|{});}
        });
    });
    body.append(&custom);
    refresh.emit_clicked();
    scroll
}

#[cfg(test)]
mod tests {
    use super::valid_alias;
    #[test]
    fn valid_profile_name() {
        assert!(valid_alias("workshop-1.1"));
        for bad in ["--no-verify", "../test", "full", "name with spaces", ""] {
            assert!(!valid_alias(bad));
        }
    }
}
